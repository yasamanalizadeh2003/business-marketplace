import shutil
import tempfile
from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Notification
from core.notifications import notify
from core.testing import (
    default_variant,
    make_address,
    make_platform_setting,
    make_product,
    make_seller,
    make_shipping_method,
    make_user,
    pay_order,
    place_order,
)
from custom_orders.services import submit_request
from orders.models import SellerOrder
from orders.workflow import BUYER, SELLER, change_seller_order_status


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class BuyerPanelTests(TestCase):

    def setUp(self):
        self.private = tempfile.mkdtemp()
        self.override = override_settings(PRIVATE_MEDIA_ROOT=self.private)
        self.override.enable()

        make_platform_setting(10)
        self.seller = make_seller()
        self.product = make_product(self.seller, 'نان سنتی', stock_quantity=10)
        self.buyer = make_user('09127777777', first_name='سارا')
        make_address(self.buyer)
        self.client.force_login(self.buyer)

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.private, ignore_errors=True)

    def delivered_order(self):
        order = place_order(self.buyer, default_variant(self.product))
        pay_order(order)
        seller_order = order.seller_orders.get()

        for status in (SellerOrder.Status.ACCEPTED, SellerOrder.Status.SHIPPED):
            change_seller_order_status(seller_order_id=seller_order.pk, to_status=status, actor=self.seller.user, role=SELLER)

        change_seller_order_status(
            seller_order_id=seller_order.pk, to_status=SellerOrder.Status.COMPLETED, actor=self.buyer, role=BUYER,
        )
        return seller_order

    def test_buyer_pages_open_inside_the_panel(self):
        seller_order = self.delivered_order()
        pages = [
            reverse('users:dashboard'),
            reverse('users:account'),
            reverse('users:address_list'),
            reverse('users:address_create'),
            reverse('orders:order_list'),
            reverse('orders:order_detail', args=[seller_order.order_id]),
            reverse('custom_orders:list'),
            reverse('disputes:list'),
            reverse('reviews:my_reviews'),
            reverse('reviews:review_order', args=[seller_order.pk]),
            reverse('notifications:list') + '?audience=BUYER',
        ]

        for url in pages:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, 'users/panel_base.html')

        everything = self.client.get(reverse('notifications:list'))
        self.assertTemplateNotUsed(everything, 'users/panel_base.html')

    def test_dashboard_summarises_open_work(self):
        unpaid = place_order(self.buyer, default_variant(self.product))
        seller_order = self.delivered_order()

        page = self.client.get(reverse('users:dashboard'))

        self.assertEqual(page.context['stats']['payable'], 1)
        self.assertEqual(page.context['stats']['reviews_due'], 1)
        self.assertContains(page, f'سفارش #{unpaid.pk}')
        self.assertContains(page, reverse('orders:payment_start', args=[unpaid.pk]))
        self.assertContains(page, reverse('reviews:review_order', args=[seller_order.pk]))

    def test_my_reviews_lists_due_and_written_reviews(self):
        seller_order = self.delivered_order()

        page = self.client.get(reverse('reviews:my_reviews'))
        self.assertContains(page, 'منتظر نظر شما')

        item = seller_order.items.get()
        self.client.post(reverse('reviews:review_order', args=[seller_order.pk]), {
            'seller_rating': '5',
            'seller_comment': 'خیلی خوب بود',
            f'rating_{item.pk}': '4',
            f'comment_{item.pk}': 'تازه و گرم',
        })

        page = self.client.get(reverse('reviews:my_reviews'))
        self.assertNotContains(page, reverse('reviews:review_order', args=[seller_order.pk]))
        self.assertContains(page, 'خیلی خوب بود')
        self.assertContains(page, 'تازه و گرم')

    def test_buyer_notifications_open_in_panel(self):
        notify(self.buyer, 'سفارش شما ارسال شد', audience=Notification.Audience.BUYER)

        page = self.client.get(reverse('notifications:list'), {'audience': 'BUYER'})

        self.assertTemplateUsed(page, 'users/notifications.html')
        self.assertContains(page, 'سفارش شما ارسال شد')

    def test_navbar_links_to_the_panel(self):
        self.assertContains(self.client.get(reverse('home')), reverse('users:dashboard'))

    def test_panel_needs_login(self):
        self.client.logout()
        response = self.client.get(reverse('users:dashboard'))
        self.assertEqual(response.status_code, 302)


class CustomRequestInfoTests(TestCase):

    NEGOTIABLE = {
        'accepts_preorders': True,
        'preorder_pricing_type': 'NEGOTIABLE',
        'preparation_days': 2,
        'daily_preorder_capacity': 3,
    }

    def setUp(self):
        make_platform_setting(10)
        self.seller = make_seller()
        make_shipping_method(self.seller)
        self.product = make_product(self.seller, 'کیک تولد', variant=self.NEGOTIABLE)
        self.buyer = make_user('09127777777')
        self.address = make_address(self.buyer)
        self.client.force_login(self.buyer)

    def open_request(self, days=5):
        return submit_request(
            buyer=self.buyer,
            product_id=self.product.pk,
            quantity=1,
            requested_delivery_date=timezone.localdate() + timedelta(days=days),
            description='کیک دو طبقه با تم گل‌های بهاری و نوشته تولدت مبارک',
            address_id=self.address.pk,
            shipping_method_id=self.seller.shipping_methods.first().pk,
        )

    def test_form_tells_how_many_requests_and_items(self):
        page = self.client.get(reverse('custom_orders:create', args=[self.product.pk]))

        self.assertEqual(page.context['allowance'], {'limit': 3, 'used': 0, 'remaining': 3})
        self.assertContains(page, 'چند درخواست می‌توانید ثبت کنید؟')
        self.assertContains(page, '3 عدد ظرفیت آزاد')
        self.assertContains(page, 'ظرفیت ساخت روزانه')

        product_page = self.client.get(self.product.get_absolute_url())
        self.assertContains(product_page, '3 درخواست دیگر از این فروشگاه می‌توانید ثبت کنید')

    def test_form_is_locked_when_the_limit_is_reached(self):
        for _ in range(3):
            self.open_request()

        page = self.client.get(reverse('custom_orders:create', args=[self.product.pk]))

        self.assertEqual(page.context['allowance']['remaining'], 0)
        self.assertContains(page, 'سقف درخواست‌های باز شما از این فروشگاه (3 درخواست) پر است')
        self.assertContains(page, '<fieldset class="space-y-5" disabled>')
