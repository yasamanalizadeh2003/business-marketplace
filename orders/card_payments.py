"""
واریز به کارت، به‌جای درگاه پرداخت.

روشن و خاموش کردنش و شماره کارت چارسو در پنل مدیریت (تنظیمات) است. خریدار پول را به
کارت می‌فرستد و رسیدش را ثبت می‌کند؛ مدیر بعد از دیدن پول در حساب بانکی رسید را تأیید
می‌کند و از آنجا به بعد سفارش مثل پرداخت آنلاین پیش می‌رود.

ترتیب قفل‌ها مثل payment_services است: اول سفارش، بعد پرداخت.
"""

import re
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core.banking import DIGITS
from core.jalali import format_date
from core.models import PlatformSetting
from core.notifications import BUYER, notify, notify_staff
from orders.models import CardReceipt, Order, Payment
from orders.payment_services import (
    IN_REVIEW,
    order_is_payable,
    receipt_in_review,
    settle_received_payment,
)
from orders.services import _close_unpaid_order, extend_payment_deadline

CARD_GATEWAY = Payment.CARD_GATEWAY

# nginx درخواست‌های بزرگ‌تر از ۱۰ مگابایت را نمی‌پذیرد
MAX_RECEIPT_BYTES = 8 * 1024 * 1024

# وضعیت صفحه‌ی واریز برای یک سفارش
OPEN = 'open'        # مهلت دارد: شماره کارت و فرم رسید
LATE = 'late'        # مهلت گذشته: فقط فرم رسید، برای کسی که قبلاً واریز کرده
REVIEWING = 'review'  # رسید منتظر بررسی است
CLOSED = 'closed'    # رسید تازه پذیرفته نمی‌شود


def platform_card():
    """تنظیمات سایت، اگر شماره کارت چارسو ثبت شده باشد؛ وگرنه None."""

    return PlatformSetting.objects.filter(singleton_key=1).exclude(card_number='').first()


def receipt_state(order, now=None):
    now = now or timezone.now()

    if order.payment_status != Order.PaymentStatus.UNPAID:
        return CLOSED

    if receipt_in_review(order):
        return REVIEWING

    if order_is_payable(order, now):
        return OPEN

    if order.status not in (Order.Status.PENDING_PAYMENT, Order.Status.EXPIRED, Order.Status.CANCELLED):
        return CLOSED

    last_day = (order.payment_expires_at or order.created_at) + timedelta(days=settings.CARD_LATE_RECEIPT_DAYS)

    if now >= last_day:
        return CLOSED

    # پولِ جامانده یک بار تأیید و برای برگشت ثبت شده است
    if order.payments.filter(
        gateway=CARD_GATEWAY,
        status__in=[*Payment.NEEDS_REFUND_STATUSES, Payment.Status.REFUNDED],
    ).exists():
        return CLOSED

    return LATE


def clean_tracking_code(value):
    code = ''.join(str(value or '').translate(DIGITS).split())

    if not re.fullmatch(r'[0-9A-Za-z/_-]{4,40}', code):
        raise ValidationError({'tracking_code': 'شماره پیگیری را از روی رسید بنویسید (دست‌کم ۴ رقم).'})

    return code


def clean_last4(value):
    last4 = ''.join(str(value or '').translate(DIGITS).split())

    if not re.fullmatch(r'[0-9]{4}', last4):
        raise ValidationError({'payer_last4': 'فقط ۴ رقم آخر کارت را بنویسید.'})

    return last4


def submit_receipt(*, order_id, user, tracking_code, payer_last4, image, note=''):
    """خریدار پول را واریز کرده و رسیدش را می‌فرستد؛ سفارش تا تصمیم مدیر نگه داشته می‌شود."""

    code = clean_tracking_code(tracking_code)
    last4 = clean_last4(payer_last4)

    if not image:
        raise ValidationError({'image': 'تصویر رسید را انتخاب کنید.'})

    if image.size > MAX_RECEIPT_BYTES:
        raise ValidationError({'image': 'حجم تصویر باید کمتر از ۸ مگابایت باشد.'})

    card = platform_card()

    if card is None:
        raise ValidationError('شماره کارت چارسو ثبت نشده است؛ لطفاً به پشتیبانی خبر دهید.')

    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id, user=user)
        state = receipt_state(order)

        if state == REVIEWING:
            raise ValidationError(IN_REVIEW)

        if state == CLOSED:
            raise ValidationError('برای این سفارش رسید تازه ثبت نمی‌شود؛ اگر پولی واریز کرده‌اید از پشتیبانی پیگیری کنید.')

        payment = Payment.objects.create(
            order=order,
            amount=order.total_price,
            status=Payment.Status.REVIEW,
            gateway=CARD_GATEWAY,
            gateway_reference=code,
            card_pan=f'************{last4}',
        )
        receipt = CardReceipt.objects.create(
            payment=payment,
            tracking_code=code,
            payer_last4=last4,
            image=image,
            note=' '.join((note or '').split())[:300],
            to_card=card.card_number,
        )

        notify_staff(
            f'رسید واریز سفارش #{order.pk} منتظر بررسی است',
            f'{order.total_price:,} تومان، شماره پیگیری {code}. بعد از دیدن پول در حساب بانکی تأیید کنید.',
            reverse('staff:receipts'),
        )

    return receipt


def _lock_for_review(payment_id):
    """سفارش و پرداختِ رسیدی که هنوز بررسی نشده است، قفل‌شده."""

    order_id = Payment.objects.values_list('order_id', flat=True).get(
        pk=payment_id, gateway=CARD_GATEWAY, receipt__isnull=False,
    )
    order = Order.objects.select_for_update().get(pk=order_id)
    payment = Payment.objects.select_for_update().get(pk=payment_id)

    if payment.status != Payment.Status.REVIEW:
        raise ValidationError('این رسید قبلاً بررسی شده است.')

    return order, payment


def _mark_reviewed(payment, by, now):
    CardReceipt.objects.filter(payment=payment).update(reviewed_by=by, reviewed_at=now)


@transaction.atomic
def approve_receipt(*, payment_id, by):
    """مدیر پول را در حساب بانکی دیده است. خروجی: پرداخت با وضعیت نهایی."""

    now = timezone.now()
    order, payment = _lock_for_review(payment_id)

    payment.verified_at = now
    settle_received_payment(order, payment, now)
    _mark_reviewed(payment, by, now)

    return payment


@transaction.atomic
def reject_receipt(*, payment_id, by, reason, close_order=False):
    """
    پولی با این مشخصات در حساب نیست. خریدار تا CARD_RETRY_HOURS ساعت رسید درست را
    می‌فرستد؛ با close_order سفارش همان لحظه بسته و کالایش آزاد می‌شود.
    """

    reason = ' '.join((reason or '').split())[:300]

    if not reason:
        raise ValidationError('دلیل رد رسید را بنویسید؛ برای خریدار فرستاده می‌شود.')

    now = timezone.now()
    order, payment = _lock_for_review(payment_id)

    payment.status = Payment.Status.FAILED
    payment.failure_reason = reason
    payment.save(update_fields=['status', 'failure_reason', 'updated_at'])
    _mark_reviewed(payment, by, now)

    link = reverse('orders:order_detail', args=[order.pk])

    if order.status == Order.Status.PENDING_PAYMENT and order.payment_status == Order.PaymentStatus.UNPAID:
        if close_order:
            _close_unpaid_order(
                order,
                now,
                final_status=Order.Status.EXPIRED,
                note='رسید واریز تأیید نشد',
                reason='رسید واریز تأیید نشد.',
                actor=by,
            )
            outcome = 'سفارش بسته شد و کالاهای آن آزاد شدند.'
        else:
            extend_payment_deadline(order, now + timedelta(hours=settings.CARD_RETRY_HOURS))
            outcome = (
                f'تا {format_date(order.payment_expires_at, with_time=True)} '
                'می‌توانید رسید درست را بفرستید.'
            )
            link = reverse('orders:card_payment', args=[order.pk])
    else:
        outcome = 'اگر پول از حسابتان کم شده، از پشتیبانی پیگیری کنید.'

    notify(
        order.user,
        f'رسید واریز سفارش #{order.pk} تأیید نشد',
        f'دلیل: {reason.rstrip(".")}. {outcome}',
        link,
        audience=BUYER,
    )

    return payment


def repeated_tracking_codes(payments):
    """
    رسیدهایی که شماره پیگیری‌شان برای سفارش دیگری هم فرستاده شده است:
    {شناسه‌ی پرداخت: [شماره‌ی سفارش‌های دیگر]}. ممکن است اتفاقی باشد، پس فقط هشدار است.
    """

    codes = {payment.receipt.tracking_code for payment in payments}
    orders_by_code = {}

    for code, order_id in (
        CardReceipt.objects
        .filter(tracking_code__in=codes)
        .values_list('tracking_code', 'payment__order_id')
    ):
        orders_by_code.setdefault(code, set()).add(order_id)

    return {
        payment.pk: sorted(orders_by_code.get(payment.receipt.tracking_code, set()) - {payment.order_id})
        for payment in payments
    }
