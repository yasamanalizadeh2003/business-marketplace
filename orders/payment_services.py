"""
پرداخت سفارش (مراحل ۴ تا ۷ جریان خرید در داکیومنت).

ترتیب قفل‌ها همه‌جا یکسان است: اول سفارش، بعد پرداخت، بعد موجودی و ظرفیت.
این ترتیب با انقضای سفارش‌ها هم یکی است تا بن‌بست (deadlock) پیش نیاید.
"""

import logging

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.urls import reverse
from django.utils import timezone

from core.models import PlatformSetting
from core.notifications import BUYER, SELLER, notify
from orders.gateways import NO_GATEWAY, GatewayError, get_gateway
from orders.models import (
    InventoryReservation,
    Order,
    Payment,
    ProductionReservation,
    SellerOrder,
    SellerOrderStatusHistory,
)
from products.models import Inventory, InventoryMovement


logger = logging.getLogger(__name__)

# پرداخت‌هایی که دیگر نباید دوباره پردازش شوند
PROCESSED_PAYMENT_STATUSES = (
    Payment.Status.SUCCESS,
    Payment.Status.LATE_SUCCESS,
    Payment.Status.REFUND_REQUIRED,
    Payment.Status.REFUNDED,
)


def pays_by_card():
    """آیا مدیر در تنظیمات پنل، واریز به کارت را به‌جای درگاه فعال کرده است؟"""

    return PlatformSetting.objects.filter(
        singleton_key=1,
        payment_method=PlatformSetting.PaymentMethod.CARD,
    ).exists()


def with_review_flag(queryset, order='pk'):
    """
    in_review (رسید واریز منتظر بررسی است؟) را به همه‌ی ردیف‌ها یک‌جا اضافه می‌کند. برای
    جدولی غیر از سفارش، order نام فیلد شناسه‌ی سفارش است؛ مثلاً 'order_id'.
    """

    return queryset.annotate(in_review=Exists(
        Payment.objects.filter(order=OuterRef(order), status=Payment.Status.REVIEW)
    ))


def receipt_in_review(order):
    """آیا رسید واریزِ این سفارش منتظر بررسی مدیر است؟"""

    known = getattr(order, 'in_review', None)

    if known is None:
        return order.payments.filter(status=Payment.Status.REVIEW).exists()

    return known


def order_is_payable(order, now=None):
    now = now or timezone.now()

    return (
        order.status == Order.Status.PENDING_PAYMENT
        and order.payment_status == Order.PaymentStatus.UNPAID
        and order.payment_expires_at is not None
        and now < order.payment_expires_at
        and not receipt_in_review(order)
    )


NOT_PAYABLE = 'این سفارش قابل پرداخت نیست یا مهلت پرداخت آن تمام شده است.'
IN_REVIEW = 'رسید واریز این سفارش ثبت شده و در حال بررسی است.'


def start_payment(*, order_id, user, callback_url):
    """
    شروع پرداخت. خروجی: آدرسی که کاربر باید به آن هدایت شود؛ صفحه‌ی واریز به کارت،
    یا آدرس درگاه (بعد از ساخت رکورد پرداخت).
    """

    if pays_by_card():
        order = Order.objects.get(pk=order_id, user=user)

        if receipt_in_review(order):
            raise ValidationError(IN_REVIEW)

        if not order_is_payable(order):
            raise ValidationError(NOT_PAYABLE)

        return reverse('orders:card_payment', args=[order.pk])

    if settings.PAYMENT_GATEWAY == NO_GATEWAY:
        logger.error('PAYMENT_GATEWAY=none and card payment is not enabled in the staff settings')
        raise ValidationError('پرداخت سایت هنوز راه‌اندازی نشده است. لطفاً به پشتیبانی چارسو خبر دهید.')

    gateway = get_gateway()

    with transaction.atomic():
        order = (
            Order.objects
            .select_for_update()
            .get(pk=order_id, user=user)
        )

        if receipt_in_review(order):
            raise ValidationError(IN_REVIEW)

        if not order_is_payable(order):
            raise ValidationError(NOT_PAYABLE)

        payment = Payment.objects.create(
            order=order,
            amount=order.total_price,
            gateway=gateway.name,
            status=Payment.Status.CREATED,
        )

    # ارتباط با درگاه بیرون از تراکنش انجام می‌شود تا قفل سفارش طولانی نشود.
    try:
        result = gateway.start(
            payment,
            callback_url=callback_url,
            description=f'پرداخت سفارش #{order.pk} در چارسو',
            mobile=getattr(user, 'phone_number', ''),
        )
    except GatewayError as exc:
        payment.status = Payment.Status.FAILED
        payment.failure_reason = str(exc)
        payment.save(update_fields=['status', 'failure_reason', 'updated_at'])
        raise ValidationError(str(exc))

    payment.gateway_token = result.authority
    payment.status = Payment.Status.PENDING
    payment.save(update_fields=['gateway_token', 'status', 'updated_at'])

    return result.redirect_url


def process_callback(*, authority, status):
    """
    پردازش بازگشت از درگاه: تأیید سمت سرور و نهایی‌کردن سفارش.
    چند بار صدا زدن آن (مثلاً رفرش صفحه) نتیجه را تغییر نمی‌دهد.
    """

    reference = (
        Payment.objects
        .filter(gateway_token=authority)
        .values('pk', 'order_id')
        .first()
    )

    if not authority or reference is None:
        raise ValidationError('تراکنش پرداخت پیدا نشد.')

    now = timezone.now()

    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=reference['order_id'])
        payment = Payment.objects.select_for_update().get(pk=reference['pk'])

        if payment.status in PROCESSED_PAYMENT_STATUSES:
            return payment

        result = get_gateway(payment.gateway).verify(
            payment,
            status=status,
            authority=authority,
        )

        if not result.success:
            payment.status = Payment.Status.FAILED
            payment.failure_reason = result.message
            payment.save(update_fields=['status', 'failure_reason', 'updated_at'])
            return payment

        payment.gateway_reference = result.ref_id
        payment.card_pan = result.card_pan
        payment.verified_at = now

        settle_received_payment(order, payment, now)

    return payment


def settle_received_payment(order, payment, now):
    """
    پول این پرداخت قطعاً رسیده است: سفارش نهایی می‌شود و اگر دیگر ممکن نباشد
    (مهلت گذشته یا قبلاً پرداخت شده) مبلغ برای برگشت به خریدار ثبت می‌شود.
    سفارش و پرداخت باید از قبل قفل شده باشند.
    """

    if (
        order.status == Order.Status.PENDING_PAYMENT
        and order.payment_status == Order.PaymentStatus.UNPAID
    ):
        try:
            with transaction.atomic():
                _finalize_paid_order(order, payment, now)
        except ValidationError as exc:
            logger.exception('Finalizing paid order #%s failed', order.pk)
            payment.status = Payment.Status.REFUND_REQUIRED
            payment.failure_reason = (
                'پول دریافت شد ولی ثبت نهایی سفارش انجام نشد: '
                + ' '.join(exc.messages)
            )
        else:
            payment.status = Payment.Status.SUCCESS

    elif order.payment_status == Order.PaymentStatus.PAID:
        payment.status = Payment.Status.REFUND_REQUIRED
        payment.failure_reason = 'این سفارش قبلاً با پرداخت دیگری تسویه شده بود.'

    else:
        payment.status = Payment.Status.LATE_SUCCESS
        payment.failure_reason = 'پرداخت بعد از منقضی‌شدن سفارش انجام شد.'

    payment.save()

    if payment.status in Payment.NEEDS_REFUND_STATUSES:
        _notify_refund_needed(order, payment)


def _notify_refund_needed(order, payment):
    notify(
        order.user,
        f'پرداخت سفارش #{order.pk} برگشت داده می‌شود',
        'مبلغ پرداختی شما دریافت شد ولی سفارش قابل ثبت نهایی نبود. '
        'پشتیبانی چارسو این مبلغ را به شما برمی‌گرداند.',
        reverse('orders:order_detail', args=[order.pk]),
        audience=BUYER,
    )

    # ثبت بازپرداخت در انتظار؛ مدیرها اعلان آن را از همین ثبت می‌گیرند.
    from disputes.services import refund_for_late_payment

    refund_for_late_payment(payment)


def _finalize_paid_order(order, payment, now):
    """
    پرداخت موفق: سفارش «پرداخت‌شده»، سفارش فروشندگان «در انتظار بررسی فروشنده»
    (قابل مشاهده برای فروشنده) و رزروها «مصرف‌شده» می‌شوند.
    """

    order.status = Order.Status.PAID
    order.payment_status = Order.PaymentStatus.PAID
    order.paid_at = now
    order.save(update_fields=['status', 'payment_status', 'paid_at', 'updated_at'])

    seller_orders = list(
        SellerOrder.objects
        .select_for_update()
        .select_related('seller__user')
        .filter(order=order, status=SellerOrder.Status.PENDING_PAYMENT)
        .order_by('id')
    )

    # سفارش اختصاصی را فروشنده قبلاً پذیرفته؛ طبق داکیومنت مستقیم «پذیرفته‌شده» می‌شود.
    from custom_orders.services import custom_request_for_order

    custom_request = custom_request_for_order(order)

    if custom_request:
        target_status = SellerOrder.Status.ACCEPTED
        history_note = 'پرداخت موفق؛ سفارش اختصاصی از قبل توسط فروشنده پذیرفته شده بود'
    else:
        target_status = SellerOrder.Status.PENDING
        history_note = 'پرداخت موفق'

    for seller_order in seller_orders:
        seller_order.status = target_status
        seller_order.save(update_fields=['status', 'updated_at'])

        SellerOrderStatusHistory.objects.create(
            seller_order=seller_order,
            from_status=SellerOrder.Status.PENDING_PAYMENT,
            to_status=target_status,
            note=history_note,
        )

        if custom_request:
            notify(
                seller_order.seller.user,
                f'سفارش اختصاصی #{seller_order.pk} پرداخت شد',
                'خریدار مبلغ را پرداخت کرد. آماده‌سازی را طبق تاریخ تحویل تأییدشده شروع کنید.',
                reverse('seller_order_detail', args=[seller_order.pk]),
                audience=SELLER,
            )
        else:
            notify(
                seller_order.seller.user,
                f'سفارش جدید #{seller_order.pk}',
                'این سفارش پرداخت شده و منتظر بررسی و پذیرش شماست.',
                reverse('seller_order_detail', args=[seller_order.pk]),
                audience=SELLER,
            )

    if custom_request:
        from custom_orders.services import mark_converted

        mark_converted(custom_request, actor=order.user)

    notify(
        order.user,
        f'پرداخت سفارش #{order.pk} موفق بود',
        'سفارش شما برای فروشنده ارسال شد. وضعیت آن را از «سفارش‌های من» دنبال کنید.',
        reverse('orders:order_detail', args=[order.pk]),
        audience=BUYER,
    )

    reservations = list(
        InventoryReservation.objects
        .select_for_update()
        .filter(
            order_item__seller_order__order=order,
            status=InventoryReservation.Status.ACTIVE,
        )
        .order_by('inventory_id', 'id')
    )

    for reservation in reservations:
        inventory = Inventory.objects.select_for_update().get(
            pk=reservation.inventory_id
        )
        quantity = reservation.quantity

        if (
            inventory.reserved_quantity < quantity
            or inventory.stock_quantity < quantity
        ):
            raise ValidationError(
                f'رزرو موجودی سفارش #{order.pk} با موجودی انبار مغایرت دارد.'
            )

        stock_before = inventory.stock_quantity
        reserved_before = inventory.reserved_quantity

        inventory.stock_quantity = stock_before - quantity
        inventory.reserved_quantity = reserved_before - quantity
        inventory.save(update_fields=['stock_quantity', 'reserved_quantity', 'updated_at'])

        InventoryMovement.objects.create(
            inventory=inventory,
            movement_type=InventoryMovement.MovementType.SALE,
            stock_delta=-quantity,
            reserved_delta=-quantity,
            stock_before=stock_before,
            stock_after=inventory.stock_quantity,
            reserved_before=reserved_before,
            reserved_after=inventory.reserved_quantity,
            reason=f'فروش سفارش #{order.pk}',
        )

        reservation.status = InventoryReservation.Status.CONSUMED
        reservation.consumed_at = now
        reservation.save(update_fields=['status', 'consumed_at'])

    # ظرفیت تولید همان روز مصرف می‌شود و رزرو آن ثابت می‌ماند.
    ProductionReservation.objects.filter(
        order_item__seller_order__order=order,
        status=ProductionReservation.Status.ACTIVE,
    ).update(
        status=ProductionReservation.Status.CONSUMED,
        consumed_at=now,
    )

    # پرداخت‌های نیمه‌کاره‌ی دیگر همین سفارش دیگر لازم نیستند.
    order.payments.filter(
        status__in=[Payment.Status.CREATED, Payment.Status.PENDING],
    ).exclude(pk=payment.pk).update(
        status=Payment.Status.FAILED,
        failure_reason='سفارش با پرداخت دیگری تسویه شد.',
        updated_at=now,
    )
