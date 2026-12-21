"""
گردش وضعیت سفارش فروشنده بعد از پرداخت.

فروشنده: در انتظار بررسی → پذیرفته/رد → در حال آماده‌سازی → آماده ارسال → ارسال‌شده
خریدار: ارسال‌شده → تحویل‌شده (تأیید دریافت)
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

# نام‌های BUYER و SELLER پایین‌تر برای «نقش» به کار رفته‌اند؛ مخاطب اعلان با نام جدا
from core.notifications import BUYER as BUYER_AUDIENCE, SELLER as SELLER_AUDIENCE, notify

from orders.models import (
    InventoryReservation,
    Order,
    ProductionReservation,
    SellerOrder,
    SellerOrderStatusHistory,
)
from products.models import Inventory, InventoryMovement, ProductionCapacity


S = SellerOrder.Status

SELLER = 'seller'
BUYER = 'buyer'

TRANSITIONS = {
    SELLER: {
        S.PENDING: (S.ACCEPTED, S.REJECTED),
        S.ACCEPTED: (S.PROCESSING, S.READY, S.SHIPPED),
        S.PROCESSING: (S.READY, S.SHIPPED),
        S.READY: (S.SHIPPED,),
    },
    BUYER: {
        S.SHIPPED: (S.COMPLETED,),
    },
}

# سفارش اختصاصی مرحله‌به‌مرحله پیش می‌رود: تا «شروع آماده‌سازی» زده نشده، «آماده ارسال» نمی‌آید.
CUSTOM_SELLER_TRANSITIONS = {
    S.PENDING: (S.ACCEPTED, S.REJECTED),
    S.ACCEPTED: (S.PROCESSING,),
    S.PROCESSING: (S.READY,),
    S.READY: (S.SHIPPED,),
}

FINAL_STATUSES = (S.COMPLETED, S.REJECTED, S.CANCELLED)

# برچسب دکمه‌ها در پنل فروشنده (تحویل را خریدار دیگر دستی ثبت نمی‌کند؛ بعد از چند روز خودکار ثبت می‌شود)
ACTION_LABELS = {
    S.ACCEPTED: 'پذیرش سفارش',
    S.REJECTED: 'رد سفارش',
    S.PROCESSING: 'شروع آماده‌سازی',
    S.READY: 'آماده ارسال',
    S.SHIPPED: 'ثبت ارسال',
    S.COMPLETED: 'سفارش را تحویل گرفتم',
}

# سفارش‌های فروشنده‌ای که پرداخت شده‌اند ولی رد شده‌اند و باید مبلغشان برگردد
NEEDS_REFUND_SELLER_STATUSES = (S.REJECTED,)


def is_custom_order(seller_order):
    """سفارشی که از درخواست سفارش اختصاصی ساخته شده است."""

    from custom_orders.models import CustomOrderRequest

    return CustomOrderRequest.objects.filter(order_id=seller_order.order_id).exists()


def allowed_transitions(seller_order, role):
    if seller_order.order.payment_status != Order.PaymentStatus.PAID:
        return ()

    if role == SELLER and is_custom_order(seller_order):
        return CUSTOM_SELLER_TRANSITIONS.get(seller_order.status, ())

    return TRANSITIONS[role].get(seller_order.status, ())


def change_seller_order_status(
    *,
    seller_order_id,
    to_status,
    actor,
    role,
    note='',
    tracking_code='',
):
    """
    تغییر وضعیت سفارش فروشنده با بررسی مجاز بودن و ثبت تاریخچه.

    فروشنده فقط سفارش‌های خودش و خریدار فقط سفارش‌های خودش را می‌تواند تغییر دهد؛
    اگر سفارش متعلق به او نباشد SellerOrder.DoesNotExist برمی‌گردد.
    """

    if role not in TRANSITIONS:
        raise ValueError(f'نقش نامعتبر: {role}')

    note = (note or '').strip()
    tracking_code = (tracking_code or '').strip()

    with transaction.atomic():
        queryset = (
            SellerOrder.objects
            .select_for_update()
            .select_related('order__user', 'seller__user')
        )

        if role == SELLER:
            queryset = queryset.filter(seller__user=actor)
        else:
            queryset = queryset.filter(order__user=actor)

        seller_order = queryset.get(pk=seller_order_id)

        if to_status not in allowed_transitions(seller_order, role):
            raise ValidationError('این تغییر وضعیت برای این سفارش مجاز نیست.')

        now = timezone.now()
        from_status = seller_order.status
        update_fields = ['status', 'updated_at']

        if to_status == S.REJECTED:
            if not note:
                raise ValidationError('دلیل رد سفارش را بنویسید.')

            seller_order.rejection_reason = note
            update_fields.append('rejection_reason')
            _return_goods(seller_order, now)

        elif to_status == S.SHIPPED:
            seller_order.shipped_at = now
            seller_order.tracking_code = tracking_code[:50]
            update_fields += ['shipped_at', 'tracking_code']

        elif to_status == S.COMPLETED:
            seller_order.delivered_at = now
            update_fields.append('delivered_at')

        seller_order.status = to_status
        seller_order.save(update_fields=update_fields)

        SellerOrderStatusHistory.objects.create(
            seller_order=seller_order,
            from_status=from_status,
            to_status=to_status,
            changed_by=actor,
            note=note or (f'کد رهگیری: {tracking_code}' if tracking_code else ''),
        )

        _sync_order_status(seller_order.order)
        _notify_status_change(seller_order, role, note, tracking_code)

        if to_status == S.REJECTED:
            from disputes.services import refund_for_rejected_order

            refund_for_rejected_order(seller_order, actor)

        elif to_status in (S.SHIPPED, S.COMPLETED):
            # با ثبت ارسال، سهم فروشنده ثبت و قابل تسویه می‌شود (تکرار هنگام تحویل بی‌اثر است)
            from finance.services import record_sale

            record_sale(seller_order, now)

    return seller_order


# متن اعلانی که خریدار پس از هر تغییر وضعیت توسط فروشنده می‌بیند
BUYER_MESSAGES = {
    S.ACCEPTED: 'فروشنده سفارش شما را پذیرفت.',
    S.REJECTED: 'فروشنده سفارش شما را رد کرد. مبلغ این بخش از سفارش برگردانده می‌شود.',
    S.PROCESSING: 'آماده‌سازی سفارش شما شروع شد.',
    S.READY: 'سفارش شما آماده ارسال است.',
    S.SHIPPED: 'سفارش شما ارسال شد. بعد از دریافت می‌توانید درباره‌ی آن نظر بدهید.',
}


def _notify_status_change(seller_order, role, note, tracking_code):
    if role == SELLER:
        message = BUYER_MESSAGES.get(seller_order.status, '')

        if seller_order.status == S.REJECTED and note:
            message += f' دلیل: {note}'
        elif seller_order.status == S.SHIPPED and tracking_code:
            message += f' کد رهگیری: {tracking_code}'

        notify(
            seller_order.order.user,
            f'سفارش #{seller_order.order_id} از «{seller_order.shop_name}»: '
            f'{seller_order.get_status_display()}',
            message,
            reverse('orders:order_detail', args=[seller_order.order_id]),
            audience=BUYER_AUDIENCE,
        )

    elif seller_order.status == S.COMPLETED:
        notify(
            seller_order.seller.user,
            f'سفارش #{seller_order.pk} تحویل شد',
            'خریدار دریافت سفارش را تأیید کرد.',
            reverse('seller_order_detail', args=[seller_order.pk]),
            audience=SELLER_AUDIENCE,
        )


def _return_goods(seller_order, now):
    """سفارش ردشده: موجودی آماده به انبار و ظرفیت پیش‌سفارش به روز تولید برمی‌گردد."""

    reservations = list(
        InventoryReservation.objects
        .select_for_update()
        .filter(
            order_item__seller_order=seller_order,
            status=InventoryReservation.Status.CONSUMED,
        )
        .order_by('inventory_id', 'id')
    )

    for reservation in reservations:
        inventory = Inventory.objects.select_for_update().get(
            pk=reservation.inventory_id
        )
        stock_before = inventory.stock_quantity

        inventory.stock_quantity = stock_before + reservation.quantity
        inventory.save(update_fields=['stock_quantity', 'updated_at'])

        InventoryMovement.objects.create(
            inventory=inventory,
            movement_type=InventoryMovement.MovementType.RETURN,
            stock_delta=reservation.quantity,
            reserved_delta=0,
            stock_before=stock_before,
            stock_after=inventory.stock_quantity,
            reserved_before=inventory.reserved_quantity,
            reserved_after=inventory.reserved_quantity,
            reason=f'برگشت موجودی سفارش ردشده #{seller_order.order_id}',
        )

    production_reservations = list(
        ProductionReservation.objects
        .select_for_update()
        .filter(
            order_item__seller_order=seller_order,
            status=ProductionReservation.Status.CONSUMED,
        )
        .order_by('production_capacity_id', 'id')
    )

    for reservation in production_reservations:
        capacity = ProductionCapacity.objects.select_for_update().get(
            pk=reservation.production_capacity_id
        )
        capacity.reserved_quantity = max(
            0, capacity.reserved_quantity - reservation.quantity
        )
        capacity.save(update_fields=['reserved_quantity', 'updated_at'])

        reservation.status = ProductionReservation.Status.RELEASED
        reservation.released_at = now
        reservation.save(update_fields=['status', 'released_at'])


def _sync_order_status(order):
    """وقتی همه سفارش‌های فروشندگان بسته شدند، وضعیت سفارش اصلی هم بسته می‌شود."""

    statuses = set(order.seller_orders.values_list('status', flat=True))

    if not statuses or not statuses.issubset(FINAL_STATUSES):
        return

    new_status = (
        Order.Status.COMPLETED
        if S.COMPLETED in statuses
        else Order.Status.CANCELLED
    )

    if order.status != new_status:
        order.status = new_status
        order.save(update_fields=['status', 'updated_at'])
