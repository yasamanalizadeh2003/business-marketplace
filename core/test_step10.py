"""تست‌های مرحله ۱۰: ثبت‌نام، فهرست‌های کشویی، پیش‌سفارش، کد پستی، نام فروشگاه، اعلان‌ها و پنل مدیریت."""

import shutil
import tempfile
from datetime import timedelta

from django.contrib.staticfiles import finders
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from cart.models import CartItem
from core.models import Notification
from core.shop_names import shop_label
from core.testing import (
    add_cart_item,
    default_variant,
    make_address,
    make_category,
    make_city,
    make_national_code,
    make_platform_setting,
    make_png,
    make_product,
    make_seller,
    make_shipping_method,
    make_user,
)
from orders.models import Order, Payment, SellerOrder
from orders.services import create_order
from products.models import Product
from sellers.models import SellerProfile, ShippingMethod
from users.models import CustomerAddress, User

MADE_TO_ORDER = {
    'has_stock': True,
    'stock_price': 100000,
    'accepts_preorders': True,
    'preorder_pricing_type': 'FIXED',
    'preorder_price': 120000,
    'preparation_days': 3,
    'daily_preorder_capacity': 5,
}


class RegisterTests(TestCase):

    def test_first_field_gets_focus(self):
        page = self.client.get(reverse('users:register'))
        form = page.context['form']

        self.assertTrue(form.fields['first_name'].widget.attrs.get('autofocus'))
        self.assertNotIn('autofocus', form.fields['phone_number'].widget.attrs)

    def test_password_errors_are_persian_and_list_the_rules(self):
        response = self.client.post(reverse('users:register'), {
            'first_name': 'علی',
            'last_name': 'رضایی',
            'phone_number': '09121234567',
            'password1': '1234',
            'password2': '1234',
        })

        errors = response.context['form'].errors['password1']
        self.assertIn('رمز عبور کوتاه است؛ باید دست‌کم ۸ نویسه داشته باشد.', errors)
        self.assertIn('این رمز عبور خیلی رایج است و راحت حدس زده می‌شود.', errors)
        self.assertIn('رمز عبور نباید فقط عدد باشد.', errors)
        self.assertNotIn('password2', response.context['form'].errors)

        self.assertContains(response, 'رمز عبور باید این قوانین را داشته باشد')
        self.assertNotContains(response, 'This password')
        self.assertNotContains(response, 'too common')

    def test_common_password_has_one_persian_message(self):
        response = self.client.post(reverse('users:register'), {
            'first_name': 'علی',
            'last_name': 'رضایی',
            'phone_number': '09121234567',
            'password1': 'password123',
            'password2': 'password123',
        })

        self.assertEqual(
            response.context['form'].errors['password1'],
            ['این رمز عبور خیلی رایج است و راحت حدس زده می‌شود.'],
        )

    def test_good_password_shows_only_a_hint(self):
        page = self.client.get(reverse('users:register'))
        self.assertContains(page, 'دست‌کم ۸ نویسه، ترکیبی از حرف و عدد.')
        self.assertNotContains(page, 'رمز عبور باید این قوانین را داشته باشد')


class SellerSignupTests(TestCase):

    def test_dropdown_arrow_stays_single(self):
        page = self.client.get(reverse('users:register'))
        self.assertEqual(page.status_code, 200)

        self.client.force_login(make_user('09125555555'))
        signup = self.client.get(reverse('seller_signup')).content.decode()
        self.assertNotIn('background: var(--color-cream)', signup)
        self.assertNotIn('background: #fff;', signup)

        css = open(finders.find('core/charsoo.css'), encoding='utf-8').read()
        self.assertIn('background-repeat: no-repeat !important;', css)

    def test_photo_is_required_and_custom_orders_explained(self):
        self.client.force_login(make_user('09125555555'))

        page = self.client.get(reverse('seller_signup'))
        self.assertContains(page, 'یک عکس از محصولی که خودتان ساخته‌اید')
        self.assertContains(page, 'سفارش اختصاصی هم می‌پذیرم')
        self.assertContains(page, 'طرح، رنگ یا اندازه‌ی دلخواهش')

        response = self.client.post(reverse('seller_signup'), {
            'shop_name': 'دوخت مریم',
            'national_code': '0499370899',
            'city': make_city().pk,
            'accept_agreement': 'on',
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['errors']['sample_photo'], ['یک عکس از محصولی که خودتان ساخته‌اید بفرستید.'])
        self.assertFalse(SellerProfile.objects.exists())


class MadeToOrderVisibilityTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        make_shipping_method(self.seller)

    def test_fixed_price_made_to_order_hides_while_in_stock(self):
        product = make_product(self.seller, 'کیک', variant=dict(MADE_TO_ORDER), stock_quantity=2)
        variant = default_variant(product)

        page = self.client.get(product.get_absolute_url())
        self.assertContains(page, 'افزودن به سبد خرید')
        self.assertNotContains(page, 'افزودن پیش‌سفارش به سبد')
        self.assertIsNone(page.context['preorder_today'])

        response = self.client.post(
            reverse('cart:add', args=[variant.pk]),
            {'supply_type': 'PREORDER', 'quantity': 1},
            HTTP_ACCEPT='application/json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('آماده موجود است', response.json()['message'])
        self.assertFalse(CartItem.objects.exists())

    def test_out_of_stock_product_offers_fixed_price_and_stays_listed(self):
        product = make_product(self.seller, 'کیک', variant=dict(MADE_TO_ORDER), stock_quantity=0)

        page = self.client.get(product.get_absolute_url())
        self.assertContains(page, 'افزودن پیش‌سفارش به سبد')
        self.assertTrue(default_variant(product).fixed_preorder_open)

        home = self.client.get(reverse('home'))
        self.assertContains(home, product.title)
        self.assertContains(home, 'سفارشی')


class PostalCodeTests(TestCase):

    def test_address_form_requires_a_ten_digit_postal_code(self):
        user = make_user('09127777777')
        self.client.force_login(user)
        data = {'city': make_city().pk, 'address': 'خیابان آزادی، کوچه‌ی گلستان', 'postal_code': ''}

        response = self.client.post(reverse('users:address_create'), data)
        self.assertContains(response, 'کد پستی را وارد کنید.')

        response = self.client.post(reverse('users:address_create'), {**data, 'postal_code': '۱۲۳۴'})
        self.assertContains(response, 'کد پستی باید ۱۰ رقم باشد.')
        self.assertFalse(CustomerAddress.objects.exists())

        self.client.post(reverse('users:address_create'), {**data, 'postal_code': '۱۲۳۴۵-۶۷۸۹۰'})
        self.assertEqual(CustomerAddress.objects.get().postal_code, '1234567890')

    def test_checkout_rejects_an_old_address_without_postal_code(self):
        make_platform_setting(10)
        seller = make_seller()
        shipping = make_shipping_method(seller)
        buyer = make_user('09127777777')
        address = make_address(buyer)
        CustomerAddress.objects.filter(pk=address.pk).update(postal_code='')
        add_cart_item(buyer, default_variant(make_product(seller, stock_quantity=3)))

        from django.core.exceptions import ValidationError

        with self.assertRaisesMessage(ValidationError, 'کد پستی'):
            create_order(buyer, address.pk, {seller.pk: shipping.pk})


class ShopNameTests(TestCase):

    def test_label_adds_prefix_once(self):
        self.assertEqual(shop_label('گلدوزی رعنا'), 'فروشگاه گلدوزی رعنا')
        self.assertEqual(shop_label('فروشگاه نان'), 'فروشگاه نان')
        self.assertEqual(shop_label('  نان   محلی '), 'فروشگاه نان محلی')
        self.assertEqual(shop_label(''), '')

    def test_pages_show_the_prefix_and_shop_cards_show_rating(self):
        seller = make_seller()
        SellerProfile.objects.filter(pk=seller.pk).update(shop_name='گلدوزی رعنا', rating_avg=4.5, rating_count=8)
        make_shipping_method(seller)
        product = make_product(seller, 'رومیزی گلدوزی', stock_quantity=2)

        home = self.client.get(reverse('home'))
        self.assertContains(home, 'فروشگاه گلدوزی رعنا')
        self.assertNotContains(home, 'فروشگاه  گلدوزی رعنا')
        self.assertContains(home, '★ 4.5')
        self.assertContains(home, '8 نظر')

        page = self.client.get(product.get_absolute_url())
        self.assertContains(page, 'فروشگاه گلدوزی رعنا')
        self.assertNotContains(page, 'فروشگاه: گلدوزی رعنا')


class NotificationPlacementTests(TestCase):

    def test_panels_have_no_notifications_tab(self):
        seller = make_seller()
        make_shipping_method(seller)
        staff = make_user('09120000099', is_staff=True)

        for user, url in (
            (seller.user, reverse('seller_dashboard')),
            (make_user('09127777777'), reverse('users:dashboard')),
            (staff, reverse('staff:dashboard')),
        ):
            with self.subTest(url=url):
                self.client.force_login(user)
                page = self.client.get(url).content.decode()
                self.assertNotIn('audience=SELLER', page)
                self.assertNotIn('audience=BUYER', page)
                self.assertNotIn('audience=ADMIN', page)
                self.assertIn('data-notif-toggle', page)


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class StaffCreateTests(TestCase):

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()

        make_platform_setting(10)
        self.staff = make_user('09120000099', is_staff=True)
        self.client.force_login(self.staff)
        self.city = make_city()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def test_list_pages_link_to_the_create_pages(self):
        for list_name, create_name in (
            ('staff:sellers', 'staff:seller_create'),
            ('staff:products', 'staff:product_create'),
            ('staff:orders', 'staff:order_create'),
        ):
            with self.subTest(page=list_name):
                self.assertContains(self.client.get(reverse(list_name)), reverse(create_name))
                self.assertEqual(self.client.get(reverse(create_name)).status_code, 200)

        self.client.force_login(make_user('09127777777'))
        self.assertNotEqual(self.client.get(reverse('staff:order_create')).status_code, 200)

    def test_staff_creates_an_approved_seller_with_a_new_account(self):
        data = {
            'phone_number': '۰۹۱۲۳۳۳۴۴۴۴',
            'first_name': 'رعنا',
            'last_name': 'کریمی',
            'password': 'gol-dozi-1405',
            'shop_name': 'گلدوزی رعنا',
            'national_code': '0499370899',
            'city': self.city.pk,
            'shipping_name': 'پست پیشتاز',
            'shipping_cost': '45,000',
            'is_accepting_orders': 'on',
        }

        response = self.client.post(reverse('staff:seller_create'), {**data, 'password': '1234'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('password', response.context['form'].errors)

        response = self.client.post(reverse('staff:seller_create'), data)
        seller = SellerProfile.objects.get()
        self.assertRedirects(response, reverse('staff:seller_detail', args=[seller.pk]), fetch_redirect_response=False)

        self.assertEqual(seller.status, SellerProfile.Status.APPROVED)
        self.assertTrue(seller.is_accepting_orders)
        self.assertEqual((seller.user.phone_number, seller.contact_phone), ('09123334444', '09123334444'))
        self.assertTrue(seller.user.check_password('gol-dozi-1405'))
        self.assertTrue(seller.needs_agreement)
        self.assertEqual(ShippingMethod.objects.get(seller=seller).cost, 45000)
        self.assertTrue(Notification.objects.filter(user=seller.user, title__contains='تأیید شد').exists())

        # همان شماره دوباره فروشگاه نمی‌گیرد
        response = self.client.post(reverse('staff:seller_create'), {**data, 'national_code': make_national_code(1234567)})
        self.assertIn('phone_number', response.context['form'].errors)

    def test_existing_user_becomes_a_seller_without_a_password(self):
        user = make_user('09124444444')

        response = self.client.post(reverse('staff:seller_create'), {
            'phone_number': '09124444444',
            'shop_name': 'نان محلی',
            'national_code': '0499370899',
            'city': self.city.pk,
            'is_accepting_orders': 'on',
        })

        self.assertIn('is_accepting_orders', response.context['form'].errors)

        self.client.post(reverse('staff:seller_create'), {
            'phone_number': '09124444444',
            'shop_name': 'نان محلی',
            'national_code': '0499370899',
            'city': self.city.pk,
        })
        seller = SellerProfile.objects.get()
        self.assertEqual(seller.user, user)
        self.assertFalse(seller.is_accepting_orders)

    def test_staff_adds_an_approved_product_for_a_shop(self):
        seller = make_seller()
        category = make_category()

        page = self.client.get(reverse('staff:product_create'), {'seller': seller.pk})
        self.assertContains(page, 'این محصول برای کدام فروشگاه است؟')
        self.assertContains(page, reverse('staff:product_category_attributes'))

        data = {
            'title': 'کلوچه‌ی گردویی',
            'description': 'کلوچه‌ی تازه با گردوی ایرانی',
            'category': category.pk,
            'unit': 'PIECE',
            'has_stock': 'on',
            'stock_price': '80000',
            'stock_quantity': '6',
        }

        response = self.client.post(reverse('staff:product_create'), data)
        self.assertEqual(response.status_code, 200)
        self.assertIn('seller', response.context['seller_form'].errors)
        self.assertFalse(Product.objects.exists())

        response = self.client.post(reverse('staff:product_create'), {**data, 'seller': seller.pk})
        product = Product.objects.get()
        self.assertRedirects(response, reverse('staff:product_detail', args=[product.pk]), fetch_redirect_response=False)
        self.assertEqual((product.seller, product.status), (seller, Product.Status.APPROVED))
        self.assertEqual(default_variant(product).ready_quantity, 6)
        self.assertTrue(Notification.objects.filter(user=seller.user, title__contains='تأیید شد').exists())
        self.assertEqual(product.status_history.get().changed_by, self.staff)

    def _order_data(self, variant, **extra):
        data = {
            'phone_number': '09127777777',
            'city': self.city.pk,
            'address': 'خیابان آزادی، کوچه‌ی گلستان، پلاک ۴',
            'postal_code': '1234567890',
            'payment': 'unpaid',
            'items-TOTAL_FORMS': '4',
            'items-INITIAL_FORMS': '0',
            'items-MIN_NUM_FORMS': '0',
            'items-MAX_NUM_FORMS': '8',
            'items-0-variant': variant.pk,
            'items-0-supply_type': 'STOCK',
            'items-0-quantity': '2',
        }
        data.update(extra)
        return data

    def test_order_for_a_new_customer_waits_for_online_payment(self):
        seller = make_seller()
        make_shipping_method(seller)
        variant = default_variant(make_product(seller, 'مربا', stock_quantity=5))

        response = self.client.post(reverse('staff:order_create'), self._order_data(variant))
        self.assertEqual(response.status_code, 200)
        self.assertIn('first_name', response.context['form'].errors)
        self.assertIn('password', response.context['form'].errors)
        self.assertFalse(Order.objects.exists())

        response = self.client.post(reverse('staff:order_create'), self._order_data(
            variant, first_name='سارا', last_name='احمدی', password='moraba-shirin-77',
        ))
        order = Order.objects.get()
        self.assertRedirects(response, reverse('staff:order_detail', args=[order.pk]), fetch_redirect_response=False)

        customer = User.objects.get(phone_number='09127777777')
        self.assertEqual(order.user, customer)
        self.assertEqual(order.created_by_staff, self.staff)
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        self.assertGreater(order.payment_expires_at, timezone.now() + timedelta(hours=47))
        self.assertEqual(order.postal_code, '1234567890')
        self.assertEqual(CustomerAddress.objects.get(profile__user=customer).postal_code, '1234567890')
        self.assertTrue(Notification.objects.filter(user=customer, title__contains='برای شما ثبت شد').exists())

        self.client.force_login(customer)
        page = self.client.get(reverse('orders:order_detail', args=[order.pk]))
        self.assertContains(page, reverse('orders:payment_start', args=[order.pk]))

    def test_order_paid_outside_the_site_goes_straight_to_the_seller(self):
        seller = make_seller()
        make_shipping_method(seller)
        customer = make_user('09127777777')
        variant = default_variant(make_product(seller, 'مربا', stock_quantity=5))

        response = self.client.post(reverse('staff:order_create'), self._order_data(variant, payment='paid'))
        self.assertIn('payment_reference', response.context['form'].errors)

        self.client.post(reverse('staff:order_create'), self._order_data(
            variant, payment='paid', payment_reference='کارت-۱۲۳۴',
        ))

        order = Order.objects.get()
        seller_order = order.seller_orders.get()
        payment = Payment.objects.get(order=order)

        self.assertEqual(order.user, customer)
        self.assertEqual((order.payment_status, seller_order.status), (Order.PaymentStatus.PAID, SellerOrder.Status.PENDING))
        self.assertEqual((payment.gateway, payment.status), ('offline', Payment.Status.SUCCESS))
        self.assertEqual(default_variant(variant.product).inventory.stock_quantity, 3)
        self.assertTrue(Notification.objects.filter(user=seller.user, title__contains='سفارش جدید').exists())

        detail = self.client.get(reverse('staff:order_detail', args=[order.pk]))
        self.assertContains(detail, 'پرداخت بیرون از سایت (ثبت مدیر)')
        self.assertContains(detail, 'ثبت‌شده توسط مدیر')

    def test_order_needs_items_and_respects_made_to_order_rule(self):
        seller = make_seller()
        make_shipping_method(seller)
        make_user('09127777777')
        variant = default_variant(make_product(seller, 'کیک', variant=dict(MADE_TO_ORDER), stock_quantity=2))

        response = self.client.post(reverse('staff:order_create'), self._order_data(variant, **{'items-0-variant': ''}))
        self.assertContains(response, 'دست‌کم یک محصول برای سفارش انتخاب کنید.')

        response = self.client.post(reverse('staff:order_create'), self._order_data(variant, **{'items-0-supply_type': 'PREORDER'}))
        self.assertContains(response, 'این محصول آماده موجود است')
        self.assertFalse(Order.objects.exists())


class PostgresLockTests(TestCase):
    """
    روی PostgreSQL، قفل (FOR UPDATE) روی سمت تهیِ LEFT JOIN خطا می‌دهد و تست‌های
    SQLite این را نشان نمی‌دهند؛ درخواست پشتیبانیِ بدون سفارش باید فقط ردیف خودش را قفل کند.
    """

    def test_support_request_locks_only_its_own_row(self):
        import inspect

        from disputes import services

        for func in (services.add_message, services.withdraw_dispute):
            with self.subTest(func=func.__name__):
                self.assertIn("select_for_update(of=('self',))", inspect.getsource(func))
