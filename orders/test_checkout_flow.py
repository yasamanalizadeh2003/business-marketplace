from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from core.testing import (
    add_cart_item,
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
from orders.models import Order, Payment, SellerOrder
from orders.stages import build_steps, filter_statuses, progress_bars
from orders.workflow import BUYER, SELLER, change_seller_order_status
from sellers.models import ShippingMethod


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class CheckoutFlowTests(TestCase):

    def setUp(self):
        make_platform_setting(10)
        self.seller = make_seller()
        self.cheap = make_shipping_method(self.seller, cost=30000)
        self.express = ShippingMethod.objects.create(seller=self.seller, name='پست پیشتاز', cost=55000)
        self.product = make_product(self.seller, 'کلوچه', stock_quantity=5)
        self.buyer = make_user('09127777777')
        self.address = make_address(self.buyer)
        add_cart_item(self.buyer, default_variant(self.product), quantity=2)
        self.client.force_login(self.buyer)

    def test_cheapest_shipping_is_preselected_and_totals_include_it(self):
        page = self.client.get(reverse('orders:checkout'))
        seller_data = page.context['sellers_data'][0]

        self.assertEqual(seller_data['selected_method_id'], self.cheap.pk)
        self.assertEqual(page.context['shipping_total'], 30000)
        self.assertEqual(page.context['payable_total'], 200000 + 30000)
        self.assertContains(page, 'ثبت سفارش و پرداخت')
        self.assertContains(page, f'value="{self.cheap.pk}"\n                                                data-shipping-cost="30000"\n                                                checked')

    def test_submit_goes_straight_to_the_gateway(self):
        response = self.client.post(reverse('orders:checkout'), {
            'address_id': self.address.pk,
            f'shipping_method_{self.seller.pk}': self.express.pk,
        })

        order = Order.objects.get()
        payment = order.payments.get()

        self.assertRedirects(
            response,
            reverse('orders:fake_gateway', args=[payment.gateway_token]),
            fetch_redirect_response=False,
        )
        self.assertEqual(order.seller_orders.get().shipping_method_id, self.express.pk)
        self.assertEqual(payment.status, Payment.Status.PENDING)

    def test_gateway_error_lands_on_order_page(self):
        with mock.patch('orders.views.start_payment', side_effect=ValidationError('درگاه در دسترس نیست.')):
            response = self.client.post(reverse('orders:checkout'), {
                'address_id': self.address.pk,
                f'shipping_method_{self.seller.pk}': self.cheap.pk,
            }, follow=True)

        order = Order.objects.get()
        self.assertRedirects(response, reverse('orders:order_detail', args=[order.pk]))
        self.assertContains(response, 'اتصال به درگاه پرداخت انجام نشد')

    def test_old_intermediate_page_redirects_to_order(self):
        self.buyer.cart.items.all().delete()
        order = place_order(self.buyer, default_variant(self.product))

        response = self.client.get(reverse('orders:checkout_success', args=[order.pk]))
        self.assertRedirects(response, reverse('orders:order_detail', args=[order.pk]))

    def test_invalid_shipping_keeps_choices(self):
        response = self.client.post(reverse('orders:checkout'), {
            'address_id': self.address.pk,
            f'shipping_method_{self.seller.pk}': '999999',
        })

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Order.objects.exists())
        self.assertEqual(response.context['sellers_data'][0]['selected_method_id'], self.cheap.pk)


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class OrderStageTests(TestCase):

    def setUp(self):
        make_platform_setting(10)
        self.seller = make_seller()
        self.product = make_product(self.seller, 'کلوچه', stock_quantity=9)
        self.buyer = make_user('09127777777')

    def paid(self):
        order = place_order(self.buyer, default_variant(self.product))
        pay_order(order)
        return order.seller_orders.get()

    def step(self, seller_order, status, role=SELLER):
        actor = self.seller.user if role == SELLER else self.buyer
        change_seller_order_status(seller_order_id=seller_order.pk, to_status=status, actor=actor, role=role)
        seller_order.refresh_from_db()

    def test_steps_follow_the_order(self):
        seller_order = self.paid()
        self.assertEqual([s['state'] for s in build_steps(seller_order)], ['current', 'todo', 'todo', 'todo', 'todo'])

        self.step(seller_order, SellerOrder.Status.ACCEPTED)
        self.step(seller_order, SellerOrder.Status.PROCESSING)
        states = [s['state'] for s in build_steps(seller_order)]
        self.assertEqual(states, ['done', 'done', 'current', 'todo', 'todo'])
        self.assertEqual(progress_bars(seller_order.status), [True] * 3 + [False] * 2)

        # ارسال آخرین مرحله است و همان لحظه «انجام‌شده» نمایش داده می‌شود
        self.step(seller_order, SellerOrder.Status.READY)
        self.step(seller_order, SellerOrder.Status.SHIPPED)
        self.assertEqual([s['state'] for s in build_steps(seller_order)], ['done'] * 5)

    def test_rejected_order_stops_the_path(self):
        seller_order = self.paid()
        change_seller_order_status(
            seller_order_id=seller_order.pk, to_status=SellerOrder.Status.REJECTED,
            actor=self.seller.user, role=SELLER, note='مواد اولیه تمام شد',
        )
        seller_order.refresh_from_db()

        steps = build_steps(seller_order)
        self.assertEqual([s['state'] for s in steps], ['done', 'stopped'])
        self.assertEqual(steps[-1]['label'], 'رد شد')

    def test_seller_list_has_stage_tabs_with_counts(self):
        first, second = self.paid(), self.paid()
        self.step(second, SellerOrder.Status.ACCEPTED)
        self.step(second, SellerOrder.Status.PROCESSING)

        self.client.force_login(self.seller.user)
        page = self.client.get(reverse('seller_orders'))
        counts = {tab['key']: tab['count'] for tab in page.context['stage_tabs']}

        self.assertEqual((counts['new'], counts['processing'], counts['shipped']), (1, 1, 0))
        self.assertNotIn('done', counts)
        self.assertEqual(page.context['all_count'], 2)

        processing = self.client.get(reverse('seller_orders'), {'status': 'processing'})
        self.assertEqual([o.pk for o in processing.context['orders']], [second.pk])

        # نشانی قدیمی «در جریان» هنوز کار می‌کند
        self.assertEqual(filter_statuses('active'), (SellerOrder.Status.ACCEPTED, SellerOrder.Status.PROCESSING, SellerOrder.Status.READY))
        legacy = self.client.get(reverse('seller_orders'), {'status': 'active'})
        self.assertEqual([o.pk for o in legacy.context['orders']], [second.pk])

        detail = self.client.get(reverse('seller_order_detail', args=[second.pk]))
        self.assertContains(detail, 'مراحل سفارش')
        self.assertContains(detail, 'cs-step is-current')

    def test_buyer_order_page_shows_steps_after_payment(self):
        seller_order = self.paid()
        self.client.force_login(self.buyer)

        page = self.client.get(reverse('orders:order_detail', args=[seller_order.order_id]))
        self.assertContains(page, 'cs-steps')
