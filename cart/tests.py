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
