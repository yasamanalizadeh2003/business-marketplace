"""تست‌های مرحله ۱۱: صفحه‌ی «درباره ما» و «راهنمای سفارش اختصاصی»."""

import os
import re

from django.contrib.staticfiles import finders
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.testing import (
    make_address,
    make_platform_setting,
    make_product,
    make_seller,
    make_shipping_method,
    make_user,
)
from custom_orders.services import REJECTION_REASONS

NEGOTIABLE = {
    'accepts_preorders': True,
    'preorder_pricing_type': 'NEGOTIABLE',
    'preparation_days': 2,
    'daily_preorder_capacity': 3,
}

STATUS_LABELS = (
    'در انتظار پاسخ فروشنده',
    'پذیرفته‌شده؛ منتظر پرداخت',
    'تبدیل به سفارش',
    'ردشده',
    'لغوشده',
    'منقضی‌شده',
)


class AboutPageTests(TestCase):

    def test_about_page_is_public_and_linked_from_header_and_footer(self):
        about = reverse('about')

        page = self.client.get(about)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'چرا چارسو ساخته شد؟')
        self.assertContains(page, reverse('custom_orders:guide'))
        self.assertContains(page, reverse('disputes:new'))

        home = self.client.get(reverse('home'))
        self.assertNotContains(home, 'href="#about"')
        # منوی بالا، منوی موبایل و فوتر
        self.assertContains(home, f'href="{about}"', count=3)

    def test_header_marks_about_as_the_current_page(self):
        html = self.client.get(reverse('about')).content.decode()
        self.assertRegex(html, r'href="/about/"\s+class="[^"]*border-primary text-primary')

        home = self.client.get(reverse('home')).content.decode()
        self.assertNotRegex(home, r'href="/about/"\s+class="[^"]*border-primary text-primary')

    def test_support_window_comes_from_settings(self):
        with self.settings(DISPUTE_WINDOW_DAYS=21):
            page = self.client.get(reverse('about'))

        self.assertContains(page, 'تا ۲۱ روز بعد از ارسال')

    def test_sellers_get_their_panel_instead_of_signup(self):
        page = self.client.get(reverse('about'))
        self.assertContains(page, 'فروشنده شوید')

        seller = make_seller()
        self.client.force_login(seller.user)
        page = self.client.get(reverse('about'))
        self.assertContains(page, 'پنل فروشندگی')


class CustomOrderGuideTests(TestCase):

    def test_guide_is_public_and_uses_the_real_rules(self):
        with self.settings(
            CUSTOM_ORDER_SELLER_RESPONSE_HOURS=36,
            CUSTOM_ORDER_PAYMENT_HOURS=12,
            CUSTOM_ORDER_MAX_LEAD_DAYS=45,
            CUSTOM_ORDER_MAX_OPEN_PER_SELLER=2,
            DISPUTE_WINDOW_DAYS=10,
            FINANCE_HOLDING_DAYS=3,
        ):
            page = self.client.get(reverse('custom_orders:guide'))

        self.assertEqual(page.status_code, 200)

        for text in (
            'تا ۳۶ ساعت فرصت دارد',
            'تا ۱۲ ساعت فرصت دارید',
            'تا ۴۵ روز بعد',
            '۲ درخواست باز',
            'تا ۱۰ روز بعد از ارسال',
            'بین ۲۰ تا ۱۰۰۰ حرف',
            'تا ۳ عکس',
            'و گذشت ۳ روز',
        ):
            self.assertContains(page, text)

        for reason in REJECTION_REASONS:
            self.assertContains(page, reason)

        for label in STATUS_LABELS:
            self.assertContains(page, label)

        self.assertContains(page, 'id="buyers"')
        self.assertContains(page, 'id="sellers"')

    def test_no_holding_sentence_when_payout_is_immediate(self):
        with self.settings(FINANCE_HOLDING_DAYS=0):
            page = self.client.get(reverse('custom_orders:guide'))

        self.assertNotContains(page, 'و گذشت')

    def test_guest_sees_signup_and_seller_sees_panel_links(self):
        guide = reverse('custom_orders:guide')

        page = self.client.get(guide)
        self.assertContains(page, reverse('seller_signup'))
        self.assertNotContains(page, reverse('custom_orders:seller_list'))

        seller = make_seller()
        self.client.force_login(seller.user)
        page = self.client.get(guide)
        self.assertContains(page, reverse('custom_orders:seller_list'))
        self.assertContains(page, reverse('custom_orders:list'))


class GuideLinkTests(TestCase):

    def setUp(self):
        make_platform_setting()
        self.seller = make_seller()
        make_shipping_method(self.seller)
        self.product = make_product(self.seller, 'کیک تولد', variant=dict(NEGOTIABLE))
        self.guide = reverse('custom_orders:guide')

    def test_buyer_finds_the_guide_next_to_custom_orders(self):
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, 'سفارش اختصاصی چطور کار می‌کند؟')

        buyer = make_user('09125550001')
        make_address(buyer)
        self.client.force_login(buyer)

        form = self.client.get(reverse('custom_orders:create', args=[self.product.pk]))
        self.assertContains(form, 'راهنمای کامل سفارش اختصاصی')
        self.assertContains(form, f'href="{self.guide}" target="_blank"')

        requests = self.client.get(reverse('custom_orders:list'))
        self.assertContains(requests, f'href="{self.guide}"')

    def test_seller_finds_the_seller_part_of_the_guide(self):
        self.client.force_login(self.seller.user)

        requests = self.client.get(reverse('custom_orders:seller_list'))
        self.assertContains(requests, f'{self.guide}#sellers')

        wizard = self.client.get(reverse('seller_product_create'))
        self.assertContains(wizard, f'{self.guide}#sellers')

    def test_footer_links_to_the_guide_and_products(self):
        home = self.client.get(reverse('home')).content.decode()
        footer = home[home.index('<footer'):]

        self.assertIn(f'href="{self.guide}"', footer)
        self.assertIn(f'href="{reverse("about")}"', footer)
        self.assertIn(f'href="{reverse("home")}#products"', footer)
        self.assertIsNone(re.search(r'href="#"[^>]*>\s*(درباره چارسو|همه محصولات)', footer))


class PersianDigitsFilterTests(SimpleTestCase):

    def test_fa_filter_turns_digits_persian(self):
        output = Template('{{ n|fa }}|{{ empty|fa }}|{{ text|fa }}').render(
            Context({'n': 1405, 'empty': None, 'text': 'تا 24 ساعت'})
        )

        self.assertEqual(output, '۱۴۰۵||تا ۲۴ ساعت')


PLAIN_STATIC = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}


@override_settings(STORAGES=PLAIN_STATIC)
class AssetVersionTests(TestCase):
    """در حالت توسعه، آدرس CSS و JS چارسو نسخه دارد تا مرورگر فایل قدیمی را از کش نخواند."""

    def render(self):
        return Template("{% asset 'core/charsoo.css' %}").render(Context())

    def test_development_urls_carry_the_file_version(self):
        version = int(os.path.getmtime(finders.find('core/charsoo.css')))

        with self.settings(DEBUG=True):
            self.assertEqual(self.render(), f'/static/core/charsoo.css?v={version}')

    def test_production_urls_stay_plain(self):
        with self.settings(DEBUG=False):
            self.assertEqual(self.render(), '/static/core/charsoo.css')

    def test_pages_use_versioned_css_and_js_in_development(self):
        with self.settings(DEBUG=True):
            html = self.client.get(reverse('about')).content.decode()

        for name in ('charsoo.css', 'cart_drawer.js', 'notification_menu.js', 'ajax_form.js', 'image_picker.js'):
            self.assertRegex(html, rf'/static/core/{re.escape(name)}\?v=\d+"')
