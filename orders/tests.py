from datetime import timedelta
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from cart.models import CartItem
from core.testing import (
    add_cart_item,
    default_variant,
    make_address,
    make_platform_setting,
    make_product,
    make_seller,
    make_shipping_method,
    make_user,
    place_order,
)
from orders.models import InventoryReservation, Order, SellerOrder
from orders.services import create_order, release_expired_orders
from products.models import Inventory, ProductionCapacity


PREORDER_VARIANT = {
    'accepts_preorders': True,
    'preorder_pricing_type': 'FIXED',
    'preorder_price': 50000,
    'preparation_days': 2,
    'daily_preorder_capacity': 2,
}


class CreateOrderTests(TestCase):

    def setUp(self):
        make_platform_setting(rate=10)
        self.seller = make_seller()
        self.shipping = make_shipping_method(self.seller, cost=30000)
        self.buyer = make_user('09127777777')
        self.address = make_address(self.buyer)

    def _create(self, buyer=None, address=None):
        buyer = buyer or self.buyer
        address = address or self.address
        return create_order(buyer, address.pk, {self.seller.pk: self.shipping.pk})

    def test_stock_order_reserves_inventory_and_computes_totals(self):
        variant = default_variant(make_product(self.seller, stock_quantity=5))
        add_cart_item(self.buyer, variant, quantity=2)

        order = self._create()

        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(order.total_price, 2 * 100000 + 30000)
        seller_order = order.seller_orders.get()
        self.assertEqual(seller_order.commission_amount, 20000)
        self.assertEqual(seller_order.status, SellerOrder.Status.PENDING_PAYMENT)

        inventory = Inventory.objects.get(variant=variant)
        self.assertEqual((inventory.stock_quantity, inventory.reserved_quantity), (5, 2))
        self.assertFalse(CartItem.objects.filter(cart__user=self.buyer).exists())

    def test_order_fails_when_stock_is_not_enough(self):
        variant = default_variant(make_product(self.seller, stock_quantity=1))
        add_cart_item(self.buyer, variant, quantity=2)

        with self.assertRaises(ValidationError):
            self._create()

        self.assertFalse(Order.objects.exists())
        self.assertTrue(CartItem.objects.filter(cart__user=self.buyer).exists())

    def test_preorder_capacity_is_reserved_and_enforced(self):
        variant = default_variant(
            make_product(self.seller, variant=dict(PREORDER_VARIANT))
        )
        add_cart_item(self.buyer, variant, 'PREORDER', 2)
        self._create()

        capacity = ProductionCapacity.objects.get(variant=variant)
        self.assertEqual(capacity.reserved_quantity, 2)

        other = make_user('09126666666')
        add_cart_item(other, variant, 'PREORDER', 1)

        with self.assertRaises(ValidationError):
            self._create(buyer=other, address=make_address(other))


class ReleaseExpiredOrdersTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.buyer = make_user('09127777777')

    def _expire(self, order):
        Order.objects.filter(pk=order.pk).update(
            payment_expires_at=timezone.now() - timedelta(minutes=1)
        )

    def test_expired_order_releases_reservations(self):
        variant = default_variant(make_product(self.seller, stock_quantity=5))
        order = place_order(self.buyer, variant, quantity=2)
        self._expire(order)

        result = release_expired_orders()

        self.assertEqual((result.released, result.failed), (1, []))
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.EXPIRED)
        self.assertEqual(
            set(order.seller_orders.values_list('status', flat=True)),
            {SellerOrder.Status.CANCELLED},
        )
        self.assertEqual(Inventory.objects.get(variant=variant).reserved_quantity, 0)
        self.assertEqual(
            InventoryReservation.objects.get().status,
            InventoryReservation.Status.RELEASED,
        )

    def test_order_within_deadline_is_untouched(self):
        variant = default_variant(make_product(self.seller, stock_quantity=5))
        order = place_order(self.buyer, variant)

        result = release_expired_orders()

        self.assertEqual(result.released, 0)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)

    def test_one_broken_order_does_not_block_the_others(self):
        broken_variant = default_variant(
            make_product(self.seller, 'محصول اول', stock_quantity=5)
        )
        healthy_variant = default_variant(
            make_product(self.seller, 'محصول دوم', stock_quantity=5)
        )
        broken = place_order(self.buyer, broken_variant)
        healthy = place_order(self.buyer, healthy_variant)
        self._expire(broken)
        self._expire(healthy)

        # رزرو ثبت‌شده با موجودی رزروشده نمی‌خواند.
        Inventory.objects.filter(variant=broken_variant).update(reserved_quantity=0)

        with self.assertLogs('orders.services', level='ERROR'):
            result = release_expired_orders()

        self.assertEqual(result.released, 1)
        self.assertEqual([order_id for order_id, _ in result.failed], [broken.pk])
        broken.refresh_from_db()
        healthy.refresh_from_db()
        self.assertEqual(broken.status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(healthy.status, Order.Status.EXPIRED)

    def test_command_reports_released_orders(self):
        variant = default_variant(make_product(self.seller, stock_quantity=5))
        self._expire(place_order(self.buyer, variant))
        out = StringIO()

        call_command('release_expired_orders', stdout=out)

        self.assertIn('1 سفارش منقضی شد', out.getvalue())


# --------------------------------------------------
# پرداخت
# --------------------------------------------------

from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from django.urls import reverse

from core.testing import pay_order
from orders.checks import payment_gateway_settings
from orders.gateways import GatewayError, ZarinpalGateway, get_gateway
from orders.models import Payment, PaymentGatewayLog, ProductionReservation
from orders.payment_services import process_callback, start_payment
from orders.services import PAYMENT_GATEWAY_GRACE_MINUTES
from orders.workflow import BUYER, SELLER, allowed_transitions, change_seller_order_status
from products.models import InventoryMovement


FAKE_GATEWAY = override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
CALLBACK = 'http://testserver/orders/payment/callback/'


@FAKE_GATEWAY
class FakePaymentFlowTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.buyer = make_user('09127777777')
        self.variant = default_variant(make_product(self.seller, stock_quantity=5))
        self.order = place_order(self.buyer, self.variant, quantity=2)
        self.client.force_login(self.buyer)

    def _inventory(self):
        inventory = Inventory.objects.get(variant=self.variant)
        return inventory.stock_quantity, inventory.reserved_quantity

    def test_successful_payment_finalizes_order(self):
        response = self.client.post(reverse('orders:payment_start', args=[self.order.pk]))
        payment = self.order.payments.get()
        gateway_url = reverse('orders:fake_gateway', args=[payment.gateway_token])
        self.assertRedirects(response, gateway_url, fetch_redirect_response=False)
        self.assertEqual(self.client.get(gateway_url).status_code, 200)

        response = self.client.get(
            reverse('orders:payment_callback'),
            {'Authority': payment.gateway_token, 'Status': 'OK'},
        )

        self.assertRedirects(
            response,
            reverse('orders:order_detail', args=[self.order.pk]),
            fetch_redirect_response=False,
        )
        self.order.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PAID)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)
        self.assertIsNotNone(self.order.paid_at)
        self.assertEqual(payment.status, Payment.Status.SUCCESS)
        self.assertEqual(payment.gateway_reference, f'FAKE-{payment.pk}')

        seller_order = self.order.seller_orders.get()
        self.assertEqual(seller_order.status, SellerOrder.Status.PENDING)
        self.assertTrue(
            seller_order.status_history.filter(to_status=SellerOrder.Status.PENDING).exists()
        )
        self.assertEqual(self._inventory(), (3, 0))
        self.assertEqual(
            InventoryReservation.objects.get().status,
            InventoryReservation.Status.CONSUMED,
        )
        self.assertTrue(
            InventoryMovement.objects.filter(movement_type='SALE', stock_delta=-2).exists()
        )

    def test_callback_is_idempotent(self):
        payment = pay_order(self.order)

        again = process_callback(authority=payment.gateway_token, status='OK')

        self.assertEqual(again.status, Payment.Status.SUCCESS)
        self.assertEqual(self._inventory(), (3, 0))

    def test_cancelled_payment_can_be_retried(self):
        first = pay_order(self.order, status='NOK')

        self.assertEqual(first.status, Payment.Status.FAILED)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PENDING_PAYMENT)

        second = pay_order(self.order)
        self.assertEqual(second.status, Payment.Status.SUCCESS)

    def test_payment_after_expiry_is_marked_for_refund(self):
        start_payment(order_id=self.order.pk, user=self.buyer, callback_url=CALLBACK)
        payment = self.order.payments.get()
        long_ago = timezone.now() - timedelta(minutes=PAYMENT_GATEWAY_GRACE_MINUTES + 5)
        Order.objects.filter(pk=self.order.pk).update(payment_expires_at=long_ago)
        Payment.objects.filter(pk=payment.pk).update(created_at=long_ago)

        self.assertEqual(release_expired_orders().released, 1)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.FAILED)

        result = process_callback(authority=payment.gateway_token, status='OK')

        self.assertEqual(result.status, Payment.Status.LATE_SUCCESS)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.EXPIRED)
        self.assertEqual(self._inventory(), (5, 0))

    def test_second_successful_payment_requires_refund(self):
        start_payment(order_id=self.order.pk, user=self.buyer, callback_url=CALLBACK)
        start_payment(order_id=self.order.pk, user=self.buyer, callback_url=CALLBACK)
        first, second = self.order.payments.order_by('id')

        self.assertEqual(
            process_callback(authority=first.gateway_token, status='OK').status,
            Payment.Status.SUCCESS,
        )
        self.assertEqual(
            process_callback(authority=second.gateway_token, status='OK').status,
            Payment.Status.REFUND_REQUIRED,
        )
        self.assertEqual(self._inventory(), (3, 0))

    def test_payment_cannot_start_after_deadline(self):
        Order.objects.filter(pk=self.order.pk).update(
            payment_expires_at=timezone.now() - timedelta(minutes=1)
        )

        response = self.client.post(reverse('orders:payment_start', args=[self.order.pk]))

        self.assertRedirects(
            response,
            reverse('orders:order_detail', args=[self.order.pk]),
            fetch_redirect_response=False,
        )
        self.assertFalse(self.order.payments.exists())

    def test_other_user_cannot_pay(self):
        self.client.force_login(make_user('09126666666'))

        response = self.client.post(reverse('orders:payment_start', args=[self.order.pk]))

        self.assertEqual(response.status_code, 404)

    def test_in_flight_payment_delays_expiry(self):
        start_payment(order_id=self.order.pk, user=self.buyer, callback_url=CALLBACK)
        payment = self.order.payments.get()
        Order.objects.filter(pk=self.order.pk).update(
            payment_expires_at=timezone.now() - timedelta(minutes=1)
        )

        self.assertEqual(release_expired_orders().released, 0)

        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=PAYMENT_GATEWAY_GRACE_MINUTES + 1)
        )
        self.assertEqual(release_expired_orders().released, 1)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.FAILED)


class GatewaySafetyTests(TestCase):

    @override_settings(DEBUG=False, PAYMENT_GATEWAY='fake')
    def test_fake_gateway_refuses_to_work_without_debug(self):
        with self.assertRaises(ImproperlyConfigured):
            get_gateway()

    @override_settings(DEBUG=False)
    def test_fake_gateway_page_is_hidden_without_debug(self):
        order = place_order(
            make_user('09127777777'),
            default_variant(make_product(make_seller(), stock_quantity=1)),
        )
        Payment.objects.create(
            order=order, amount=order.total_price, gateway='fake', gateway_token='FAKE1',
        )

        response = self.client.get(reverse('orders:fake_gateway', args=['FAKE1']))

        self.assertEqual(response.status_code, 404)

    @override_settings(DEBUG=False, PAYMENT_GATEWAY='fake')
    def test_deploy_check_flags_fake_gateway(self):
        ids = [message.id for message in payment_gateway_settings(None)]
        self.assertIn('orders.E001', ids)

    @override_settings(
        DEBUG=False, PAYMENT_GATEWAY='zarinpal', ZARINPAL_MERCHANT_ID='', ZARINPAL_SANDBOX=True,
    )
    def test_deploy_check_flags_missing_merchant_and_sandbox(self):
        ids = [message.id for message in payment_gateway_settings(None)]
        self.assertIn('orders.E002', ids)
        self.assertIn('orders.W001', ids)


class ZarinpalGatewayTests(TestCase):

    def setUp(self):
        self.order = place_order(
            make_user('09127777777'),
            default_variant(make_product(make_seller(), stock_quantity=3)),
        )
        self.payment = Payment.objects.create(
            order=self.order, amount=self.order.total_price, gateway='zarinpal',
        )
        self.gateway = ZarinpalGateway('merchant-id', sandbox=True)

    def test_start_sends_rials_and_builds_sandbox_url(self):
        calls = []

        def fake_post(url, payload, timeout=15):
            calls.append((url, payload))
            return {'data': {'code': 100, 'authority': 'A000123'}, 'errors': []}

        with patch('orders.gateways.post_json', fake_post):
            result = self.gateway.start(
                self.payment, callback_url='https://charsoo.test/cb', description='test',
            )

        url, payload = calls[0]
        self.assertEqual(url, 'https://sandbox.zarinpal.com/pg/v4/payment/request.json')
        self.assertEqual(payload['amount'], self.order.total_price * 10)
        self.assertEqual(result.redirect_url, 'https://sandbox.zarinpal.com/pg/StartPay/A000123')
        log = PaymentGatewayLog.objects.get()
        self.assertTrue(log.is_success)
        self.assertEqual(log.request_data['merchant_id'], '***')

    def test_verify_accepts_codes_100_and_101(self):
        for code in (100, 101):
            response = {'data': {'code': code, 'ref_id': 987, 'card_pan': '6037**1234'}, 'errors': []}
            with patch('orders.gateways.post_json', return_value=response):
                result = self.gateway.verify(self.payment, status='OK', authority='A1')
            self.assertTrue(result.success)
            self.assertEqual(result.ref_id, '987')

    def test_verify_with_nok_does_not_call_gateway(self):
        with patch('orders.gateways.post_json', side_effect=AssertionError('called')):
            result = self.gateway.verify(self.payment, status='NOK', authority='A1')

        self.assertFalse(result.success)

    def test_gateway_errors_are_logged_and_raised(self):
        response = {'data': [], 'errors': {'code': -9, 'message': 'validation error'}}

        with patch('orders.gateways.post_json', return_value=response):
            with self.assertRaises(GatewayError):
                self.gateway.start(self.payment, callback_url='https://x/cb', description='d')

        log = PaymentGatewayLog.objects.get()
        self.assertFalse(log.is_success)
        self.assertIn('-9', log.error)

    @override_settings(
        DEBUG=False, PAYMENT_GATEWAY='zarinpal', ZARINPAL_MERCHANT_ID='m', ZARINPAL_SANDBOX=True,
    )
    def test_full_flow_through_services(self):
        responses = iter([
            {'data': {'code': 100, 'authority': 'A000999'}, 'errors': []},
            {'data': {'code': 100, 'ref_id': 555, 'card_pan': ''}, 'errors': []},
        ])

        with patch('orders.gateways.post_json', side_effect=lambda *a, **k: next(responses)):
            url = start_payment(order_id=self.order.pk, user=self.order.user, callback_url=CALLBACK)
            payment = process_callback(authority='A000999', status='OK')

        self.assertEqual(url, 'https://sandbox.zarinpal.com/pg/StartPay/A000999')
        self.assertEqual(payment.status, Payment.Status.SUCCESS)
        self.assertEqual(payment.gateway_reference, '555')
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PAID)


# --------------------------------------------------
# گردش وضعیت سفارش فروشنده
# --------------------------------------------------

@FAKE_GATEWAY
class SellerOrderWorkflowTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.buyer = make_user('09127777777')
        self.variant = default_variant(make_product(self.seller, stock_quantity=5))
        self.order = place_order(self.buyer, self.variant, quantity=2)
        pay_order(self.order)
        self.seller_order = self.order.seller_orders.get()

    def _change(self, to_status, role=SELLER, actor=None, **extra):
        return change_seller_order_status(
            seller_order_id=self.seller_order.pk,
            to_status=to_status,
            actor=actor or (self.seller.user if role == SELLER else self.buyer),
            role=role,
            **extra,
        )

    def test_happy_path_until_shipping(self):
        self._change(SellerOrder.Status.ACCEPTED)
        self._change(SellerOrder.Status.PROCESSING)
        self._change(SellerOrder.Status.READY)
        seller_order = self._change(SellerOrder.Status.SHIPPED, tracking_code='IR123')

        # ارسال آخرین مرحله است؛ مرحله‌ی «تحویل» وجود ندارد
        self.assertEqual(seller_order.status, SellerOrder.Status.SHIPPED)
        self.assertEqual(seller_order.tracking_code, 'IR123')
        self.assertIsNotNone(seller_order.shipped_at)
        self.assertEqual(allowed_transitions(seller_order, SELLER), ())
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.COMPLETED)
        # پرداخت + چهار مرحله‌ی فروشنده
        self.assertEqual(seller_order.status_history.count(), 5)

    def test_stages_cannot_be_skipped(self):
        self._change(SellerOrder.Status.ACCEPTED)

        for skipped in (SellerOrder.Status.READY, SellerOrder.Status.SHIPPED):
            with self.assertRaises(ValidationError):
                self._change(skipped)

        self._change(SellerOrder.Status.PROCESSING)

        with self.assertRaises(ValidationError):
            self._change(SellerOrder.Status.SHIPPED)

    def test_invalid_transition_is_rejected(self):
        with self.assertRaises(ValidationError):
            self._change(SellerOrder.Status.SHIPPED)

    def test_buyer_cannot_change_status(self):
        with self.assertRaises(ValueError):
            self._change(SellerOrder.Status.ACCEPTED, role=BUYER)

    def test_other_seller_cannot_change_status(self):
        other = make_seller('09120000002')

        with self.assertRaises(SellerOrder.DoesNotExist):
            self._change(SellerOrder.Status.ACCEPTED, actor=other.user)

    def test_reject_requires_reason_and_returns_stock(self):
        with self.assertRaises(ValidationError):
            self._change(SellerOrder.Status.REJECTED)

        self._change(SellerOrder.Status.REJECTED, note='ظرفیت امروز تکمیل است')

        inventory = Inventory.objects.get(variant=self.variant)
        self.assertEqual((inventory.stock_quantity, inventory.reserved_quantity), (5, 0))
        self.assertTrue(InventoryMovement.objects.filter(movement_type='RETURN').exists())
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CANCELLED)

    def test_rejecting_preorder_frees_capacity(self):
        variant = default_variant(make_product(self.seller, 'کیک سفارشی', variant=dict(PREORDER_VARIANT)))
        order = place_order(make_user('09125555555'), variant, supply_type='PREORDER', quantity=2)
        pay_order(order)
        seller_order = order.seller_orders.get()

        change_seller_order_status(
            seller_order_id=seller_order.pk,
            to_status=SellerOrder.Status.REJECTED,
            actor=self.seller.user,
            role=SELLER,
            note='مواد اولیه تمام شده',
        )

        self.assertEqual(ProductionCapacity.objects.get(variant=variant).reserved_quantity, 0)
        self.assertEqual(
            ProductionReservation.objects.get().status,
            ProductionReservation.Status.RELEASED,
        )

    def test_unpaid_order_status_cannot_change(self):
        order = place_order(make_user('09125555555'), self.variant)

        with self.assertRaises(ValidationError):
            change_seller_order_status(
                seller_order_id=order.seller_orders.get().pk,
                to_status=SellerOrder.Status.ACCEPTED,
                actor=self.seller.user,
                role=SELLER,
            )


@FAKE_GATEWAY
class CustomerOrderPagesTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.buyer = make_user('09127777777')
        self.variant = default_variant(make_product(self.seller, stock_quantity=5))
        self.order = place_order(self.buyer, self.variant)
        self.client.force_login(self.buyer)

    def test_order_list_shows_only_own_orders(self):
        other_order = place_order(make_user('09126666666'), self.variant)

        response = self.client.get(reverse('orders:order_list'))

        ids = [order.pk for order in response.context['orders']]
        self.assertEqual(ids, [self.order.pk])
        self.assertNotIn(other_order.pk, ids)

    def test_order_detail_is_private(self):
        self.client.force_login(make_user('09126666666'))

        response = self.client.get(reverse('orders:order_detail', args=[self.order.pk]))

        self.assertEqual(response.status_code, 404)

    def test_order_detail_shows_pay_button_while_payable(self):
        response = self.client.get(reverse('orders:order_detail', args=[self.order.pk]))

        self.assertContains(response, reverse('orders:payment_start', args=[self.order.pk]))

    def test_shipped_order_has_no_delivery_button_and_is_payable(self):
        pay_order(self.order)
        seller_order = self.order.seller_orders.get()
        for status in (
            SellerOrder.Status.ACCEPTED,
            SellerOrder.Status.PROCESSING,
            SellerOrder.Status.READY,
            SellerOrder.Status.SHIPPED,
        ):
            change_seller_order_status(
                seller_order_id=seller_order.pk, to_status=status,
                actor=self.seller.user, role=SELLER,
            )

        response = self.client.get(reverse('orders:order_detail', args=[self.order.pk]))

        self.assertNotContains(response, 'confirm-delivery')
        self.assertNotContains(response, 'تحویل گرفتم')
        seller_order.refresh_from_db()
        self.assertEqual(seller_order.settlement_status, SellerOrder.SettlementStatus.SETTLEABLE)


# --------------------------------------------------
# مرحله ۳: بسته‌بندی هدیه در سفارش و اعلان‌ها
# --------------------------------------------------

from core.models import Notification
from orders.models import OrderItem, SellerOrderStatusHistory
from products.models import Product


class GiftPackagingOrderTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.buyer = make_user('09127777777')
        self.product = make_product(self.seller, stock_quantity=5)
        Product.objects.filter(pk=self.product.pk).update(
            supports_gift_packaging=True, gift_packaging_fee=20000,
        )
        self.variant = default_variant(self.product)
        self.shipping = make_shipping_method(self.seller, cost=30000)
        make_platform_setting(rate=10)
        self.address = make_address(self.buyer)

    def _order_with_gift(self, quantity=3):
        item = add_cart_item(self.buyer, self.variant, quantity=quantity)
        item.gift_packaging = True
        item.save(update_fields=['gift_packaging'])
        return create_order(self.buyer, self.address.pk, {self.seller.pk: self.shipping.pk})

    def test_gift_fee_is_snapshotted_and_added_to_totals(self):
        order = self._order_with_gift(quantity=3)

        item = OrderItem.objects.get(seller_order__order=order)
        self.assertTrue(item.gift_packaging)
        self.assertEqual(item.gift_packaging_fee, 20000)
        self.assertEqual(item.gift_packaging_total, 60000)
        self.assertEqual(item.total_price, 300000)
        self.assertEqual(item.line_total, 360000)

        seller_order = order.seller_orders.get()
        self.assertEqual(seller_order.total_price, 300000 + 60000 + 30000)
        self.assertEqual(order.total_price, 390000)
        # کمیسیون فقط از مبلغ کالاها
        self.assertEqual(seller_order.commission_amount, 30000)
        self.assertEqual(seller_order.gift_packaging_total, 60000)
        self.assertEqual(seller_order.items_subtotal, 300000)

    def test_gift_is_ignored_when_product_stopped_offering_it(self):
        Product.objects.filter(pk=self.product.pk).update(supports_gift_packaging=False)

        order = self._order_with_gift(quantity=1)

        item = OrderItem.objects.get(seller_order__order=order)
        self.assertFalse(item.gift_packaging)
        self.assertEqual(item.gift_packaging_total, 0)
        self.assertEqual(order.total_price, 100000 + 30000)


@FAKE_GATEWAY
class OrderNotificationTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.buyer = make_user('09127777777')
        self.variant = default_variant(make_product(self.seller, stock_quantity=5))
        self.order = place_order(self.buyer, self.variant)

    def _last(self, user):
        return Notification.objects.filter(user=user).latest('id')

    def test_payment_notifies_seller_and_buyer(self):
        pay_order(self.order)
        seller_order = self.order.seller_orders.get()

        seller_note = self._last(self.seller.user)
        self.assertEqual(seller_note.audience, Notification.Audience.SELLER)
        self.assertEqual(seller_note.link, reverse('seller_order_detail', args=[seller_order.pk]))

        buyer_note = self._last(self.buyer)
        self.assertEqual(buyer_note.audience, Notification.Audience.BUYER)
        self.assertIn(str(self.order.pk), buyer_note.title)

    def test_status_changes_notify_the_other_side(self):
        pay_order(self.order)
        seller_order = self.order.seller_orders.get()

        change_seller_order_status(
            seller_order_id=seller_order.pk, to_status=SellerOrder.Status.ACCEPTED,
            actor=self.seller.user, role=SELLER,
        )
        self.assertIn('پذیرفت', self._last(self.buyer).message)

        for status in (SellerOrder.Status.PROCESSING, SellerOrder.Status.READY):
            change_seller_order_status(
                seller_order_id=seller_order.pk, to_status=status,
                actor=self.seller.user, role=SELLER,
            )

        change_seller_order_status(
            seller_order_id=seller_order.pk, to_status=SellerOrder.Status.SHIPPED,
            actor=self.seller.user, role=SELLER, tracking_code='TR-123',
        )
        self.assertIn('TR-123', self._last(self.buyer).message)
        self.assertIn(f'از {seller_order.shop_name}', self._last(self.buyer).title)

    def test_expired_order_notifies_buyer_and_records_history(self):
        Order.objects.filter(pk=self.order.pk).update(
            payment_expires_at=timezone.now() - timedelta(minutes=1),
        )

        release_expired_orders()

        self.assertIn('مهلت پرداخت', self._last(self.buyer).title)
        seller_order = self.order.seller_orders.get()
        self.assertEqual(seller_order.status, SellerOrder.Status.CANCELLED)
        self.assertTrue(
            SellerOrderStatusHistory.objects.filter(
                seller_order=seller_order, to_status=SellerOrder.Status.CANCELLED,
            ).exists()
        )

    def test_late_payment_alerts_staff(self):
        staff = make_user('09120000099', is_staff=True)
        start_payment(order_id=self.order.pk, user=self.buyer, callback_url=CALLBACK)
        payment = self.order.payments.get()
        Order.objects.filter(pk=self.order.pk).update(
            payment_expires_at=timezone.now() - timedelta(minutes=1),
        )
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=PAYMENT_GATEWAY_GRACE_MINUTES + 1),
        )
        release_expired_orders()

        process_callback(authority=payment.gateway_token, status='OK')

        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.LATE_SUCCESS)
        self.assertIn('بازپرداخت', self._last(staff).title)
        self.assertIn('برگشت داده', self._last(self.buyer).title)
