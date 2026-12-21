"""تست‌های مرحله ۹: سبد کشویی، صفحه‌ی محصول، ثبت‌نام، آدرس، سفارش اختصاصی و پنل فروشنده."""

import shutil
import tempfile
from datetime import timedelta
from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from PIL import Image

from cart.models import CartItem
from core.testing import (
    add_cart_item,
    default_variant,
    make_address,
    make_city,
    make_platform_setting,
    make_product,
    make_seller,
    make_shipping_method,
    make_user,
    pay_order,
    place_order,
)
from custom_orders.models import CustomOrderImage
from custom_orders.services import accept_request, submit_request
from orders.models import SellerOrder
from orders.workflow import SELLER, allowed_transitions, change_seller_order_status
from users.models import CustomerAddress

NEGOTIABLE = {
    'accepts_preorders': True,
    'preorder_pricing_type': 'NEGOTIABLE',
    'preparation_days': 2,
    'daily_preorder_capacity': 5,
}
DESCRIPTION = 'کیک دو طبقه با تم گل‌های بهاری و نوشته‌ی تولدت مبارک'


def png(name='sample.png'):
    buffer = BytesIO()
    Image.new('RGB', (4, 4), (120, 20, 40)).save(buffer, format='PNG')
    return SimpleUploadedFile(name, buffer.getvalue(), content_type='image/png')


AJAX = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}


class BlankChoiceAndHeaderTests(TestCase):

    def test_blank_option_is_persian(self):
        from users.forms import CustomerAddressForm

        self.assertIn('یک گزینه را انتخاب کنید', str(CustomerAddressForm()['city']))

    def test_header_has_account_link_cart_badge_and_drawer(self):
        seller = make_seller()
        make_shipping_method(seller)
        product = make_product(seller, 'مربا', stock_quantity=5)
        buyer = make_user('09127777777')
        add_cart_item(buyer, default_variant(product), quantity=3)
        self.client.force_login(buyer)

        home = self.client.get(reverse('home')).content.decode()
        header = home[: home.index('<main')]

        self.assertIn('حساب کاربری', header)
        self.assertIn(reverse('users:dashboard'), header)
        self.assertNotIn(reverse('orders:order_list'), header)
        self.assertIn('data-cart-count class="cs-cart-badge" >3<', header.replace('\n', ''))
        self.assertIn('id="cart-drawer"', home)

        drawer = self.client.get(reverse('cart:drawer'))
        self.assertContains(drawer, 'data-cart-total-items="3"')
        self.assertContains(drawer, 'مربا')
        self.assertContains(drawer, reverse('orders:checkout'))
        self.assertContains(drawer, reverse('cart:update', args=[default_variant(product).pk, 'STOCK']))

    def test_guest_drawer_is_empty_and_badge_hidden(self):
        home = self.client.get(reverse('home')).content.decode()
        self.assertIn('data-cart-count class="cs-cart-badge" hidden', home)
        self.assertContains(self.client.get(reverse('cart:drawer')), 'سبد خرید شما خالی است')


class ProductPageCartTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        make_shipping_method(self.seller)
        self.product = make_product(self.seller, 'کلوچه', stock_quantity=4)
        self.variant = default_variant(self.product)

    def test_add_button_turns_into_stepper(self):
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, 'data-cart-control')
        self.assertContains(page, 'افزودن به سبد خرید')
        self.assertContains(page, 'cs-pdp')

        buyer = make_user('09127777777')
        add_cart_item(buyer, self.variant, quantity=2)
        self.client.force_login(buyer)

        page = self.client.get(self.product.get_absolute_url())
        self.assertEqual(page.context['variant'].cart_quantity, 2)
        self.assertContains(page, '<span data-quantity>2</span>')

    def test_preorder_uses_the_same_control(self):
        product = make_product(self.seller, 'شیرینی سفارشی', variant={
            'accepts_preorders': True, 'preorder_pricing_type': 'FIXED', 'preorder_price': 90000,
            'preparation_days': 1, 'daily_preorder_capacity': 6, 'preorder_min_qty': 2,
        })
        page = self.client.get(product.get_absolute_url())

        self.assertContains(page, 'data-supply-type="PREORDER"')
        self.assertContains(page, 'data-min-quantity="2"')


class SignUpFlowTests(TestCase):

    def test_register_continues_to_seller_signup(self):
        signup = reverse('seller_signup')
        page = self.client.get(reverse('users:register'), {'next': signup})
        self.assertContains(page, f'name="next" value="{signup}"')
        self.assertContains(page, 'مستقیم به فرم فروشندگی می‌روید')

        response = self.client.post(reverse('users:register'), {
            'phone_number': '09121231234',
            'first_name': 'مریم',
            'last_name': 'احمدی',
            'password1': 'Charsoo-Pass-2026',
            'password2': 'Charsoo-Pass-2026',
            'next': signup,
        })
        self.assertRedirects(response, signup, fetch_redirect_response=False)

    def test_foreign_next_is_ignored_and_errors_listed_on_top(self):
        response = self.client.post(reverse('users:register'), {
            'phone_number': '123',
            'password1': 'a',
            'password2': 'b',
            'next': 'https://evil.example/',
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['next'], '')
        self.assertContains(response, 'لطفاً این موارد را درست کنید')

    def test_become_seller_link_goes_to_register_for_guests(self):
        home = self.client.get(reverse('home'))
        self.assertContains(home, f"{reverse('users:register')}?next={reverse('seller_signup')}")

    def test_seller_signup_returns_json_errors_and_keeps_photo_help(self):
        user = make_user('09125555555')
        self.client.force_login(user)

        page = self.client.get(reverse('seller_signup'))
        self.assertContains(page, 'در سایت نمایش داده نمی‌شود')
        self.assertContains(page, 'data-ajax-form')

        response = self.client.post(reverse('seller_signup'), {'shop_name': ''}, **AJAX)
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn('shop_name', data['errors'])
        self.assertIn('accept_agreement', data['errors'])

        response = self.client.post(reverse('seller_signup'), {
            'shop_name': 'دوخت مریم',
            'national_code': '0499370899',
            'description': 'لباس دست‌دوز',
            'city': make_city().pk,
            'address': 'تهران',
            'accept_agreement': 'on',
            'sample_photo': png(),
        }, **AJAX)
        self.assertEqual(response.json(), {'ok': True, 'redirect': reverse('seller_status')})


class AddressTitleTests(TestCase):

    def test_address_needs_no_title(self):
        user = make_user('09127777777')
        self.client.force_login(user)
        page = self.client.get(reverse('users:address_create'))
        self.assertNotContains(page, 'name="title"')

        self.client.post(reverse('users:address_create'), {
            'city': make_city().pk,
            'address': 'خیابان آزادی، کوچه‌ی گلستان، پلاک ۱۲',
            'postal_code': '1234567890',
            'plaque': '12',
            'unit': '',
            'is_default': 'on',
        })

        address = CustomerAddress.objects.get(profile__user=user)
        self.assertEqual(address.title, 'خیابان آزادی، کوچه‌ی گلستان، پلاک ۱۲')
        self.assertEqual(CustomerAddress.make_title('الف ' * 40).endswith('…'), True)


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class CustomOrderFormTests(TestCase):

    def setUp(self):
        self.private = tempfile.mkdtemp()
        self.override = override_settings(PRIVATE_MEDIA_ROOT=self.private)
        self.override.enable()

        make_platform_setting(10)
        self.seller = make_seller()
        self.shipping = make_shipping_method(self.seller)
        self.product = make_product(self.seller, 'کیک تولد', variant=NEGOTIABLE)
        self.buyer = make_user('09127777777')
        self.address = make_address(self.buyer)
        self.client.force_login(self.buyer)
        self.url = reverse('custom_orders:create', args=[self.product.pk])

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.private, ignore_errors=True)

    def data(self, **changes):
        data = {
            'quantity': '1',
            'requested_delivery_date': (timezone.localdate() + timedelta(days=4)).isoformat(),
            'description': DESCRIPTION,
            'address': self.address.pk,
            'shipping_method': self.shipping.pk,
        }
        data.update(changes)
        return data

    def test_errors_come_back_as_json_so_images_stay(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'data-ajax-form')
        self.assertContains(page, 'data-image-picker data-max="3"')

        response = self.client.post(self.url, {**self.data(description=''), 'images': [png('a.png')]}, **AJAX)

        self.assertEqual(response.status_code, 400)
        self.assertIn('description', response.json()['errors'])

    def test_three_images_are_saved(self):
        response = self.client.post(
            self.url,
            {**self.data(), 'images': [png('a.png'), png('b.png'), png('c.png')]},
            **AJAX,
        )

        self.assertTrue(response.json()['ok'])
        self.assertEqual(CustomOrderImage.objects.count(), 3)


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class SellerPanelFlowTests(TestCase):

    def setUp(self):
        self.private = tempfile.mkdtemp()
        self.override = override_settings(PRIVATE_MEDIA_ROOT=self.private)
        self.override.enable()

        make_platform_setting(10)
        self.seller = make_seller()
        self.shipping = make_shipping_method(self.seller)
        self.buyer = make_user('09127777777')
        self.address = make_address(self.buyer)

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.private, ignore_errors=True)

    def test_sidebar_shows_new_orders(self):
        product = make_product(self.seller, 'مربا', stock_quantity=5)
        pay_order(place_order(self.buyer, default_variant(product)))
        self.client.force_login(self.seller.user)

        self.assertContains(self.client.get(reverse('seller_dashboard')), '1 جدید')

    def test_custom_order_must_be_prepared_before_ready(self):
        product = make_product(self.seller, 'کیک', variant=NEGOTIABLE)
        request_obj = submit_request(
            buyer=self.buyer, product_id=product.pk, quantity=1,
            requested_delivery_date=timezone.localdate() + timedelta(days=3),
            description=DESCRIPTION, address_id=self.address.pk, shipping_method_id=self.shipping.pk,
        )
        request_obj = accept_request(
            request_id=request_obj.pk, seller=self.seller, actor=self.seller.user,
            confirmed_delivery_date=timezone.localdate() + timedelta(days=3), unit_price=300000,
        )
        pay_order(request_obj.order)
        seller_order = SellerOrder.objects.select_related('order').get(order_id=request_obj.order_id)

        self.assertEqual(seller_order.status, SellerOrder.Status.ACCEPTED)
        self.assertEqual(tuple(allowed_transitions(seller_order, SELLER)), (SellerOrder.Status.PROCESSING,))

        with self.assertRaises(ValidationError):
            change_seller_order_status(
                seller_order_id=seller_order.pk, to_status=SellerOrder.Status.READY,
                actor=self.seller.user, role=SELLER,
            )

        change_seller_order_status(
            seller_order_id=seller_order.pk, to_status=SellerOrder.Status.PROCESSING,
            actor=self.seller.user, role=SELLER,
        )
        seller_order = SellerOrder.objects.select_related('order').get(pk=seller_order.pk)
        self.assertEqual(tuple(allowed_transitions(seller_order, SELLER)), (SellerOrder.Status.READY,))

    def test_stock_orders_can_still_skip_steps(self):
        product = make_product(self.seller, 'مربا', stock_quantity=5)
        order = place_order(self.buyer, default_variant(product))
        pay_order(order)
        seller_order = order.seller_orders.get()
        change_seller_order_status(
            seller_order_id=seller_order.pk, to_status=SellerOrder.Status.ACCEPTED,
            actor=self.seller.user, role=SELLER,
        )
        seller_order.refresh_from_db()

        self.assertIn(SellerOrder.Status.SHIPPED, allowed_transitions(seller_order, SELLER))

    def test_buyer_can_review_once_shipped_and_no_delivery_button(self):
        product = make_product(self.seller, 'مربا', stock_quantity=5)
        order = place_order(self.buyer, default_variant(product))
        pay_order(order)
        seller_order = order.seller_orders.get()
        for status in (SellerOrder.Status.ACCEPTED, SellerOrder.Status.SHIPPED):
            change_seller_order_status(
                seller_order_id=seller_order.pk, to_status=status, actor=self.seller.user, role=SELLER,
            )

        with self.assertRaises(NoReverseMatch):
            reverse('orders:confirm_delivery', args=[seller_order.pk])

        self.client.force_login(self.buyer)
        page = self.client.get(reverse('orders:order_detail', args=[order.pk]))
        self.assertContains(page, reverse('reviews:review_order', args=[seller_order.pk]))
        self.assertEqual(self.client.get(reverse('reviews:review_order', args=[seller_order.pk])).status_code, 200)

    def test_add_product_page_has_guide_and_folded_limits(self):
        self.client.force_login(self.seller.user)
        page = self.client.get(reverse('seller_product_create'))

        self.assertContains(page, 'id="wizard-anchor"')
        self.assertContains(page, 'محدودیت تعداد هر سفارش (اختیاری)')
        self.assertContains(page, 'روزی حداکثر چند عدد می‌توانید بسازید؟')
