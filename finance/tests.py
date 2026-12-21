import shutil
import tempfile
from datetime import timedelta
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Notification
from core.testing import default_variant, make_product, make_seller, make_user, pay_order, place_order
from disputes.models import Dispute, Refund
from disputes.services import complete_refund, create_refund, open_dispute, resolve_dispute, successful_payment
from finance.models import LedgerEntry, Payout, SellerBankAccount, normalize_iban, validate_iban
from finance.services import (
    add_bank_account,
    auto_complete_shipped_orders,
    cancel_payout,
    create_due_payouts,
    create_payout,
    mark_payout_paid,
    reject_bank_account,
    release_holdings,
    seller_balances,
    verify_bank_account,
)
from orders.models import SellerOrder
from orders.workflow import BUYER, SELLER, change_seller_order_status

S = SellerOrder.Status
ST = SellerOrder.SettlementStatus
T = LedgerEntry.EntryType

# قیمت ۱۰۰٬۰۰۰ × ۲ + ارسال ۳۰٬۰۰۰؛ کمیسیون ۱۰٪ فقط روی کالا
ORDER_TOTAL = 230000
COMMISSION = 20000
NET = ORDER_TOTAL - COMMISSION


def make_iban(account='123456789012', bank='017'):
    """شبای معتبر با رقم کنترل درست."""
    bban = f'0{bank}000000{account}'[-22:].rjust(22, '0')
    check = 98 - int(bban + '182700') % 97
    return f'IR{check:02d}{bban}'


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake', FINANCE_PAYOUT_MIN_AMOUNT=100000)
class FinanceBase(TestCase):

    def setUp(self):
        self.private = tempfile.mkdtemp()
        self.override = override_settings(PRIVATE_MEDIA_ROOT=self.private)
        self.override.enable()

        self.seller = make_seller()
        self.buyer = make_user('09127777777')
        self.staff = make_user('09120000099', is_staff=True, is_superuser=True)
        self.product = make_product(self.seller, 'کیف چرمی', stock_quantity=10)
        self.seller_order = self._paid_order()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.private, ignore_errors=True)

    def _paid_order(self):
        order = place_order(self.buyer, default_variant(self.product), quantity=2)
        pay_order(order)
        return order.seller_orders.get()

    def _step(self, seller_order, status, role=SELLER):
        actor = self.seller.user if role == SELLER else self.buyer
        change_seller_order_status(
            seller_order_id=seller_order.pk, to_status=status, actor=actor, role=role,
        )
        seller_order.refresh_from_db()

    def _ship(self, seller_order=None):
        seller_order = seller_order or self.seller_order
        self._step(seller_order, S.ACCEPTED)
        self._step(seller_order, S.SHIPPED)
        return seller_order

    def _deliver(self, seller_order=None):
        seller_order = self._ship(seller_order)
        self._step(seller_order, S.COMPLETED, role=BUYER)
        return seller_order

    def _release(self, seller_order=None):
        seller_order = seller_order or self.seller_order
        release_holdings(now=seller_order.settlement_available_at + timedelta(minutes=1))
        seller_order.refresh_from_db()

    def _verified_account(self):
        account = add_bank_account(seller=self.seller, iban=make_iban(), owner_name='مریم احمدی')
        return verify_bank_account(account_id=account.pk, by=self.staff)

    def _refund(self, seller_order, amount, *, complete=True):
        with transaction.atomic():
            refund = create_refund(
                payment=successful_payment(seller_order.order),
                amount=amount,
                reason=Refund.Reason.DISPUTE,
                seller_order=seller_order,
                requested_by=self.staff,
            )

        if complete:
            complete_refund(refund_id=refund.pk, by=self.staff, reference='RF-1')

        return refund


class IbanTests(TestCase):

    def test_valid_and_normalized(self):
        iban = make_iban()
        validate_iban(iban)

        spaced = ' '.join(iban[i:i + 4] for i in range(0, 26, 4)).lower()
        self.assertEqual(normalize_iban(spaced), iban)

        persian = iban[2:].translate(str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹'))
        self.assertEqual(normalize_iban(persian), iban)

    def test_invalid(self):
        iban = make_iban()
        wrong = iban[:-1] + str((int(iban[-1]) + 1) % 10)

        for value in (wrong, iban[:-2], 'IR12ABC', ''):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                validate_iban(value)


class SaleAndHoldingTests(FinanceBase):

    def test_shipping_records_sale_and_makes_it_payable_at_once(self):
        self._ship()

        entries = {e.entry_type: e for e in LedgerEntry.objects.filter(seller_order=self.seller_order)}
        self.assertEqual(entries[T.SALE].credit, ORDER_TOTAL)
        self.assertEqual(entries[T.COMMISSION].debit, COMMISSION)

        self.seller_order.refresh_from_db()
        self.assertEqual(self.seller_order.settlement_status, ST.SETTLEABLE)
        self.assertEqual(seller_balances(self.seller)['holding'], 0)
        self.assertEqual(seller_balances(self.seller)['available'], NET)

        # ثبت دوباره همان فروش (مثلاً هنگام تحویل) بی‌اثر است
        from finance.services import record_sale

        record_sale(self.seller_order)
        self._step(self.seller_order, S.COMPLETED, role=BUYER)
        self.assertEqual(LedgerEntry.objects.count(), 2)
        self.assertEqual(seller_balances(self.seller)['available'], NET)

    @override_settings(FINANCE_HOLDING_DAYS=7)
    def test_optional_holding_period_starts_at_shipping(self):
        self._ship()
        self.seller_order.refresh_from_db()

        self.assertEqual(self.seller_order.settlement_status, ST.HOLDING)
        self.assertEqual(
            self.seller_order.settlement_available_at,
            self.seller_order.shipped_at + timedelta(days=7),
        )
        self.assertEqual(seller_balances(self.seller)['holding'], NET)

    def test_delivery_notification_uses_seller_audience(self):
        self._deliver()

        notification = Notification.objects.filter(user=self.seller.user, title__contains='تحویل شد').get()
        self.assertEqual(notification.audience, Notification.Audience.SELLER)

    def test_unshipped_or_rejected_orders_have_no_entries(self):
        self._step(self.seller_order, S.ACCEPTED)
        self.assertFalse(LedgerEntry.objects.exists())

        rejected = self._paid_order()
        change_seller_order_status(
            seller_order_id=rejected.pk, to_status=S.REJECTED,
            actor=self.seller.user, role=SELLER, note='مواد اولیه تمام شد',
        )
        self.assertFalse(LedgerEntry.objects.exists())

    @override_settings(FINANCE_HOLDING_DAYS=7)
    def test_release_after_holding_period(self):
        self._deliver()

        self.assertEqual(release_holdings(now=timezone.now() + timedelta(days=6)), 0)
        self._release()

        self.assertEqual(self.seller_order.settlement_status, ST.SETTLEABLE)
        balances = seller_balances(self.seller)
        self.assertEqual((balances['holding'], balances['available']), (0, NET))

    @override_settings(FINANCE_HOLDING_DAYS=7)
    def test_open_dispute_or_pending_refund_blocks_release(self):
        self._deliver()
        dispute = open_dispute(
            user=self.buyer, seller_order_id=self.seller_order.pk,
            reason=Dispute.Reason.DAMAGED, description='کیف پاره رسیده است.',
        )

        self._release()
        self.assertEqual(self.seller_order.settlement_status, ST.HOLDING)

        resolve_dispute(
            dispute_id=dispute.pk, staff=self.staff, outcome='buyer',
            resolution='نیمی از مبلغ برمی‌گردد.', refund_amount=100000,
        )
        self._release()
        self.assertEqual(self.seller_order.settlement_status, ST.HOLDING)

        refund = Refund.objects.get()
        complete_refund(refund_id=refund.pk, by=self.staff, reference='RF-7')
        self._release()
        self.assertEqual(self.seller_order.settlement_status, ST.SETTLEABLE)

        # ۱۰۰٬۰۰۰ برگشت و کمیسیون همان بخش (۲۰٬۰۰۰ × ۱۰۰٬۰۰۰ ÷ ۲۳۰٬۰۰۰ ≈ ۸٬۶۹۶) هم برگشت
        self.assertEqual(LedgerEntry.objects.get(entry_type=T.REFUND).debit, 100000)
        self.assertEqual(LedgerEntry.objects.get(entry_type=T.COMMISSION_REVERSAL).credit, 8696)
        self.assertEqual(seller_balances(self.seller)['available'], NET - 100000 + 8696)

    def test_refund_after_shipping_is_deducted_from_payable(self):
        self._ship()
        dispute = open_dispute(
            user=self.buyer, seller_order_id=self.seller_order.pk,
            reason=Dispute.Reason.NOT_AS_DESCRIBED, description='رنگ با عکس فرق دارد.',
        )
        resolve_dispute(
            dispute_id=dispute.pk, staff=self.staff, outcome='buyer',
            resolution='تخفیف جزئی بابت رنگ.', refund_amount=50000,
        )
        complete_refund(refund_id=Refund.objects.get().pk, by=self.staff, reference='RF-2')

        self.assertEqual(LedgerEntry.objects.get(entry_type=T.REFUND).debit, 50000)
        self.assertEqual(seller_balances(self.seller)['available'], NET - 50000 + 4348)

    def test_full_refund_leaves_nothing(self):
        self._deliver()
        self._refund(self.seller_order, ORDER_TOTAL)

        self.assertEqual(seller_balances(self.seller)['holding'], 0)


class AutoCompleteTests(FinanceBase):

    def _age_shipment(self, seller_order, days):
        SellerOrder.objects.filter(pk=seller_order.pk).update(
            shipped_at=timezone.now() - timedelta(days=days),
        )

    def test_old_shipments_complete_automatically(self):
        self._ship()
        recent = self._ship(self._paid_order())
        disputed = self._ship(self._paid_order())

        self._age_shipment(self.seller_order, 11)
        self._age_shipment(recent, 3)
        self._age_shipment(disputed, 11)
        open_dispute(
            user=self.buyer, seller_order_id=disputed.pk,
            reason=Dispute.Reason.NOT_DELIVERED, description='هنوز نرسیده است.',
        )

        self.assertEqual(auto_complete_shipped_orders(), 1)

        self.seller_order.refresh_from_db()
        self.assertEqual(self.seller_order.status, S.COMPLETED)
        self.assertEqual(self.seller_order.order.status, 'COMPLETED')
        self.assertEqual(self.seller_order.settlement_status, ST.SETTLEABLE)

        history = self.seller_order.status_history.latest('id')
        self.assertIsNone(history.changed_by)
        self.assertIn('تأیید خودکار', history.note)

        self.assertTrue(Notification.objects.filter(user=self.buyer, title__contains='تحویل‌شده ثبت شد').exists())

        recent.refresh_from_db()
        disputed.refresh_from_db()
        self.assertEqual((recent.status, disputed.status), (S.SHIPPED, S.SHIPPED))

    def test_command_runs_finance_jobs(self):
        self._ship()
        self._age_shipment(self.seller_order, 11)

        out = StringIO()
        call_command('release_expired_orders', stdout=out)

        self.assertIn('1 سفارش ارسال‌شده', out.getvalue())
        self.seller_order.refresh_from_db()
        self.assertEqual(self.seller_order.status, S.COMPLETED)


class BankAccountTests(FinanceBase):

    def test_add_verify_reject_and_default(self):
        first = add_bank_account(seller=self.seller, iban=make_iban('111111111111'), owner_name='مریم احمدی')
        self.assertEqual(first.status, SellerBankAccount.Status.PENDING)
        self.assertTrue(first.is_default)
        self.assertTrue(Notification.objects.filter(user=self.staff, title__contains='حساب بانکی تازه').exists())

        with self.assertRaises(ValidationError):
            add_bank_account(seller=self.seller, iban=make_iban('111111111111'), owner_name='مریم احمدی')

        second = add_bank_account(seller=self.seller, iban=make_iban('222222222222'), owner_name='مریم احمدی')
        self.assertFalse(second.is_default)

        # رد حساب پیش‌فرض و تأیید دومی: دومی پیش‌فرض می‌شود
        with self.assertRaises(ValidationError):
            reject_bank_account(account_id=first.pk, by=self.staff, reason='')

        reject_bank_account(account_id=first.pk, by=self.staff, reason='نام صاحب حساب با فروشنده یکی نیست.')
        verify_bank_account(account_id=second.pk, by=self.staff)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)
        self.assertTrue(Notification.objects.filter(user=self.seller.user, title='حساب بانکی شما تأیید شد').exists())


class PayoutTests(FinanceBase):

    def _settleable(self):
        self._deliver()
        self._release()

    def test_payout_lifecycle(self):
        self._settleable()

        with self.assertRaises(ValidationError):
            create_payout(seller=self.seller)

        account = self._verified_account()
        payout = create_payout(seller=self.seller, created_by=self.staff)

        self.assertEqual(payout.amount, NET)
        self.assertEqual(payout.iban, account.iban)
        self.assertEqual(list(payout.seller_orders.all()), [self.seller_order])
        self.seller_order.refresh_from_db()
        self.assertEqual(self.seller_order.settlement_status, ST.SETTLED)

        balances = seller_balances(self.seller)
        self.assertEqual((balances['available'], balances['pending_payouts']), (0, NET))

        with self.assertRaises(ValidationError):
            create_payout(seller=self.seller)

        with self.assertRaises(ValidationError):
            mark_payout_paid(payout_id=payout.pk, by=self.staff, reference=' ')

        mark_payout_paid(payout_id=payout.pk, by=self.staff, reference='PAYA-123')
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.PAID)
        self.assertEqual(seller_balances(self.seller)['paid'], NET)
        self.assertTrue(Notification.objects.filter(user=self.seller.user, message__contains='PAYA-123').exists())

    def test_open_dispute_keeps_order_out_of_payout(self):
        self._ship()
        self._verified_account()
        dispute = open_dispute(
            user=self.buyer, seller_order_id=self.seller_order.pk,
            reason=Dispute.Reason.DAMAGED, description='کیف پاره رسیده است.',
        )

        balances = seller_balances(self.seller)
        self.assertEqual((balances['available'], balances['disputed']), (0, NET))
        with self.assertRaises(ValidationError):
            create_payout(seller=self.seller, minimum=0)

        self.client.force_login(self.seller.user)
        response = self.client.get(reverse('finance:seller_finance'))
        self.assertContains(response, 'اعتراض باز دارند')

        resolve_dispute(
            dispute_id=dispute.pk, staff=self.staff, outcome='seller',
            resolution='کیف سالم ارسال شده بود.',
        )

        balances = seller_balances(self.seller)
        self.assertEqual((balances['available'], balances['disputed']), (NET, 0))
        self.assertEqual(create_payout(seller=self.seller).amount, NET)

    def test_cancel_returns_money(self):
        self._settleable()
        self._verified_account()
        payout = create_payout(seller=self.seller)

        cancel_payout(payout_id=payout.pk, by=self.staff, note='شبا غیرفعال بود')

        self.seller_order.refresh_from_db()
        self.assertEqual(self.seller_order.settlement_status, ST.SETTLEABLE)
        self.assertEqual(seller_balances(self.seller)['available'], NET)
        self.assertEqual(LedgerEntry.objects.get(entry_type=T.PAYOUT_REVERSAL).credit, NET)

        # بعد از لغو می‌شود دوباره تسویه ساخت
        self.assertEqual(create_payout(seller=self.seller).amount, NET)

    def test_due_payouts_respect_minimum(self):
        self._settleable()
        self._verified_account()

        with override_settings(FINANCE_PAYOUT_MIN_AMOUNT=NET + 1):
            self.assertEqual(create_due_payouts(), [])

        out = StringIO()
        call_command('create_payouts', stdout=out)
        self.assertIn('1 تسویه ساخته شد', out.getvalue())

    def test_refund_after_settlement_becomes_debt(self):
        self._settleable()
        self._verified_account()
        payout = create_payout(seller=self.seller)
        mark_payout_paid(payout_id=payout.pk, by=self.staff, reference='PAYA-1')

        self._refund(self.seller_order, 30000)

        self.assertLess(seller_balances(self.seller)['available'], 0)
        with self.assertRaises(ValidationError):
            create_payout(seller=self.seller, minimum=0)

        # فروش بعدی بدهی را جبران می‌کند
        self._deliver(self._paid_order())
        release_holdings(now=timezone.now() + timedelta(days=8))
        # کمیسیون برگشتی: ۲۰٬۰۰۰ × ۳۰٬۰۰۰ ÷ ۲۳۰٬۰۰۰ ≈ ۲٬۶۰۹
        self.assertEqual(seller_balances(self.seller)['available'], NET - 30000 + 2609)


class SellerPageTests(FinanceBase):

    def test_page_and_account_forms(self):
        self._deliver()
        self.client.force_login(self.seller.user)

        response = self.client.get(reverse('finance:seller_finance'))
        self.assertContains(response, 'درآمد و تسویه')
        self.assertContains(response, f'{NET:,}')

        response = self.client.post(reverse('finance:bank_account_add'), {
            'iban': 'IR' + 'x' * 24, 'owner_name': 'مریم احمدی',
        })
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, 'باید IR و ۲۴ رقم باشد', status_code=400)

        iban = make_iban()
        response = self.client.post(reverse('finance:bank_account_add'), {
            'iban': ' '.join(iban[i:i + 4] for i in range(0, 26, 4)), 'owner_name': 'مریم احمدی',
        })
        self.assertRedirects(response, reverse('finance:seller_finance'))
        account = SellerBankAccount.objects.get()
        self.assertEqual(account.iban, iban)

        # حساب در انتظار تأیید را نمی‌شود پیش‌فرض کرد
        response = self.client.post(reverse('finance:bank_account_default', args=[account.pk]), follow=True)
        self.assertContains(response, 'فقط حساب تأییدشده')

        other = make_seller('09120000002')
        self.client.force_login(other.user)
        self.assertEqual(self.client.post(reverse('finance:bank_account_remove', args=[account.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('finance:seller_finance')).status_code, 200)

        self.client.force_login(self.seller.user)
        self.client.post(reverse('finance:bank_account_remove', args=[account.pk]))
        account.refresh_from_db()
        self.assertFalse(account.is_active)

    def test_admin_create_due_and_mark_paid(self):
        self._deliver()
        self._release()
        self._verified_account()
        self.client.force_login(self.staff)

        self.assertEqual(self.client.get(reverse('admin:finance_payout_changelist')).status_code, 200)
        self.client.post(reverse('admin:finance_payout_create_due'))
        payout = Payout.objects.get()

        url = reverse('admin:finance_payout_change', args=[payout.pk])
        self.assertEqual(self.client.get(url).status_code, 200)

        response = self.client.post(url, {'status': Payout.Status.PAID, 'reference': '', 'note': ''})
        self.assertEqual(response.status_code, 200)
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.PENDING)

        self.client.post(url, {'status': Payout.Status.PAID, 'reference': 'SATNA-9', 'note': ''})
        payout.refresh_from_db()
        self.assertEqual((payout.status, payout.reference), (Payout.Status.PAID, 'SATNA-9'))
