"""
حساب فروشنده (طبق داکیومنت): پول هر سفارش تا تحویل و پایان دوره نگهداری نزد
چارسو می‌ماند؛ بعد «قابل تسویه» می‌شود و با تسویه به شبای فروشنده واریز می‌شود.
"""

import logging
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q, Sum
from django.urls import reverse
from django.utils import timezone

from core.notifications import BUYER, SELLER, notify, notify_staff
from disputes.models import Dispute, Refund
from finance.models import LedgerEntry, Payout, SellerBankAccount, normalize_iban
from orders.models import SellerOrder, SellerOrderStatusHistory

logger = logging.getLogger(__name__)

T = LedgerEntry.EntryType
ST = SellerOrder.SettlementStatus


def holding_days():
    return getattr(settings, 'FINANCE_HOLDING_DAYS', 0)


def auto_complete_days():
    return getattr(settings, 'FINANCE_AUTO_COMPLETE_DAYS', 10)


def payout_min_amount():
    return getattr(settings, 'FINANCE_PAYOUT_MIN_AMOUNT', 100000)


def _rate_text(rate):
    """۱۰.۰۰ → ۱۰ و ۱۲.۵۰ → ۱۲.۵"""
    return format(rate, 'f').rstrip('0').rstrip('.') if '.' in format(rate, 'f') else format(rate, 'f')


def _entry(*, key, seller, entry_type, description, debit=0, credit=0, **links):
    """ثبت ردیف دفتر فقط یک بار برای هر کلید (اجرای دوباره بی‌اثر است)."""

    if debit <= 0 and credit <= 0:
        return None

    existing = LedgerEntry.objects.filter(idempotency_key=key).first()

    if existing:
        return existing

    try:
        with transaction.atomic():
            return LedgerEntry.objects.create(
                idempotency_key=key,
                seller=seller,
                entry_type=entry_type,
                description=description[:300],
                debit=debit,
                credit=credit,
                **links,
            )
    except IntegrityError:
        return LedgerEntry.objects.get(idempotency_key=key)


# --------------------------------------------------
# فروش و بازپرداخت
# --------------------------------------------------

def record_sale(seller_order, now=None):
    """
    سفارش ارسال شد: طلب فروشنده و کمیسیون ثبت می‌شود. اگر دوره‌ی نگهداری صفر باشد
    (پیش‌فرض)، سهم فروشنده بلافاصله قابل تسویه است. دوباره صدا زدن (مثلاً هنگام تحویل)
    چیزی را تکرار نمی‌کند. باید داخل تراکنشی صدا زده شود که سفارش فروشنده در آن قفل است.
    """

    now = now or timezone.now()

    _entry(
        key=f'sale-{seller_order.pk}',
        seller=seller_order.seller,
        seller_order=seller_order,
        entry_type=T.SALE,
        credit=seller_order.total_price,
        description=f'فروش سفارش #{seller_order.order_id}',
    )
    _entry(
        key=f'commission-{seller_order.pk}',
        seller=seller_order.seller,
        seller_order=seller_order,
        entry_type=T.COMMISSION,
        debit=seller_order.commission_amount,
        description=f'کمیسیون {_rate_text(seller_order.commission_rate)}٪ سفارش #{seller_order.order_id}',
    )

    if seller_order.settlement_status == ST.NONE:
        shipped = seller_order.shipped_at or seller_order.delivered_at or now
        days = holding_days()
        seller_order.settlement_status = ST.HOLDING if days > 0 else ST.SETTLEABLE
        seller_order.settlement_available_at = shipped + timedelta(days=days)
        seller_order.save(update_fields=['settlement_status', 'settlement_available_at', 'updated_at'])

    # بازپرداخت‌هایی که پیش از تحویل انجام شده‌اند (مثلاً اعتراض با بازپرداخت جزئی)
    for refund in Refund.objects.filter(seller_order=seller_order, status=Refund.Status.DONE):
        refund.seller_order = seller_order
        record_refund(refund)


def record_refund(refund):
    """
    بازپرداخت انجام‌شده برای سفارشی که طلبش ثبت شده بود، از طلب فروشنده کم می‌شود
    و کمیسیون همان بخش برمی‌گردد. برای سفارشِ تحویل‌نشده ردیفی لازم نیست.
    """

    seller_order = refund.seller_order

    if seller_order is None or seller_order.settlement_status == ST.NONE:
        return

    _entry(
        key=f'refund-{refund.pk}',
        seller=seller_order.seller,
        seller_order=seller_order,
        refund=refund,
        entry_type=T.REFUND,
        debit=refund.amount,
        description=f'بازپرداخت #{refund.pk} سفارش #{seller_order.order_id}',
    )

    if seller_order.total_price:
        reversal = int(
            (
                Decimal(seller_order.commission_amount) * refund.amount
                / Decimal(seller_order.total_price)
            ).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        )

        _entry(
            key=f'refund-commission-{refund.pk}',
            seller=seller_order.seller,
            seller_order=seller_order,
            refund=refund,
            entry_type=T.COMMISSION_REVERSAL,
            credit=min(reversal, seller_order.commission_amount),
            description=f'برگشت کمیسیون بازپرداخت #{refund.pk}',
        )


# --------------------------------------------------
# مانده‌ها
# --------------------------------------------------

def _total(queryset):
    totals = queryset.aggregate(credit=Sum('credit'), debit=Sum('debit'))
    return (totals['credit'] or 0) - (totals['debit'] or 0)


def _disputed_settleable(seller):
    """سفارش‌های قابل تسویه‌ای که اعتراض باز یا بازپرداخت در انتظار دارند؛ تا روشن شدن نتیجه تسویه نمی‌شوند."""

    return (
        SellerOrder.objects
        .filter(seller=seller, settlement_status=ST.SETTLEABLE)
        .filter(_open_dispute_or_refund())
    )


def seller_balances(seller):
    """در دوره نگهداری، قابل تسویه، کنار گذاشته به خاطر اعتراض باز، در انتظار واریز و واریزشده."""

    entries = LedgerEntry.objects.filter(seller=seller)
    holding = _total(entries.filter(seller_order__settlement_status=ST.HOLDING))
    disputed = _total(entries.filter(seller_order__in=_disputed_settleable(seller)))
    available = _total(
        entries.filter(
            Q(seller_order__isnull=True) | ~Q(seller_order__settlement_status=ST.HOLDING)
        )
    ) - disputed

    pending_payouts = (
        Payout.objects
        .filter(seller=seller, status=Payout.Status.PENDING)
        .aggregate(total=Sum('amount'))['total']
        or 0
    )
    paid = (
        Payout.objects
        .filter(seller=seller, status=Payout.Status.PAID)
        .aggregate(total=Sum('amount'))['total']
        or 0
    )

    return {
        'holding': holding,
        'available': available,
        'disputed': disputed,
        'pending_payouts': pending_payouts,
        'paid': paid,
    }


# --------------------------------------------------
# کارهای دوره‌ای
# --------------------------------------------------

def _open_dispute_or_refund():
    return (
        Exists(Dispute.objects.filter(seller_order=OuterRef('pk'), status=Dispute.Status.OPEN))
        | Exists(Refund.objects.filter(seller_order=OuterRef('pk'), status=Refund.Status.PENDING))
    )


def auto_complete_shipped_orders(now=None):
    """سفارش ارسال‌شده‌ای که چند روز از ارسالش گذشته و اعتراض بازی ندارد، تحویل‌شده ثبت می‌شود."""

    from orders.workflow import _sync_order_status

    now = now or timezone.now()
    cutoff = now - timedelta(days=auto_complete_days())
    ids = list(
        SellerOrder.objects
        .filter(status=SellerOrder.Status.SHIPPED, shipped_at__lte=cutoff)
        .exclude(_open_dispute_or_refund())
        .values_list('id', flat=True)
    )

    done = 0

    for seller_order_id in ids:
        try:
            with transaction.atomic():
                seller_order = (
                    SellerOrder.objects
                    .select_for_update()
                    .select_related('order__user', 'seller__user')
                    .filter(pk=seller_order_id, status=SellerOrder.Status.SHIPPED)
                    .first()
                )

                if seller_order is None:
                    continue

                seller_order.status = SellerOrder.Status.COMPLETED
                seller_order.delivered_at = now
                seller_order.save(update_fields=['status', 'delivered_at', 'updated_at'])

                SellerOrderStatusHistory.objects.create(
                    seller_order=seller_order,
                    from_status=SellerOrder.Status.SHIPPED,
                    to_status=SellerOrder.Status.COMPLETED,
                    note=f'تأیید خودکار {auto_complete_days()} روز بعد از ارسال',
                )

                _sync_order_status(seller_order.order)
                record_sale(seller_order, now)

                notify(
                    seller_order.order.user,
                    f'سفارش #{seller_order.order_id} تحویل‌شده ثبت شد',
                    f'{auto_complete_days()} روز از ارسال گذشت و سفارش تحویل‌شده ثبت شد. '
                    'اگر سفارش به دستتان نرسیده، اعتراض ثبت کنید.',
                    reverse('orders:order_detail', args=[seller_order.order_id]),
                    audience=BUYER,
                )
        except Exception:
            logger.exception('Auto-completing seller order #%s failed', seller_order_id)
            continue

        done += 1

    return done


def release_holdings(now=None):
    """پایان دوره نگهداری بدون اعتراض باز یا بازپرداخت در انتظار: قابل تسویه."""

    now = now or timezone.now()
    ids = list(
        SellerOrder.objects
        .filter(settlement_status=ST.HOLDING, settlement_available_at__lte=now)
        .exclude(_open_dispute_or_refund())
        .values_list('id', flat=True)
    )

    released = 0

    for seller_order_id in ids:
        with transaction.atomic():
            updated = SellerOrder.objects.filter(
                pk=seller_order_id,
                settlement_status=ST.HOLDING,
            ).update(settlement_status=ST.SETTLEABLE, updated_at=now)

        released += updated

    return released


# --------------------------------------------------
# حساب بانکی و تسویه
# --------------------------------------------------

def default_bank_account(seller):
    return (
        SellerBankAccount.objects
        .filter(
            seller=seller,
            is_active=True,
            is_default=True,
            status=SellerBankAccount.Status.VERIFIED,
        )
        .first()
    )


@transaction.atomic
def add_bank_account(*, seller, iban, owner_name, bank_name=''):
    account = SellerBankAccount(
        seller=seller,
        iban=normalize_iban(iban),
        owner_name=(owner_name or '').strip(),
        bank_name=(bank_name or '').strip(),
    )
    account.full_clean()

    has_default = SellerBankAccount.objects.filter(
        seller=seller, is_active=True, is_default=True,
    ).exists()
    account.is_default = not has_default
    account.save()

    notify_staff(
        f'حساب بانکی تازه برای تأیید: «{seller.shop_name}»',
        f'{account.owner_name} — {account.iban}',
        reverse('staff:bank_accounts'),
    )

    return account


@transaction.atomic
def set_default_account(*, seller, account_id):
    account = SellerBankAccount.objects.select_for_update().get(
        pk=account_id, seller=seller, is_active=True,
    )

    if account.status != SellerBankAccount.Status.VERIFIED:
        raise ValidationError('فقط حساب تأییدشده را می‌توان پیش‌فرض کرد.')

    SellerBankAccount.objects.filter(seller=seller, is_default=True).exclude(pk=account.pk).update(is_default=False)
    account.is_default = True
    account.save(update_fields=['is_default'])
    return account


@transaction.atomic
def deactivate_account(*, seller, account_id):
    account = SellerBankAccount.objects.select_for_update().get(
        pk=account_id, seller=seller, is_active=True,
    )

    if Payout.objects.filter(bank_account=account, status=Payout.Status.PENDING).exists():
        raise ValidationError('برای این حساب تسویه در انتظار واریز هست.')

    account.is_active = False
    account.is_default = False
    account.save(update_fields=['is_active', 'is_default'])
    _ensure_default(seller)
    return account


def _ensure_default(seller):
    """اگر حساب پیش‌فرضِ تأییدشده‌ای نمانده، قدیمی‌ترین حساب تأییدشده پیش‌فرض می‌شود."""

    active = SellerBankAccount.objects.select_for_update().filter(seller=seller, is_active=True)

    if active.filter(is_default=True, status=SellerBankAccount.Status.VERIFIED).exists():
        return

    candidate = active.filter(status=SellerBankAccount.Status.VERIFIED).order_by('id').first()

    if candidate is None:
        return

    active.filter(is_default=True).update(is_default=False)
    candidate.is_default = True
    candidate.save(update_fields=['is_default'])


@transaction.atomic
def verify_bank_account(*, account_id, by=None):
    account = SellerBankAccount.objects.select_for_update().select_related('seller__user').get(pk=account_id)

    if account.status == SellerBankAccount.Status.VERIFIED:
        return account

    account.status = SellerBankAccount.Status.VERIFIED
    account.rejection_reason = ''
    account.save(update_fields=['status', 'rejection_reason'])
    _ensure_default(account.seller)

    notify(
        account.seller.user,
        'حساب بانکی شما تأیید شد',
        f'شبای {account.masked_iban} به نام {account.owner_name} برای تسویه آماده است.',
        reverse('finance:seller_finance'),
        audience=SELLER,
    )

    return account


@transaction.atomic
def reject_bank_account(*, account_id, by=None, reason=''):
    reason = (reason or '').strip()

    if not reason:
        raise ValidationError({'rejection_reason': 'دلیل رد حساب را بنویسید.'})

    account = SellerBankAccount.objects.select_for_update().select_related('seller__user').get(pk=account_id)

    if Payout.objects.filter(bank_account=account, status=Payout.Status.PENDING).exists():
        raise ValidationError('برای این حساب تسویه در انتظار واریز هست؛ اول آن را لغو کنید.')

    account.status = SellerBankAccount.Status.REJECTED
    account.rejection_reason = reason[:300]
    account.is_default = False
    account.save(update_fields=['status', 'rejection_reason', 'is_default'])
    _ensure_default(account.seller)

    notify(
        account.seller.user,
        'حساب بانکی شما تأیید نشد',
        f'شبای {account.masked_iban}: {account.rejection_reason}',
        reverse('finance:seller_finance'),
        audience=SELLER,
    )

    return account


@transaction.atomic
def create_payout(*, seller, created_by=None, minimum=None):
    """
    تسویه کل مانده قابل تسویه فروشنده به حساب پیش‌فرض تأییدشده‌اش.
    همه سفارش‌های قابل تسویه «تسویه‌شده» و به این تسویه وصل می‌شوند.
    """

    from sellers.models import SellerProfile

    # قفل فروشنده: دو تسویه هم‌زمان برای یک فروشنده ساخته نمی‌شود
    seller = SellerProfile.objects.select_for_update().get(pk=seller.pk)
    account = default_bank_account(seller)

    if account is None:
        raise ValidationError('فروشنده حساب بانکی تأییدشده پیش‌فرض ندارد.')

    # سفارشی که اعتراض باز یا بازپرداخت در انتظار دارد، تا روشن شدن نتیجه تسویه نمی‌شود
    orders = list(
        SellerOrder.objects
        .select_for_update()
        .filter(seller=seller, settlement_status=ST.SETTLEABLE)
        .exclude(_open_dispute_or_refund())
    )

    # مبلغ دقیقاً از همین سفارش‌های قفل‌شده و ردیف‌های قبلی حساب می‌شود؛ سفارشی که
    # هم‌زمان قابل تسویه شود، برای تسویه بعدی می‌ماند
    amount = _total(
        LedgerEntry.objects.filter(seller=seller).filter(
            Q(seller_order__isnull=True)
            | Q(seller_order__in=[o.pk for o in orders])
            | Q(seller_order__settlement_status=ST.SETTLED)
        )
    )
    minimum = payout_min_amount() if minimum is None else minimum

    if amount <= 0 or amount < minimum:
        raise ValidationError(f'مانده قابل تسویه ({amount:,} تومان) کمتر از حداقل تسویه است.')

    payout = Payout.objects.create(
        seller=seller,
        bank_account=account,
        iban=account.iban,
        owner_name=account.owner_name,
        amount=amount,
        created_by=created_by,
    )
    payout.seller_orders.set(orders)

    SellerOrder.objects.filter(pk__in=[o.pk for o in orders]).update(settlement_status=ST.SETTLED)

    _entry(
        key=f'payout-{payout.pk}',
        seller=seller,
        payout=payout,
        entry_type=T.PAYOUT,
        debit=amount,
        description=f'تسویه #{payout.pk} به شبای {account.masked_iban}',
        created_by=created_by,
    )

    notify(
        seller.user,
        f'تسویه {amount:,} تومان در حال واریز است',
        f'به شبای {account.masked_iban}. پس از واریز، کد پیگیری را اطلاع می‌دهیم.',
        reverse('finance:seller_finance'),
        audience=SELLER,
    )
    notify_staff(
        f'تسویه #{payout.pk} آماده واریز: {amount:,} تومان',
        f'فروشگاه «{seller.shop_name}» — {account.iban}',
        reverse('staff:payouts'),
    )

    return payout


def create_due_payouts(created_by=None):
    """کار دوره‌ای: برای همه فروشندگانی که مانده کافی و حساب تأییدشده دارند."""

    from sellers.models import SellerProfile

    created = []
    sellers = SellerProfile.objects.filter(
        bank_accounts__is_default=True,
        bank_accounts__is_active=True,
        bank_accounts__status=SellerBankAccount.Status.VERIFIED,
    ).distinct()

    for seller in sellers:
        try:
            created.append(create_payout(seller=seller, created_by=created_by))
        except ValidationError:
            continue

    return created


@transaction.atomic
def mark_payout_paid(*, payout_id, by, reference, note=''):
    reference = (reference or '').strip()

    if not reference:
        raise ValidationError({'reference': 'کد پیگیری واریز را وارد کنید.'})

    payout = Payout.objects.select_for_update().select_related('seller__user').get(pk=payout_id)

    if payout.status != Payout.Status.PENDING:
        raise ValidationError('فقط تسویه در انتظار را می‌توان واریزشده ثبت کرد.')

    payout.status = Payout.Status.PAID
    payout.reference = reference[:100]
    payout.paid_at = timezone.now()

    if note:
        payout.note = note

    payout.save()

    notify(
        payout.seller.user,
        f'مبلغ {payout.amount:,} تومان به حساب شما واریز شد',
        f'کد پیگیری: {payout.reference}',
        reverse('finance:seller_finance'),
        audience=SELLER,
    )

    return payout


@transaction.atomic
def cancel_payout(*, payout_id, by, note=''):
    """واریز انجام نشد (مثلاً شبای اشتباه): مبلغ به مانده و سفارش‌ها به «قابل تسویه» برمی‌گردند."""

    from sellers.models import SellerProfile

    seller_id = Payout.objects.values_list('seller_id', flat=True).get(pk=payout_id)
    SellerProfile.objects.select_for_update().get(pk=seller_id)
    payout = Payout.objects.select_for_update().get(pk=payout_id)

    if payout.status != Payout.Status.PENDING:
        raise ValidationError('فقط تسویه در انتظار را می‌توان لغو کرد.')

    payout.status = Payout.Status.CANCELLED

    if note:
        payout.note = note

    payout.save()

    original = LedgerEntry.objects.filter(payout=payout, entry_type=T.PAYOUT).first()

    _entry(
        key=f'payout-reversal-{payout.pk}',
        seller=payout.seller,
        payout=payout,
        reverses=original,
        entry_type=T.PAYOUT_REVERSAL,
        credit=payout.amount,
        description=f'برگشت تسویه لغوشده #{payout.pk}',
        created_by=by,
    )

    payout.seller_orders.filter(settlement_status=ST.SETTLED).update(settlement_status=ST.SETTLEABLE)
    return payout
