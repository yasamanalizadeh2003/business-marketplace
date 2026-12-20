import shutil
import tempfile
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Notification, PlatformSetting
from core.testing import (
    default_variant,
    make_platform_setting,
    make_product,
    make_seller,
    make_user,
    pay_order,
    place_order,
)
from disputes.models import Dispute, Refund
from disputes.services import open_dispute
from finance.models import Payout, SellerBankAccount
from finance.services import add_bank_account, release_holdings
from orders.models import SellerOrder
from orders.workflow import BUYER, SELLER, change_seller_order_status
from products.models import Product
from products.services import set_product_active
from reviews.models import ProductReview
from sellers.models import SellerProfile


def make_iban(account='123456789012'):
    bban = f'0017000000{account}'[-22:]
    check = 98 - int(bban + '182700') % 97
    return f'IR{check:02d}{bban}'


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class StaffPanelBase(TestCase):

    def setUp(self):
        self.private = tempfile.mkdtemp()
        self.override = override_settings(PRIVATE_MEDIA_ROOT=self.private)
        self.override.enable()

        self.staff = make_user('09129990001', is_staff=True, first_name='مدیر')
        self.client.force_login(self.staff)

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.private, ignore_errors=True)

    def post(self, name, *args, **data):
        return self.client.post(reverse(name, args=args), data)

    def paid_seller_order(self, seller, buyer, quantity=1):
        product = make_product(seller, f'کالای {seller.pk}-{quantity}', stock_quantity=10)
        order = place_order(buyer, default_variant(product), quantity=quantity)
        pay_order(order)
        return order.seller_orders.get()

    def step(self, seller_order, status, actor, role=SELLER):
        change_seller_order_status(seller_order_id=seller_order.pk, to_status=status, actor=actor, role=role)
        seller_order.refresh_from_db()


class AccessTests(StaffPanelBase):

    PAGES = [
        'staff:dashboard', 'staff:sellers', 'staff:products', 'staff:orders', 'staff:disputes',
        'staff:refunds', 'staff:bank_accounts', 'staff:payouts', 'staff:reviews', 'staff:users',
        'staff:settings',
    ]

    def test_only_staff_can_open_the_panel(self):
        for name in self.PAGES:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

        buyer = make_user('09120000002')
        self.client.force_login(buyer)
        self.assertEqual(self.client.get(reverse('staff:dashboard')).status_code, 403)
        self.assertEqual(self.client.post(reverse('staff:payouts_create')).status_code, 403)

        self.client.logout()
        response = self.client.get(reverse('staff:sellers'))
        self.assertRedirects(
            response, f"{reverse('users:login')}?next={reverse('staff:sellers')}", fetch_redirect_response=False,
        )

    def test_navbar_and_django_admin_link_to_panel(self):
        home = self.client.get(reverse('home'))
        self.assertContains(home, reverse('staff:dashboard'))

        self.staff.is_superuser = True
        self.staff.save()
        admin_index = self.client.get(reverse('admin:index'))
        self.assertContains(admin_index, reverse('staff:dashboard'))
        self.assertContains(admin_index, 'پنل مدیریت چارسو')

        buyer = make_user('09120000003')
        self.client.force_login(buyer)
        self.assertNotContains(self.client.get(reverse('home')), reverse('staff:dashboard'))

    def test_dashboard_counts_pending_work(self):
        make_seller(status=SellerProfile.Status.PENDING)
        approved = make_seller('09120000010')
        make_product(approved, 'محصول تازه', status=Product.Status.PENDING)

        response = self.client.get(reverse('staff:dashboard'))
        counts = {task['label']: task['count'] for task in response.context['tasks']}

        self.assertEqual(counts['فروشندگان در انتظار تأیید'], 1)
        self.assertEqual(counts['محصولات در انتظار بررسی'], 1)
        self.assertContains(response, 'محصول تازه')


class SellerReviewTests(StaffPanelBase):

    def setUp(self):
        super().setUp()
        self.seller = make_seller(status=SellerProfile.Status.PENDING)

    def test_list_search_and_detail(self):
        response = self.client.get(reverse('staff:sellers'), {'q': self.seller.shop_name})
        self.assertContains(response, self.seller.shop_name)

        response = self.client.get(reverse('staff:sellers'), {'status': 'APPROVED'})
        self.assertNotContains(response, self.seller.shop_name)

        detail = self.client.get(reverse('staff:seller_detail', args=[self.seller.pk]))
        self.assertContains(detail, 'تأیید و فعال کردن فروشگاه')
        self.assertContains(detail, self.seller.national_code)

    def test_reject_needs_reason_then_approve(self):
        self.post('staff:seller_action', self.seller.pk, 'reject', reason='  ')
        self.seller.refresh_from_db()
        self.assertEqual(self.seller.status, SellerProfile.Status.PENDING)

        self.post('staff:seller_action', self.seller.pk, 'reject', reason='عکس نمونه کار واضح نیست')
        self.seller.refresh_from_db()
        self.assertEqual(self.seller.status, SellerProfile.Status.REJECTED)
        self.assertEqual(self.seller.rejection_reason, 'عکس نمونه کار واضح نیست')

        self.post('staff:seller_action', self.seller.pk, 'approve')
        self.seller.refresh_from_db()
        self.assertEqual(self.seller.status, SellerProfile.Status.APPROVED)
        self.assertEqual(self.seller.status_history.latest('id').changed_by, self.staff)
        self.assertTrue(Notification.objects.filter(user=self.seller.user, title__contains='تأیید شد').exists())

    def test_deactivate_with_reason_and_reactivate(self):
        self.post('staff:seller_action', self.seller.pk, 'approve')

        self.post('staff:seller_action', self.seller.pk, 'deactivate', reason='')
        self.seller.refresh_from_db()
        self.assertEqual(self.seller.status, SellerProfile.Status.APPROVED)

        self.post('staff:seller_action', self.seller.pk, 'deactivate', reason='فروش کالای غیرخانگی')
        self.seller.refresh_from_db()
        self.assertEqual(self.seller.status, SellerProfile.Status.DEACTIVATED)
        self.assertEqual(self.seller.status_history.latest('id').reason, 'فروش کالای غیرخانگی')
        notice = Notification.objects.filter(user=self.seller.user, title__contains='غیرفعال').get()
        self.assertIn('فروش کالای غیرخانگی', notice.message)

        response = self.client.post(reverse('staff:seller_action', args=[self.seller.pk, 'approve']), follow=True)
        self.assertContains(response, 'ممکن نیست')

        self.post('staff:seller_action', self.seller.pk, 'reactivate')
        self.seller.refresh_from_db()
        self.assertEqual(self.seller.status, SellerProfile.Status.APPROVED)


class ProductReviewTests(StaffPanelBase):

    def setUp(self):
        super().setUp()
        self.seller = make_seller()
        self.product = make_product(self.seller, 'مربای انجیر', status=Product.Status.PENDING, stock_quantity=4)

    def test_approve_reject_and_detail(self):
        detail = self.client.get(reverse('staff:product_detail', args=[self.product.pk]))
        self.assertContains(detail, 'مربای انجیر')
        self.assertContains(detail, 'تأیید و نمایش به خریداران')

        self.post('staff:product_action', self.product.pk, 'reject', reason='')
        self.product.refresh_from_db()
        self.assertEqual(self.product.status, Product.Status.PENDING)

        self.post('staff:product_action', self.product.pk, 'reject', reason='عکس محصول تار است')
        self.product.refresh_from_db()
        self.assertEqual((self.product.status, self.product.rejection_reason), (Product.Status.REJECTED, 'عکس محصول تار است'))

        self.post('staff:product_action', self.product.pk, 'approve')
        self.product.refresh_from_db()
        self.assertEqual(self.product.status, Product.Status.APPROVED)

    def test_admin_deactivation_blocks_seller_and_can_be_undone(self):
        self.post('staff:product_action', self.product.pk, 'approve')
        self.post('staff:product_action', self.product.pk, 'deactivate', reason='ادعای درمانی در توضیحات')
        self.product.refresh_from_db()
        self.assertEqual(self.product.status, Product.Status.INACTIVE)

        with self.assertRaises(ValidationError):
            set_product_active(product_id=self.product.pk, seller=self.seller, active=True, actor=self.seller.user)

        self.post('staff:product_action', self.product.pk, 'reactivate')
        self.product.refresh_from_db()
        self.assertEqual(self.product.status, Product.Status.APPROVED)

    def test_owner_deactivation_cannot_be_reversed_by_staff(self):
        self.post('staff:product_action', self.product.pk, 'approve')
        set_product_active(product_id=self.product.pk, seller=self.seller, active=False, actor=self.seller.user)

        detail = self.client.get(reverse('staff:product_detail', args=[self.product.pk]))
        self.assertContains(detail, 'خود فروشنده غیرفعال کرده')
        self.assertNotContains(detail, 'فعال کردن دوباره')

        self.post('staff:product_action', self.product.pk, 'reactivate')
        self.product.refresh_from_db()
        self.assertEqual(self.product.status, Product.Status.INACTIVE)


class OrdersAndDisputesTests(StaffPanelBase):

    def setUp(self):
        super().setUp()
        self.seller = make_seller()
        self.buyer = make_user('09127777777', first_name='سارا')
        self.seller_order = self.paid_seller_order(self.seller, self.buyer)

    def test_orders_list_search_and_detail(self):
        order_id = self.seller_order.order_id

        self.assertContains(self.client.get(reverse('staff:orders')), f'#{order_id}')
        self.assertContains(self.client.get(reverse('staff:orders'), {'q': '09127777777'}), f'#{order_id}')
        self.assertContains(self.client.get(reverse('staff:orders'), {'q': f'#{order_id}'}), f'#{order_id}')
        self.assertNotContains(self.client.get(reverse('staff:orders'), {'q': '09000000000'}), f'#{order_id}')

        detail = self.client.get(reverse('staff:order_detail', args=[order_id]))
        self.assertContains(detail, self.seller.shop_name)
        self.assertContains(detail, 'سارا')

    def test_dispute_opens_inside_panel_for_staff_only(self):
        self.step(self.seller_order, SellerOrder.Status.ACCEPTED, self.seller.user)
        self.step(self.seller_order, SellerOrder.Status.SHIPPED, self.seller.user)
        dispute = open_dispute(
            user=self.buyer, seller_order_id=self.seller_order.pk,
            reason=Dispute.Reason.NOT_DELIVERED, description='هنوز نرسیده است.',
        )

        self.assertContains(self.client.get(reverse('staff:disputes')), f'#{dispute.pk}')

        page = self.client.get(reverse('disputes:detail', args=[dispute.pk]))
        self.assertTemplateUsed(page, 'staff_panel/dispute_detail.html')
        self.assertContains(page, reverse('staff:order_detail', args=[self.seller_order.order_id]))

        self.assertRedirects(self.client.get(reverse('disputes:manage')), reverse('staff:disputes'))

        self.client.force_login(self.buyer)
        page = self.client.get(reverse('disputes:detail', args=[dispute.pk]))
        self.assertTemplateUsed(page, 'disputes/buyer_detail.html')
        self.assertTemplateNotUsed(page, 'staff_panel/base.html')


class FinanceTests(StaffPanelBase):

    def setUp(self):
        super().setUp()
        self.seller = make_seller()
        self.buyer = make_user('09127777777')

    def test_refund_completion_requires_reference(self):
        seller_order = self.paid_seller_order(self.seller, self.buyer)
        change_seller_order_status(
            seller_order_id=seller_order.pk, to_status=SellerOrder.Status.REJECTED,
            actor=self.seller.user, role=SELLER, note='تمام شد',
        )
        refund = Refund.objects.get()

        self.assertContains(self.client.get(reverse('staff:refunds')), 'بازپرداخت انجام شد')

        self.post('staff:refund_action', refund.pk, 'complete', reference='')
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.Status.PENDING)

        self.post('staff:refund_action', refund.pk, 'complete', reference='RF-55')
        refund.refresh_from_db()
        self.assertEqual((refund.status, refund.reference), (Refund.Status.DONE, 'RF-55'))

    def test_bank_account_and_payout_flow(self):
        seller_order = self.paid_seller_order(self.seller, self.buyer, quantity=2)
        self.step(seller_order, SellerOrder.Status.ACCEPTED, self.seller.user)
        self.step(seller_order, SellerOrder.Status.SHIPPED, self.seller.user)
        self.step(seller_order, SellerOrder.Status.COMPLETED, self.buyer, role=BUYER)
        release_holdings(now=timezone.now() + timedelta(days=8))

        account = add_bank_account(seller=self.seller, iban=make_iban(), owner_name='آوا رضایی')
        page = self.client.get(reverse('staff:payouts'))
        self.assertContains(page, 'بدون حساب تأییدشده')

        self.post('staff:bank_account_action', account.pk, 'verify')
        account.refresh_from_db()
        self.assertEqual(account.status, SellerBankAccount.Status.VERIFIED)

        self.assertContains(self.client.get(reverse('staff:payouts')), 'ساخت تسویه برای 1 فروشنده')
        self.client.post(reverse('staff:payouts_create'))
        payout = Payout.objects.get()

        self.post('staff:payout_action', payout.pk, 'paid', reference='PAYA-9')
        payout.refresh_from_db()
        self.assertEqual((payout.status, payout.reference), (Payout.Status.PAID, 'PAYA-9'))

    def test_reject_bank_account_needs_reason(self):
        account = add_bank_account(seller=self.seller, iban=make_iban('999999999999'), owner_name='کسی دیگر')

        self.post('staff:bank_account_action', account.pk, 'reject', reason='')
        account.refresh_from_db()
        self.assertEqual(account.status, SellerBankAccount.Status.PENDING)

        self.post('staff:bank_account_action', account.pk, 'reject', reason='نام صاحب حساب با فروشنده یکی نیست')
        account.refresh_from_db()
        self.assertEqual(account.status, SellerBankAccount.Status.REJECTED)

    def test_external_next_is_ignored(self):
        account = add_bank_account(seller=self.seller, iban=make_iban(), owner_name='آوا رضایی')
        response = self.post('staff:bank_account_action', account.pk, 'verify', next='https://evil.example/')
        self.assertRedirects(response, reverse('staff:bank_accounts'), fetch_redirect_response=False)


class ReviewsUsersSettingsTests(StaffPanelBase):

    def test_hide_and_show_review_updates_rating(self):
        seller = make_seller()
        buyer = make_user('09127777777')
        seller_order = self.paid_seller_order(seller, buyer)
        self.step(seller_order, SellerOrder.Status.ACCEPTED, seller.user)
        self.step(seller_order, SellerOrder.Status.SHIPPED, seller.user)
        self.step(seller_order, SellerOrder.Status.COMPLETED, buyer, role=BUYER)

        item = seller_order.items.get()
        review = ProductReview.objects.create(
            order_item=item, user=buyer, product=item.variant.product, rating=1, comment='بد بود',
        )

        self.assertContains(self.client.get(reverse('staff:reviews')), 'بد بود')

        self.post('staff:review_toggle', 'product', review.pk)
        review.refresh_from_db()
        self.assertFalse(review.is_visible)

        self.post('staff:review_toggle', 'product', review.pk)
        review.refresh_from_db()
        self.assertTrue(review.is_visible)
        self.assertEqual(Product.objects.get(pk=item.variant.product_id).rating_count, 1)

    def test_user_activation_rules(self):
        buyer = make_user('09127777777')
        boss = make_user('09120000009', is_staff=True, is_superuser=True)

        self.assertContains(self.client.get(reverse('staff:users'), {'status': 'buyers'}), '09127777777')

        self.post('staff:user_toggle', buyer.pk, active='0')
        buyer.refresh_from_db()
        self.assertFalse(buyer.is_active)

        self.post('staff:user_toggle', self.staff.pk, active='0')
        self.post('staff:user_toggle', boss.pk, active='0')
        self.staff.refresh_from_db()
        boss.refresh_from_db()
        self.assertTrue(self.staff.is_active)
        self.assertTrue(boss.is_active)

        self.post('staff:user_toggle', buyer.pk, active='1')
        buyer.refresh_from_db()
        self.assertTrue(buyer.is_active)

    def test_commission_setting(self):
        make_platform_setting(10)

        response = self.client.post(reverse('staff:settings'), {'commission_rate': '۱۲٫۵'})
        self.assertRedirects(response, reverse('staff:settings'), fetch_redirect_response=False)
        self.assertEqual(str(PlatformSetting.objects.get().commission_rate), '12.50')

        for bad in ('abc', '150', '7.555'):
            with self.subTest(value=bad):
                response = self.client.post(reverse('staff:settings'), {'commission_rate': bad})
                self.assertEqual(response.status_code, 400)

        self.assertEqual(str(PlatformSetting.objects.get().commission_rate), '12.50')


class DjangoAdminPolishTests(TestCase):

    def test_admin_dates_are_jalali(self):
        import datetime

        from django.contrib.admin import utils
        from django.contrib.admin.templatetags import admin_list
        from django.db import models

        from core import admin_jalali

        self.assertIs(admin_list.display_for_field, admin_jalali.display_for_field)
        self.assertEqual(utils.display_for_field(datetime.date(2026, 12, 20), models.DateField(), '-'), '۱۴۰۵/۰۹/۲۹')
        self.assertEqual(utils.display_for_value(None, '-'), '-')

    def test_admin_index_is_branded_and_ordered(self):
        boss = make_user('09129990002', is_staff=True, is_superuser=True)
        self.client.force_login(boss)

        page = self.client.get(reverse('admin:index')).content.decode()

        self.assertIn('پنل مدیریت چارسو', page)
        self.assertLess(page.index('فروشندگان'), page.index('محصولات و دسته‌بندی‌ها'))
        self.assertLess(page.index('محصولات و دسته‌بندی‌ها'), page.index('سفارش‌ها و پرداخت‌ها'))
