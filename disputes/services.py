"""
اعتراض خریدار و بازپرداخت.

ترتیب قفل‌ها: سفارش فروشنده، بعد اعتراض، بعد بازپرداخت (مثل بقیه پروژه که
سفارش همیشه اول قفل می‌شود).
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.urls import reverse
from django.utils import timezone

from core.notifications import BUYER, SELLER, notify, notify_staff
from disputes.models import Dispute, DisputeMessage, Refund
from orders.models import Order, Payment, SellerOrder, SellerOrderStatusHistory

logger = logging.getLogger(__name__)

SO = SellerOrder.Status
MAX_IMAGE_BYTES = 5 * 1024 * 1024

# سفارش‌هایی که هنوز به خریدار نرسیده‌اند (پرداخت‌شده، پذیرفته‌شده و در جریان)
IN_PROGRESS_STATUSES = (SO.ACCEPTED, SO.PROCESSING, SO.READY, SO.SHIPPED)


def dispute_window_days():
    return getattr(settings, 'DISPUTE_WINDOW_DAYS', 7)


# --------------------------------------------------
# بازپرداخت
# --------------------------------------------------

def successful_payment(order):
    return (
        order.payments
        .filter(status=Payment.Status.SUCCESS)
        .order_by('-id')
        .first()
    )


def refundable_amount(seller_order):
    """مبلغی که هنوز می‌شود برای این سفارش فروشنده بازپرداخت ثبت کرد."""

    reserved = (
        Refund.objects
        .filter(seller_order=seller_order)
        .exclude(status=Refund.Status.CANCELLED)
        .aggregate(total=Sum('amount'))['total']
        or 0
    )

    return max(0, seller_order.total_price - reserved)


def create_refund(
    *,
    payment,
    amount,
    reason,
    seller_order=None,
    dispute=None,
    requested_by=None,
    description='',
    notify_buyer=True,
):
    """ثبت بازپرداخت در انتظار انجام. باید داخل تراکنش صدا زده شود."""

    if amount <= 0:
        raise ValidationError('مبلغ بازپرداخت باید بیشتر از صفر باشد.')

    if seller_order is not None:
        limit = refundable_amount(seller_order)
    else:
        already = (
            payment.refunds
            .exclude(status=Refund.Status.CANCELLED)
            .aggregate(total=Sum('amount'))['total']
            or 0
        )
        limit = max(0, payment.amount - already)

    if amount > limit:
        raise ValidationError(f'حداکثر مبلغ قابل بازپرداخت {limit:,} تومان است.')

    refund = Refund.objects.create(
        payment=payment,
        seller_order=seller_order,
        dispute=dispute,
        amount=amount,
        reason=reason,
        description=description,
        requested_by=requested_by,
    )

    notify_staff(
        f'بازپرداخت #{refund.pk} باید انجام شود: {amount:,} تومان',
        f'{refund.get_reason_display()} — سفارش #{payment.order_id}',
        reverse('admin:disputes_refund_change', args=[refund.pk]),
    )

    if notify_buyer:
        notify(
            payment.order.user,
            f'بازپرداخت {amount:,} تومان برای سفارش #{payment.order_id} ثبت شد',
            'بعد از واریز، کد پیگیری را همین‌جا به شما اطلاع می‌دهیم.',
            reverse('orders:order_detail', args=[payment.order_id]),
            audience=BUYER,
        )

    return refund


@transaction.atomic
def complete_refund(*, refund_id, by, reference, description=''):
    reference = (reference or '').strip()

    if not reference:
        raise ValidationError({'reference': 'کد پیگیری واریز را وارد کنید.'})

    refund = (
        Refund.objects
        .select_for_update()
        .select_related('payment__order__user')
        .get(pk=refund_id)
    )

    if refund.status != Refund.Status.PENDING:
        raise ValidationError('فقط بازپرداخت در انتظار را می‌توان انجام‌شده ثبت کرد.')

    refund.status = Refund.Status.DONE
    refund.reference = reference[:100]
    refund.completed_by = by
    refund.completed_at = timezone.now()

    if description:
        refund.description = description

    refund.save()

    if refund.seller_order_id:
        seller_order = SellerOrder.objects.select_for_update().get(pk=refund.seller_order_id)
        seller_order.refunded_amount += refund.amount
        seller_order.save(update_fields=['refunded_amount', 'updated_at'])

        # اگر طلب فروشنده برای این سفارش ثبت شده، بازپرداخت از آن کم می‌شود
        from finance.services import record_refund

        refund.seller_order = seller_order
        record_refund(refund)

    payment = Payment.objects.select_for_update().get(pk=refund.payment_id)
    done = (
        payment.refunds
        .filter(status=Refund.Status.DONE)
        .aggregate(total=Sum('amount'))['total']
        or 0
    )

    if done >= payment.amount:
        payment.status = Payment.Status.REFUNDED
        payment.save(update_fields=['status', 'updated_at'])

        order = payment.order

        if order.payment_status == Order.PaymentStatus.PAID:
            order.payment_status = Order.PaymentStatus.REFUNDED
            order.save(update_fields=['payment_status', 'updated_at'])

    notify(
        payment.order.user,
        f'مبلغ {refund.amount:,} تومان به شما بازگردانده شد',
        f'سفارش #{payment.order_id} — کد پیگیری: {refund.reference}',
        reverse('orders:order_detail', args=[payment.order_id]),
        audience=BUYER,
    )

    return refund


@transaction.atomic
def cancel_refund(*, refund_id, by, description=''):
    refund = Refund.objects.select_for_update().get(pk=refund_id)

    if refund.status != Refund.Status.PENDING:
        raise ValidationError('فقط بازپرداخت در انتظار را می‌توان لغو کرد.')

    refund.status = Refund.Status.CANCELLED
    refund.completed_by = by
    refund.completed_at = timezone.now()

    if description:
        refund.description = description

    refund.save()
    return refund


def refund_for_rejected_order(seller_order, actor):
    """فروشنده سفارش پرداخت‌شده را رد کرد: کل مبلغ این بخش باید برگردد."""

    payment = successful_payment(seller_order.order)

    if payment is None:
        logger.warning('Rejected seller order #%s has no successful payment', seller_order.pk)
        return None

    amount = refundable_amount(seller_order)

    if amount <= 0:
        return None

    # اعلان رد سفارش به خریدار از قبل فرستاده می‌شود و موضوع بازپرداخت را می‌گوید.
    return create_refund(
        payment=payment,
        amount=amount,
        reason=Refund.Reason.SELLER_REJECTED,
        seller_order=seller_order,
        requested_by=actor,
        description=seller_order.rejection_reason,
        notify_buyer=False,
    )


def refund_for_late_payment(payment):
    """پرداختی که بعد از بسته‌شدن سفارش رسید؛ کل مبلغ برمی‌گردد."""

    if payment.refunds.exclude(status=Refund.Status.CANCELLED).exists():
        return None

    return create_refund(
        payment=payment,
        amount=payment.amount,
        reason=Refund.Reason.LATE_PAYMENT,
        description=payment.failure_reason,
        notify_buyer=False,
    )


# --------------------------------------------------
# اعتراض
# --------------------------------------------------

def dispute_eligibility(seller_order, user, now=None):
    """(مجاز است؟، دلیل نبودن) برای ثبت اعتراض تازه."""

    now = now or timezone.now()

    if seller_order.order.user_id != user.pk:
        return False, 'این سفارش متعلق به شما نیست.'

    if seller_order.disputes.filter(status=Dispute.Status.OPEN).exists():
        return False, 'برای این سفارش یک اعتراض باز دارید.'

    if seller_order.status in IN_PROGRESS_STATUSES:
        return True, ''

    if seller_order.status == SO.COMPLETED:
        delivered = seller_order.delivered_at or seller_order.updated_at

        if delivered and now - delivered <= timedelta(days=dispute_window_days()):
            return True, ''

        return False, f'مهلت ثبت اعتراض ({dispute_window_days()} روز بعد از تحویل) تمام شده است.'

    return False, 'برای این سفارش نمی‌توان اعتراض ثبت کرد.'


def _check_image(image):
    if image and image.size > MAX_IMAGE_BYTES:
        raise ValidationError({'image': 'حجم تصویر باید کمتر از ۵ مگابایت باشد.'})


def _parties(dispute):
    return dispute.user, dispute.seller_order.seller.user


@transaction.atomic
def open_dispute(*, user, seller_order_id, reason, description, image=None):
    try:
        seller_order = (
            SellerOrder.objects
            .select_for_update()
            .select_related('order', 'seller__user')
            .get(pk=seller_order_id, order__user=user)
        )
    except SellerOrder.DoesNotExist:
        raise ValidationError('سفارش پیدا نشد.')

    allowed, why = dispute_eligibility(seller_order, user)

    if not allowed:
        raise ValidationError(why)

    if reason not in Dispute.Reason.values:
        raise ValidationError({'reason': 'دلیل اعتراض را انتخاب کنید.'})

    description = (description or '').strip()

    if len(description) < 10:
        raise ValidationError({'description': 'شرح اعتراض را کامل‌تر بنویسید (حداقل ۱۰ حرف).'})

    _check_image(image)

    dispute = Dispute.objects.create(
        user=user,
        seller_order=seller_order,
        reason=reason,
        description=description[:2000],
    )

    if image:
        DisputeMessage.objects.create(
            dispute=dispute,
            sender=user,
            message='تصویر مدرک اعتراض',
            image=image,
        )

    notify(
        seller_order.seller.user,
        f'اعتراض خریدار به سفارش #{seller_order.pk}',
        f'{dispute.get_reason_display()}. لطفاً توضیح خود را در صفحه اعتراض بنویسید.',
        dispute.get_absolute_url(),
        audience=SELLER,
    )
    notify_staff(
        f'اعتراض تازه #{dispute.pk} برای رسیدگی',
        f'{dispute.get_reason_display()} — فروشگاه «{seller_order.shop_name}»',
        dispute.get_absolute_url(),
    )

    return dispute


def user_role(dispute, user):
    """نقش کاربر در این اعتراض: buyer، seller، staff یا None."""

    if user.is_staff:
        return 'staff'

    if dispute.user_id == user.pk:
        return 'buyer'

    if dispute.seller_order.seller.user_id == user.pk:
        return 'seller'

    return None


@transaction.atomic
def add_message(*, dispute_id, sender, message, image=None):
    dispute = (
        Dispute.objects
        .select_for_update()
        .select_related('user', 'seller_order__seller__user')
        .get(pk=dispute_id)
    )

    role = user_role(dispute, sender)

    if role is None:
        raise Dispute.DoesNotExist

    if not dispute.is_open:
        raise ValidationError('این اعتراض بسته شده است.')

    message = (message or '').strip()

    if not message and not image:
        raise ValidationError({'message': 'متن پیام را بنویسید.'})

    _check_image(image)

    entry = DisputeMessage.objects.create(
        dispute=dispute,
        sender=sender,
        message=message or 'تصویر پیوست',
        image=image or '',
    )

    buyer, seller_user = _parties(dispute)
    title = f'پیام تازه در اعتراض #{dispute.pk}'
    link = dispute.get_absolute_url()

    if role != 'buyer':
        notify(buyer, title, message[:200], link, audience=BUYER)

    if role != 'seller':
        notify(seller_user, title, message[:200], link, audience=SELLER)

    if role != 'staff':
        notify_staff(title, message[:200], link)

    return entry


@transaction.atomic
def withdraw_dispute(*, dispute_id, user):
    dispute = (
        Dispute.objects
        .select_for_update()
        .select_related('seller_order__seller__user')
        .get(pk=dispute_id, user=user)
    )

    if not dispute.is_open:
        raise ValidationError('این اعتراض بسته شده است.')

    dispute.status = Dispute.Status.WITHDRAWN
    dispute.resolved_at = timezone.now()
    dispute.save()

    notify(
        dispute.seller_order.seller.user,
        f'خریدار اعتراض #{dispute.pk} را پس گرفت',
        '',
        dispute.get_absolute_url(),
        audience=SELLER,
    )

    return dispute


@transaction.atomic
def resolve_dispute(
    *,
    dispute_id,
    staff,
    outcome,
    resolution,
    refund_amount=0,
    cancel_order=False,
):
    """
    تصمیم مدیر. به نفع خریدار: بازپرداخت (کامل یا جزئی) ثبت می‌شود و در صورت
    انتخاب، سفارشِ هنوز تحویل‌نشده لغو می‌شود.
    """

    if not staff.is_staff:
        raise ValidationError('فقط مدیر می‌تواند به اعتراض رسیدگی کند.')

    resolution = (resolution or '').strip()

    if not resolution:
        raise ValidationError({'resolution': 'نتیجه رسیدگی را بنویسید.'})

    if outcome not in ('buyer', 'seller'):
        raise ValidationError({'outcome': 'نتیجه را انتخاب کنید.'})

    dispute_ref = Dispute.objects.only('seller_order_id').get(pk=dispute_id)

    seller_order = (
        SellerOrder.objects
        .select_for_update()
        .select_related('order__user', 'seller__user')
        .get(pk=dispute_ref.seller_order_id)
    )

    dispute = Dispute.objects.select_for_update().get(pk=dispute_id)

    if not dispute.is_open:
        raise ValidationError('این اعتراض قبلاً بسته شده است.')

    now = timezone.now()
    refund = None

    if outcome == 'buyer':
        dispute.status = Dispute.Status.RESOLVED_BUYER

        if refund_amount:
            payment = successful_payment(seller_order.order)

            if payment is None:
                raise ValidationError('پرداخت موفقی برای این سفارش پیدا نشد.')

            refund = create_refund(
                payment=payment,
                amount=refund_amount,
                reason=Refund.Reason.DISPUTE,
                seller_order=seller_order,
                dispute=dispute,
                requested_by=staff,
                description=resolution,
                notify_buyer=False,
            )

        if cancel_order and seller_order.status in IN_PROGRESS_STATUSES:
            from_status = seller_order.status
            seller_order.status = SO.CANCELLED
            seller_order.save(update_fields=['status', 'updated_at'])

            SellerOrderStatusHistory.objects.create(
                seller_order=seller_order,
                from_status=from_status,
                to_status=SO.CANCELLED,
                changed_by=staff,
                note=f'لغو در پی اعتراض #{dispute.pk}',
            )

            from orders.workflow import _sync_order_status

            _sync_order_status(seller_order.order)
    else:
        dispute.status = Dispute.Status.RESOLVED_SELLER

    dispute.resolution = resolution
    dispute.resolved_by = staff
    dispute.resolved_at = now
    dispute.save()

    DisputeMessage.objects.create(
        dispute=dispute,
        sender=staff,
        message=f'نتیجه رسیدگی: {resolution}',
    )

    refund_text = f' بازپرداخت {refund.amount:,} تومان ثبت شد.' if refund else ''

    notify(
        seller_order.order.user,
        f'نتیجه اعتراض #{dispute.pk}: {dispute.get_status_display()}',
        resolution[:200] + refund_text,
        dispute.get_absolute_url(),
        audience=BUYER,
    )
    notify(
        seller_order.seller.user,
        f'نتیجه اعتراض #{dispute.pk}: {dispute.get_status_display()}',
        resolution[:200],
        dispute.get_absolute_url(),
        audience=SELLER,
    )

    return dispute
