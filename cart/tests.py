from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from cart.models import CartItem
from core.testing import (
    PASSWORD,
    default_variant,
    make_product,
    make_seller,
    make_user,
)
from products.models import Product


class AddToCartTests(TestCase):

    def setUp(self):
        self.product = make_product(make_seller(), stock_quantity=2)
        self.variant = default_variant(self.product)
        self.add_url = reverse('cart:add', args=[self.variant.pk])

    def test_ajax_error_message_is_plain_text(self):
        response = self.client.post(
            self.add_url,
            {'supply_type': 'STOCK', 'quantity': '99'},
            HTTP_ACCEPT='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['message'], 'موجودی کافی نیست.')

    def test_invalid_quantity_has_readable_message(self):
        response = self.client.post(
            self.add_url,
            {'supply_type': 'STOCK', 'quantity': 'abc'},
            HTTP_ACCEPT='application/json',
        )

        self.assertEqual(response.json()['message'], 'تعداد واردشده معتبر نیست.')

    def test_external_next_url_is_ignored(self):
        response = self.client.post(self.add_url, {
            'supply_type': 'STOCK',
            'quantity': '1',
            'next': 'https://evil.example/',
        })

        self.assertRedirects(
            response, reverse('cart:detail'), fetch_redirect_response=False
        )

    def test_internal_next_url_is_kept(self):
        response = self.client.post(self.add_url, {
            'supply_type': 'STOCK',
            'quantity': '1',
            'next': '/?page=2',
        })

        self.assertRedirects(response, '/?page=2', fetch_redirect_response=False)


class GuestCartMergeTests(TestCase):

    def setUp(self):
        self.product = make_product(make_seller(), stock_quantity=5)
        self.variant = default_variant(self.product)
        self.buyer = make_user('09128888888')

    def _guest_add(self, quantity=1):
        self.client.post(
            reverse('cart:add', args=[self.variant.pk]),
            {'supply_type': 'STOCK', 'quantity': str(quantity)},
        )

    def _login(self):
        return self.client.post(reverse('users:login'), {
            'phone_number': '09128888888',
            'password': PASSWORD,
        })

    def test_guest_cart_is_merged_once(self):
        self._guest_add(2)
        self._login()

        item = CartItem.objects.get(cart__user=self.buyer, variant=self.variant)
        self.assertEqual(item.quantity, 2)
        self.assertNotIn('cart', self.client.session)

        # ورود دوباره در همان Session نباید اقلام را دوباره اضافه کند.
        self.client.force_login(self.buyer)
        item.refresh_from_db()
        self.assertEqual(item.quantity, 2)

    def test_unavailable_items_are_skipped_with_warning(self):
        self._guest_add()
        Product.objects.filter(pk=self.product.pk).update(
            status=Product.Status.PENDING
        )

        response = self._login()

        self.assertFalse(CartItem.objects.filter(cart__user=self.buyer).exists())
        self.assertNotIn('cart', self.client.session)
        warnings = [
            str(message) for message in get_messages(response.wsgi_request)
            if message.level_tag == 'warning'
        ]
        self.assertEqual(len(warnings), 1)


# --------------------------------------------------
# مرحله ۳: بسته‌بندی هدیه در سبد خرید
# --------------------------------------------------

from cart.models import Cart

JSON = {'HTTP_ACCEPT': 'application/json'}


class GiftPackagingCartTests(TestCase):

    def setUp(self):
        self.product = make_product(make_seller(), stock_quantity=5)
        Product.objects.filter(pk=self.product.pk).update(
            supports_gift_packaging=True, gift_packaging_fee=15000,
        )
        self.variant = default_variant(self.product)
        self.gift_url = reverse('cart:gift', args=[self.variant.pk, 'STOCK'])

    def _add(self, quantity=2):
        self.client.post(
            reverse('cart:add', args=[self.variant.pk]),
            {'supply_type': 'STOCK', 'quantity': str(quantity)},
        )

    def test_member_toggle_updates_totals(self):
        buyer = make_user('09128888888')
        self.client.force_login(buyer)
        self._add(2)

        data = self.client.post(self.gift_url, {'gift_packaging': '1'}, **JSON).json()

        self.assertTrue(data['success'])
        self.assertEqual(data['gift_total'], 2 * 15000)
        self.assertEqual(data['item_total'], 2 * 100000 + 2 * 15000)
        self.assertEqual(data['total_price'], 2 * 100000 + 2 * 15000)
        self.assertTrue(CartItem.objects.get(cart__user=buyer).gift_packaging)

        data = self.client.post(self.gift_url, {'gift_packaging': '0'}, **JSON).json()
        self.assertEqual(data['total_price'], 2 * 100000)

    def test_product_without_gift_option_is_rejected(self):
        Product.objects.filter(pk=self.product.pk).update(supports_gift_packaging=False)
        self.client.force_login(make_user('09128888888'))
        self._add()

        response = self.client.post(self.gift_url, {'gift_packaging': '1'}, **JSON)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['message'], 'این محصول بسته‌بندی هدیه ندارد.')

    def test_guest_gift_flag_survives_login(self):
        self._add(1)
        self.client.post(self.gift_url, {'gift_packaging': '1'}, **JSON)
        self.assertTrue(self.client.session['cart'][f'{self.variant.pk}:STOCK']['gift_packaging'])

        page = self.client.get(reverse('cart:detail'))
        self.assertEqual(page.context['gift_total'], 15000)
        self.assertEqual(page.context['total_price'], 100000 + 15000)

        make_user('09128888888')
        self.client.post(reverse('users:login'), {
            'phone_number': '09128888888', 'password': PASSWORD,
        })

        self.assertTrue(CartItem.objects.get(variant=self.variant).gift_packaging)

    def test_cart_page_shows_gift_option_only_when_supported(self):
        self.client.force_login(make_user('09128888888'))
        self._add(1)

        self.assertContains(self.client.get(reverse('cart:detail')), 'data-gift-url=')

        Product.objects.filter(pk=self.product.pk).update(supports_gift_packaging=False)
        self.assertNotContains(self.client.get(reverse('cart:detail')), 'data-gift-url=')

    def test_remove_returns_cart_totals(self):
        self.client.force_login(make_user('09128888888'))
        self._add(1)

        data = self.client.post(
            reverse('cart:remove', args=[self.variant.pk, 'STOCK']), **JSON,
        ).json()

        self.assertEqual((data['total_items'], data['total_price']), (0, 0))
        self.assertFalse(Cart.objects.get().items.exists())
