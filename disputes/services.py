"""
درخواست پشتیبانی و بازپرداخت.

ترتیب قفل‌ها: سفارش فروشنده، بعد درخواست پشتیبانی، بعد بازپرداخت (مثل بقیه‌ی
پروژه که سفارش همیشه اول قفل می‌شود).
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.urls import reverse
from django.utils import timezone

from core.banking import mask_card, normalize_card, validate_card
from core.notifications import BUYER, SELLER, notify, notify_staff
from disputes.models import Dispute, DisputeMessage, Refund
from orders.models import Order, Payment, SellerOrder, SellerOrderStatusHistory

logger = logging.getLogger(__name__)

SO = SellerOrder.Status
MAX_IMAGE_BYTES = 5 * 1024 * 1024

# سفارش‌هایی که پرداخت شده و در جریان‌اند (برای لغو از طرف پشتیبانی، فقط ارسال‌نشده‌ها)
IN_PROGRESS_STATUSES = (SO.ACCEPTED, SO.PROCESSING, SO.READY, SO.SHIPPED)


def dispute_window_days():
    return getattr(settings, 'DISPUTE_WINDOW_DAYS', 14)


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

    refund = Refund(
        payment=payment,
        seller_order=seller_order,
        dispute=dispute,
        amount=amount,
        reason=reason,
        description=description,
        requested_by=requested_by,
    )

    if payment.gateway in Payment.RETURNED_BY_CARD:
        # خریدار شاید برای بازپرداخت دیگری از همین سفارش کارتش را نوشته باشد
        known = pending_card_refunds(payment.order).exclude(card_number='').first()

        if known:
            refund.card_number = known.card_number
            refund.card_owner = known.card_owner

    refund.save()

    notify_staff(
        f'بازپرداخت #{refund.pk} باید انجام شود: {amount:,} تومان',
        f'{refund.get_reason_display()} — سفارش #{payment.order_id}',
        reverse('staff:refunds'),
    )

    if refund.needs_card:
        notify(
            payment.order.user,
            f'برای برگشت {amount:,} تومان، شماره کارت خود را بنویسید',
            f'این مبلغ از سفارش #{payment.order_id} به شما برگردانده می‌شود. '
            'شماره کارتی را که پول باید به آن واریز شود در صفحه‌ی همان سفارش ثبت کنید.',
            reverse('orders:order_detail', args=[payment.order_id]) + '#refund-card',
            audience=BUYER,
        )
    elif notify_buyer:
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
    refund.card_number = mask_card(refund.card_number)  # شماره‌ی کامل دیگر لازم نیست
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
    refund.card_number = mask_card(refund.card_number)
    refund.completed_by = by
    refund.completed_at = timezone.now()

    if description:
        refund.description = description

    refund.save()
    return refund


def pending_card_refunds(order):
    """بازپرداخت‌های انجام‌نشده‌ی این سفارش که باید به کارت خریدار واریز شوند."""

    return Refund.objects.filter(
        payment__order=order,
        payment__gateway__in=Payment.RETURNED_BY_CARD,
        status=Refund.Status.PENDING,
    ).order_by('id')


@transaction.atomic
def set_refund_card(*, order, card_number, card_owner):
    """خریدار کارتی را که پول همه‌ی بازپرداخت‌های این سفارش باید به آن برگردد ثبت می‌کند."""

    number = normalize_card(card_number)
    owner = ' '.join((card_owner or '').split())[:100]
    errors = {}

    try:
        validate_card(number)
    except ValidationError as exc:
        errors['card_number'] = exc.messages

    if len(owner) < 3:
        errors['card_owner'] = ['نام صاحب کارت را بنویسید.']

    if errors:
        raise ValidationError(errors)

    refunds = list(pending_card_refunds(order).select_for_update(of=('self',)))

    if not refunds:
        raise ValidationError('این سفارش بازپرداختی ندارد که منتظر شماره کارت باشد.')

    for refund in refunds:
        refund.card_number = number
        refund.card_owner = owner
        refund.save(update_fields=['card_number', 'card_owner', 'updated_at'])

    total = sum(refund.amount for refund in refunds)
    notify_staff(
        f'خریدار سفارش #{order.pk} شماره کارت بازپرداخت را ثبت کرد',
        f'{total:,} تومان به نام {owner}. شماره کارت در صفحه‌ی بازپرداخت‌هاست.',
        reverse('staff:refunds'),
    )

    return refunds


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
# درخواست پشتیبانی
# --------------------------------------------------

R = Dispute.Reason

# مشکل یک سفارش: فقط خریدار، درباره‌ی سفارش خودش
ORDER_REASONS = (R.NOT_DELIVERED, R.DAMAGED, R.NOT_AS_DESCRIBED, R.WRONG_ITEM, R.ORDER_CHANGE, R.OTHER)
# موضوع‌های کلی خریدار و فروشنده
BUYER_TOPICS = (R.PAYMENT, R.ACCOUNT, R.SUGGESTION, R.OTHER)
SELLER_TOPICS = (R.PAYOUT, R.SHOP, R.ACCOUNT, R.SUGGESTION, R.OTHER)

# سفارش پرداخت‌شده‌ای که هنوز ارسال نشده
NOT_SHIPPED_STATUSES = (SO.PENDING, SO.ACCEPTED, SO.PROCESSING, SO.READY)


def reason_choices(reasons):
    return [(value, Dispute.Reason(value).label) for value in reasons]


def order_support_eligibility(seller_order, user, now=None):
    """(مجاز است؟، دلیل نبودن) برای درخواست پشتیبانی تازه درباره‌ی یک سفارش."""

    now = now or timezone.now()

    if seller_order.order.user_id != user.pk:
        return False, 'این سفارش متعلق به شما نیست.'

    if seller_order.order.payment_status == Order.PaymentStatus.UNPAID:
        return False, 'این سفارش هنوز پرداخت نشده است.'

    if seller_order.disputes.filter(status=Dispute.Status.OPEN).exists():
        return False, 'برای این سفارش یک درخواست پشتیبانی باز دارید؛ در همان گفتگو بنویسید.'

    if seller_order.status in NOT_SHIPPED_STATUSES:
        return True, ''

    if seller_order.status == SO.SHIPPED:
        shipped = seller_order.shipped_at or seller_order.updated_at

        if shipped and now - shipped <= timedelta(days=dispute_window_days()):
            return True, ''

        return False, (
            f'مهلت درخواست پشتیبانی برای این سفارش ({dispute_window_days()} روز بعد از ارسال) '
            'تمام شده است؛ از بخش «پشتیبانی» یک درخواست کلی بفرستید.'
        )

    return False, 'برای این سفارش درخواست تازه ثبت نمی‌شود؛ از بخش «پشتیبانی» یک درخواست کلی بفرستید.'


# نام قبلی، برای کدهای قدیمی‌تر
dispute_eligibility = order_support_eligibility


def _check_image(image):
    if image and image.size > MAX_IMAGE_BYTES:
        raise ValidationError({'image': 'حجم تصویر باید کمتر از ۵ مگابایت باشد.'})


def _clean_description(description):
    description = (description or '').strip()

    if len(description) < 10:
        raise ValidationError({'description': 'مشکل یا سؤال خود را کامل‌تر بنویسید (حداقل ۱۰ حرف).'})

    return description[:2000]


def _owner_audience(dispute):
    return SELLER if dispute.from_seller else BUYER


def _notify_new_request(dispute):
    link = dispute.get_absolute_url()

    if dispute.seller_order_id:
        seller_order = dispute.seller_order
        notify(
            seller_order.seller.user,
            f'درخواست پشتیبانی خریدار درباره‌ی سفارش #{seller_order.pk}',
            f'{dispute.get_reason_display()}. پشتیبانی چارسو پیگیری می‌کند؛ اگر توضیحی دارید در همان گفتگو بنویسید.',
            link,
            audience=SELLER,
        )
        where = f' — فروشگاه «{seller_order.shop_name}»'
    elif dispute.from_seller:
        where = ' — از طرف فروشنده'
    else:
        where = ''

    notify_staff(
        f'درخواست پشتیبانی تازه #{dispute.pk}',
        f'{dispute.title}{where}',
        link,
    )


@transaction.atomic
def open_request(
    *,
    user,
    reason,
    description,
    subject='',
    seller_order_id=None,
    image=None,
    from_seller=False,
):
    """
    ثبت درخواست پشتیبانی. با seller_order_id درخواست خریدار درباره‌ی یکی از
    سفارش‌هایش است؛ بدون آن، درخواست کلی خریدار یا (با from_seller) فروشنده.
    """

    seller_order = None
    subject = ' '.join((subject or '').split())[:150]

    if seller_order_id is not None:
        if from_seller:
            raise ValidationError('درخواست فروشنده به سفارش خاصی وصل نمی‌شود؛ شماره‌ی سفارش را در متن بنویسید.')

        try:
            seller_order = (
                SellerOrder.objects
                .select_for_update()
                .select_related('order', 'seller__user')
                .get(pk=seller_order_id, order__user=user)
            )
        except SellerOrder.DoesNotExist:
            raise ValidationError('سفارش پیدا نشد.')

        allowed, why = order_support_eligibility(seller_order, user)

        if not allowed:
            raise ValidationError(why)

        if reason not in ORDER_REASONS:
            raise ValidationError({'reason': 'موضوع درخواست را انتخاب کنید.'})

        subject = ''
    else:
        topics = SELLER_TOPICS if from_seller else BUYER_TOPICS

        if reason not in topics:
            raise ValidationError({'reason': 'موضوع درخواست را انتخاب کنید.'})

        if len(subject) < 3:
            raise ValidationError({'subject': 'یک عنوان کوتاه برای درخواست بنویسید.'})

    description = _clean_description(description)
    _check_image(image)

    dispute = Dispute.objects.create(
        user=user,
        from_seller=from_seller,
        seller_order=seller_order,
        subject=subject,
        reason=reason,
        description=description,
    )

    if image:
        DisputeMessage.objects.create(
            dispute=dispute,
            sender=user,
            message='تصویر پیوست درخواست',
            image=image,
        )

    _notify_new_request(dispute)
    return dispute


def open_dispute(*, user, seller_order_id, reason, description, image=None):
    """درخواست پشتیبانی خریدار درباره‌ی یک سفارش (نام قبلی)."""

    return open_request(
        user=user,
        seller_order_id=seller_order_id,
        reason=reason,
        description=description,
        image=image,
    )


def user_role(dispute, user):
    """
    نقش کاربر در این درخواست:
    staff (پشتیبانی)، buyer (خریداری که درخواست داده)، seller_owner (فروشنده‌ای که
    درخواست داده)، seller (فروشنده‌ی سفارشی که خریدار درباره‌اش پرسیده) یا None.
    """

    if user.is_staff:
        return 'staff'

    if dispute.user_id == user.pk:
        return 'seller_owner' if dispute.from_seller else 'buyer'

    if dispute.seller_order_id and dispute.seller_order.seller.user_id == user.pk:
        return 'seller'

    return None


@transaction.atomic
def add_message(*, dispute_id, sender, message, image=None):
    # درخواست کلی سفارش ندارد و پیوند سفارش LEFT JOIN است؛ PostgreSQL قفل روی سمت
    # تهیِ چنین پیوندی را نمی‌پذیرد، پس فقط ردیف خود درخواست قفل می‌شود.
    dispute = (
        Dispute.objects
        .select_for_update(of=('self',))
        .select_related('user', 'seller_order__seller__user')
        .get(pk=dispute_id)
    )

    role = user_role(dispute, sender)

    if role is None:
        raise Dispute.DoesNotExist

    if not dispute.is_open:
        raise ValidationError('این درخواست بسته شده است؛ اگر کار دیگری دارید، درخواست تازه بفرستید.')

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

    # پاسخ پشتیبانی یعنی نوبت کاربر است؛ پیام کاربر یا فروشنده یعنی نوبت پشتیبانی
    dispute.answered = role == 'staff'
    dispute.save(update_fields=['answered', 'updated_at'])

    title = (
        f'پاسخ پشتیبانی به درخواست #{dispute.pk}'
        if role == 'staff'
        else f'پیام تازه در درخواست پشتیبانی #{dispute.pk}'
    )
    link = dispute.get_absolute_url()
    text = message[:200]

    if role not in ('buyer', 'seller_owner'):
        notify(dispute.user, title, text, link, audience=_owner_audience(dispute))

    if dispute.seller_order_id and role != 'seller':
        notify(dispute.seller_order.seller.user, title, text, link, audience=SELLER)

    if role != 'staff':
        notify_staff(title, text, link)

    return entry


@transaction.atomic
def withdraw_dispute(*, dispute_id, user):
    """کاربری که درخواست را داده، خودش آن را می‌بندد (مشکل حل شد)."""

    dispute = (
        Dispute.objects
        .select_for_update(of=('self',))
        .select_related('seller_order__seller__user')
        .get(pk=dispute_id, user=user)
    )

    if not dispute.is_open:
        raise ValidationError('این درخواست بسته شده است.')

    dispute.status = Dispute.Status.WITHDRAWN
    dispute.resolved_at = timezone.now()
    dispute.save()

    if dispute.seller_order_id:
        notify(
            dispute.seller_order.seller.user,
            f'خریدار درخواست پشتیبانی #{dispute.pk} را بست',
            'مشکل این سفارش از نظر خریدار حل شده است.',
            dispute.get_absolute_url(),
            audience=SELLER,
        )

    return dispute


@transaction.atomic
def resolve_dispute(
    *,
    dispute_id,
    staff,
    resolution,
    refund_amount=0,
    cancel_order=False,
    outcome=None,
):
    """
    پشتیبانی درخواست را با پاسخ پایانی می‌بندد. در درخواستِ مربوط به سفارش می‌تواند
    بازپرداخت (کامل یا جزئی) ثبت کند و سفارشِ هنوز ارسال‌نشده را لغو کند.
    (outcome فقط برای سازگاری با کدهای قدیمی پذیرفته می‌شود و اثری ندارد.)
    """

    if not staff.is_staff:
        raise ValidationError('فقط پشتیبانی می‌تواند درخواست را ببندد.')

    resolution = (resolution or '').strip()

    if not resolution:
        raise ValidationError({'resolution': 'پاسخ پایانی را بنویسید.'})

    dispute_ref = Dispute.objects.only('seller_order_id').get(pk=dispute_id)
    seller_order = None

    if dispute_ref.seller_order_id:
        seller_order = (
            SellerOrder.objects
            .select_for_update()
            .select_related('order__user', 'seller__user')
            .get(pk=dispute_ref.seller_order_id)
        )
    elif refund_amount or cancel_order:
        raise ValidationError('بازپرداخت و لغو فقط برای درخواستِ مربوط به یک سفارش است.')

    dispute = Dispute.objects.select_for_update().select_related('user').get(pk=dispute_id)

    if not dispute.is_open:
        raise ValidationError('این درخواست قبلاً بسته شده است.')

    now = timezone.now()
    refund = None

    if seller_order is not None and refund_amount:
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

    if seller_order is not None and cancel_order and seller_order.status in NOT_SHIPPED_STATUSES:
        from_status = seller_order.status
        seller_order.status = SO.CANCELLED
        seller_order.save(update_fields=['status', 'updated_at'])

        SellerOrderStatusHistory.objects.create(
            seller_order=seller_order,
            from_status=from_status,
            to_status=SO.CANCELLED,
            changed_by=staff,
            note=f'لغو در پی درخواست پشتیبانی #{dispute.pk}',
        )

        from orders.workflow import _sync_order_status

        _sync_order_status(seller_order.order)

    dispute.status = Dispute.Status.CLOSED
    dispute.answered = True
    dispute.resolution = resolution
    dispute.resolved_by = staff
    dispute.resolved_at = now
    dispute.save()

    DisputeMessage.objects.create(
        dispute=dispute,
        sender=staff,
        message=f'پاسخ پایانی پشتیبانی: {resolution}',
    )

    refund_text = f' بازپرداخت {refund.amount:,} تومان ثبت شد.' if refund else ''
    title = f'درخواست پشتیبانی #{dispute.pk} بسته شد'

    notify(
        dispute.user,
        title,
        resolution[:200] + refund_text,
        dispute.get_absolute_url(),
        audience=_owner_audience(dispute),
    )

    if seller_order is not None:
        notify(
            seller_order.seller.user,
            title,
            resolution[:200],
            dispute.get_absolute_url(),
            audience=SELLER,
        )

    return dispute
