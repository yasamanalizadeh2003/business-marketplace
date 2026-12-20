import datetime
import shutil
import tempfile
from datetime import timedelta
from io import BytesIO, StringIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.jalali import format_date
from core.models import Notification
from core.testing import (
    default_variant,
    make_address,
    make_platform_setting,
    make_product,
    make_seller,
    make_shipping_method,
    make_user,
    pay_order,
)
from custom_orders.models import CustomOrderImage, CustomOrderRequest
from custom_orders.services import (
    accept_request,
    custom_order_options,
    expire_pending_requests,
    submit_request,
)
from orders.models import Order, OrderItem, ProductionReservation, SellerOrder
from orders.services import release_expired_orders
from products.models import ProductionCapacity
from sellers.models import SellerProfile

S = CustomOrderRequest.Status

NEGOTIABLE = {
    'accepts_preorders': True,
    'preorder_pricing_type': 'NEGOTIABLE',
    'preparation_days': 2,
    'daily_preorder_capacity': 3,
}

FIXED = {
    'accepts_preorders': True,
    'preorder_pricing_type': 'FIXED',
    'preorder_price': 400000,
    'preparation_days': 1,
    'daily_preorder_capacity': 5,
}

DESCRIPTION = 'کیک دو طبقه با تم گل‌های بهاری و نوشته تولدت مبارک'


def png_file(name='sample.png'):
    from PIL import Image

    buffer = BytesIO()
    Image.new('RGB', (3, 3), (120, 20, 40)).save(buffer, format='PNG')
    return SimpleUploadedFile(name, buffer.getvalue(), content_type='image/png')


class CustomOrderBase(TestCase):

    def setUp(self):
        self.private = tempfile.mkdtemp()
        self.override = override_settings(PRIVATE_MEDIA_ROOT=self.private)
        self.override.enable()

        make_platform_setting(rate=10)
        self.seller = make_seller()
        self.shipping = make_shipping_method(self.seller, cost=30000)
        self.product = make_product(self.seller, 'کیک تولد سفارشی', variant=NEGOTIABLE)
        self.variant = default_variant(self.product)
        self.buyer = make_user('09127777777')
        self.address = make_address(self.buyer)
        self.today = timezone.localdate()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.private, ignore_errors=True)

    def _submit(self, quantity=2, days=3, product=None, buyer=None, **extra):
        buyer = buyer or self.buyer
        address = extra.pop('address', None) or (
            self.address if buyer == self.buyer else make_address(buyer)
        )
        return submit_request(
            buyer=buyer,
            product_id=(product or self.product).pk,
            quantity=quantity,
            requested_delivery_date=self.today + timedelta(days=days),
            description=extra.pop('description', DESCRIPTION),
            address_id=address.pk,
            shipping_method_id=self.shipping.pk,
            **extra,
        )

    def _accept(self, request_obj, price=250000, days=3):
        return accept_request(
            request_id=request_obj.pk,
            seller=self.seller,
            actor=self.seller.user,
            confirmed_delivery_date=self.today + timedelta(days=days),
            unit_price=price,
        )


class OptionsTests(CustomOrderBase):

    def test_negotiable_product_offers_custom_orders(self):
        options = custom_order_options(self.product)

        self.assertTrue(options.available)
        self.assertIsNone(options.unit_price)
        self.assertEqual(options.min_date, self.today + timedelta(days=2))

    def test_fixed_price_needs_seller_opt_in(self):
        fixed = make_product(self.seller, 'شیرینی', variant=FIXED)
        self.assertIsNone(custom_order_options(fixed))

        SellerProfile.objects.filter(pk=self.seller.pk).update(accepts_custom_orders=True)
        fixed.refresh_from_db()

        self.assertEqual(custom_order_options(fixed).unit_price, 400000)

    def test_stock_only_product_has_no_custom_orders(self):
        self.assertIsNone(custom_order_options(make_product(self.seller, 'نان', stock_quantity=2)))

    def test_seller_not_accepting_orders(self):
        SellerProfile.objects.filter(pk=self.seller.pk).update(is_accepting_orders=False)
        self.product.refresh_from_db()

        options = custom_order_options(self.product)

        self.assertFalse(options.available)
        self.assertIn('سفارش نمی‌پذیرد', options.reason)

    def test_full_days_are_disabled(self):
        day = self.today + timedelta(days=4)
        ProductionCapacity.objects.create(variant=self.variant, date=day, reserved_quantity=3)

        choices = {c['value']: c for c in custom_order_options(self.product).date_choices()}

        self.assertTrue(choices[day.isoformat()]['disabled'])
        self.assertFalse(choices[(day + timedelta(days=1)).isoformat()]['disabled'])


class SubmitRequestTests(CustomOrderBase):

    def _post(self, **changes):
        data = {
            'quantity': '2',
            'requested_delivery_date': (self.today + timedelta(days=3)).isoformat(),
            'description': DESCRIPTION,
            'address': self.address.pk,
            'shipping_method': self.shipping.pk,
        }
        data.update(changes)
        return self.client.post(reverse('custom_orders:create', args=[self.product.pk]), data)

    def test_form_requires_login(self):
        response = self.client.get(reverse('custom_orders:create', args=[self.product.pk]))

        self.assertEqual(response.status_code, 302)

    def test_buyer_submits_request(self):
        self.client.force_login(self.buyer)

        response = self._post(quantity='۲')

        request_obj = CustomOrderRequest.objects.get()
        self.assertRedirects(response, request_obj.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(request_obj.status, S.PENDING)
        self.assertEqual(request_obj.quantity, 2)
        self.assertEqual(request_obj.shipping_cost, 30000)
        self.assertEqual(request_obj.city_name, self.address.city.name)
        self.assertEqual(request_obj.status_history.get().to_status, S.PENDING)
        self.assertTrue(
            Notification.objects.filter(user=self.seller.user, title__contains='درخواست سفارش اختصاصی').exists()
        )
        # درخواست ظرفیت رزرو نمی‌کند
        self.assertFalse(ProductionCapacity.objects.exists())

    def test_invalid_inputs_are_rejected(self):
        self.client.force_login(self.buyer)

        cases = [
            {'requested_delivery_date': (self.today + timedelta(days=1)).isoformat()},
            {'quantity': '0'},
            {'description': 'کوتاه'},
        ]

        for case in cases:
            with self.subTest(case=case):
                response = self._post(**case)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context['form'].errors)

        self.assertFalse(CustomOrderRequest.objects.exists())

    def test_full_day_is_rejected(self):
        day = self.today + timedelta(days=3)
        ProductionCapacity.objects.create(variant=self.variant, date=day, reserved_quantity=2)
        self.client.force_login(self.buyer)

        response = self._post(quantity='2')

        self.assertIn('requested_delivery_date', response.context['form'].errors)

    def test_seller_cannot_order_from_own_shop(self):
        self.client.force_login(self.seller.user)
        own_address = make_address(self.seller.user)

        response = self._post(address=own_address.pk)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(CustomOrderRequest.objects.exists())

    def test_open_request_limit(self):
        for _ in range(3):
            self._submit(quantity=1)

        with self.assertRaisesMessage(Exception, 'چند درخواست باز دارید'):
            self._submit(quantity=1)

    def test_private_images(self):
        self.client.force_login(self.buyer)
        self._post(images=[png_file()])

        image = CustomOrderImage.objects.get()
        url = reverse('custom_orders:image', args=[image.pk])
        self.assertTrue(image.image.path.startswith(self.private))

        self.assertEqual(self.client.get(url).status_code, 200)

        self.client.force_login(self.seller.user)
        self.assertEqual(self.client.get(url).status_code, 200)

        self.client.force_login(make_user('09121212121'))
        self.assertEqual(self.client.get(url).status_code, 404)

        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)


class SellerResponseTests(CustomOrderBase):

    def setUp(self):
        super().setUp()
        self.request_obj = self._submit(quantity=2, days=3)
        self.client.force_login(self.seller.user)

    def _accept_post(self, **changes):
        data = {
            'confirmed_delivery_date': (self.today + timedelta(days=4)).isoformat(),
            'unit_price': '۲۵۰,۰۰۰',
            'seller_note': 'طرح نهایی را قبل از پخت می‌فرستم.',
        }
        data.update(changes)
        return self.client.post(reverse('custom_orders:seller_accept', args=[self.request_obj.pk]), data)

    def test_seller_sees_request(self):
        response = self.client.get(reverse('custom_orders:seller_list'))
        self.assertContains(response, 'کیک تولد سفارشی')

        response = self.client.get(self.request_obj.get_seller_url())
        self.assertTrue(response.context['can_respond'])

    def test_negotiable_accept_needs_price(self):
        response = self._accept_post(unit_price='')

        self.assertIn('unit_price', response.context['accept_form'].errors)
        self.request_obj.refresh_from_db()
        self.assertEqual(self.request_obj.status, S.PENDING)

    def test_accept_creates_payable_order_and_reserves_capacity(self):
        response = self._accept_post()

        self.assertRedirects(response, self.request_obj.get_seller_url(), fetch_redirect_response=False)
        self.request_obj.refresh_from_db()
        order = self.request_obj.order

        self.assertEqual(self.request_obj.status, S.ACCEPTED)
        self.assertEqual(self.request_obj.unit_price, 250000)
        self.assertEqual(order.status, Order.Status.PENDING_PAYMENT)
        self.assertEqual(order.total_price, 2 * 250000 + 30000)
        self.assertAlmostEqual(
            (order.payment_expires_at - timezone.now()).total_seconds(), 24 * 3600, delta=60,
        )

        seller_order = order.seller_orders.get()
        self.assertEqual(seller_order.status, SellerOrder.Status.PENDING_PAYMENT)
        self.assertEqual(seller_order.commission_amount, 50000)

        item = OrderItem.objects.get(seller_order=seller_order)
        self.assertEqual(item.supply_type, OrderItem.SupplyType.CUSTOM)
        self.assertEqual((item.quantity, item.unit_price), (2, 250000))

        capacity = ProductionCapacity.objects.get(date=self.today + timedelta(days=4))
        self.assertEqual(capacity.reserved_quantity, 2)
        self.assertTrue(
            Notification.objects.filter(user=self.buyer, title__contains='پذیرفته شد').exists()
        )

    def test_fixed_price_cannot_be_changed_by_seller(self):
        SellerProfile.objects.filter(pk=self.seller.pk).update(accepts_custom_orders=True)
        fixed = make_product(self.seller, 'شیرینی خامه‌ای', variant=FIXED)
        request_obj = self._submit(quantity=1, days=2, product=fixed)

        accepted = accept_request(
            request_id=request_obj.pk,
            seller=self.seller,
            actor=self.seller.user,
            confirmed_delivery_date=self.today + timedelta(days=2),
            unit_price=1,
        )

        self.assertEqual(accepted.unit_price, 400000)
        self.assertEqual(accepted.order.total_price, 400000 + 30000)

    def test_capacity_is_checked_again_on_accept(self):
        day = self.today + timedelta(days=4)
        ProductionCapacity.objects.create(variant=self.variant, date=day, reserved_quantity=2)

        response = self._accept_post(confirmed_delivery_date=day.isoformat())

        self.assertIn('confirmed_delivery_date', response.context['accept_form'].errors)
        self.assertFalse(Order.objects.exists())

    def test_reject_with_reason(self):
        response = self.client.post(
            reverse('custom_orders:seller_reject', args=[self.request_obj.pk]),
            {'reason_choice': 'other', 'reason_text': ''},
        )
        self.assertIn('reason_text', response.context['reject_form'].errors)

        self.client.post(
            reverse('custom_orders:seller_reject', args=[self.request_obj.pk]),
            {'reason_choice': 'طرح یا درخواست قابل اجرا نیست.', 'reason_text': 'ابعاد خیلی بزرگ است'},
        )

        self.request_obj.refresh_from_db()
        self.assertEqual(self.request_obj.status, S.REJECTED)
        self.assertIn('ابعاد خیلی بزرگ است', self.request_obj.rejection_reason)
        self.assertTrue(Notification.objects.filter(user=self.buyer, title__contains='رد شد').exists())

    def test_other_seller_cannot_see_request(self):
        self.client.force_login(make_seller('09120000002').user)

        response = self.client.get(self.request_obj.get_seller_url())

        self.assertEqual(response.status_code, 404)

    def test_cannot_accept_after_deadline(self):
        CustomOrderRequest.objects.filter(pk=self.request_obj.pk).update(
            seller_deadline=timezone.now() - timedelta(minutes=1),
        )

        response = self._accept_post()

        self.assertTrue(response.context['accept_form'].non_field_errors())
        self.assertFalse(Order.objects.exists())


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class PaymentAndCancelTests(CustomOrderBase):

    def setUp(self):
        super().setUp()
        self.request_obj = self._accept(self._submit(quantity=2, days=3))
        self.order = self.request_obj.order
        self.capacity = ProductionCapacity.objects.get()

    def test_payment_converts_request_and_starts_accepted(self):
        pay_order(self.order)

        self.request_obj.refresh_from_db()
        seller_order = self.order.seller_orders.get()

        self.assertEqual(self.request_obj.status, S.CONVERTED)
        self.assertEqual(seller_order.status, SellerOrder.Status.ACCEPTED)
        self.assertEqual(
            ProductionReservation.objects.get().status, ProductionReservation.Status.CONSUMED,
        )
        self.assertTrue(
            Notification.objects.filter(user=self.seller.user, title__contains='پرداخت شد').exists()
        )

        # بعد از پرداخت، لغو ممکن نیست
        self.client.force_login(self.buyer)
        self.client.post(reverse('custom_orders:cancel', args=[self.request_obj.pk]))
        self.request_obj.refresh_from_db()
        self.assertEqual(self.request_obj.status, S.CONVERTED)

    def test_buyer_declines_price_and_capacity_is_released(self):
        self.client.force_login(self.buyer)

        self.client.post(reverse('custom_orders:cancel', args=[self.request_obj.pk]))

        self.request_obj.refresh_from_db()
        self.order.refresh_from_db()
        self.capacity.refresh_from_db()

        self.assertEqual(self.request_obj.status, S.CANCELLED)
        self.assertEqual(self.order.status, Order.Status.CANCELLED)
        self.assertEqual(self.order.seller_orders.get().status, SellerOrder.Status.CANCELLED)
        self.assertEqual(self.capacity.reserved_quantity, 0)
        self.assertTrue(
            Notification.objects.filter(user=self.seller.user, title__contains='لغو کرد').exists()
        )

    def test_unpaid_order_expires_after_deadline(self):
        Order.objects.filter(pk=self.order.pk).update(
            payment_expires_at=timezone.now() - timedelta(minutes=1),
        )

        result = release_expired_orders()

        self.assertEqual(result.released, 1)
        self.request_obj.refresh_from_db()
        self.capacity.refresh_from_db()
        self.assertEqual(self.request_obj.status, S.EXPIRED)
        self.assertEqual(self.capacity.reserved_quantity, 0)
        self.assertTrue(
            Notification.objects.filter(user=self.seller.user, title__contains='پرداخت نشد').exists()
        )

    def test_order_page_links_back_to_request(self):
        self.client.force_login(self.buyer)

        response = self.client.get(reverse('orders:order_detail', args=[self.order.pk]))

        self.assertContains(response, self.request_obj.get_absolute_url())


class PendingExpiryTests(CustomOrderBase):

    def test_unanswered_request_expires_and_notifies_both(self):
        request_obj = self._submit()
        CustomOrderRequest.objects.filter(pk=request_obj.pk).update(
            seller_deadline=timezone.now() - timedelta(minutes=1),
        )

        call_command('release_expired_orders', stdout=StringIO())

        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, S.EXPIRED)
        self.assertTrue(Notification.objects.filter(user=self.buyer, title__contains='بی‌پاسخ').exists())
        self.assertTrue(
            Notification.objects.filter(user=self.seller.user, title__contains='مهلت پاسخ').exists()
        )
        self.assertEqual(expire_pending_requests(), 0)

    def test_buyer_can_cancel_pending_request(self):
        request_obj = self._submit()
        self.client.force_login(self.buyer)

        self.client.post(reverse('custom_orders:cancel', args=[request_obj.pk]))

        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, S.CANCELLED)


class ProductPageTests(CustomOrderBase):

    def test_negotiable_product_page_links_to_request_form(self):
        url = reverse('custom_orders:create', args=[self.product.pk])

        anonymous = self.client.get(self.product.get_absolute_url())
        self.assertContains(anonymous, f'?next={url}')

        self.client.force_login(self.buyer)
        member = self.client.get(self.product.get_absolute_url())
        self.assertContains(member, f'href="{url}"')

    def test_buyer_lists_requests(self):
        self._submit()
        self.client.force_login(self.buyer)

        response = self.client.get(reverse('custom_orders:list'))

        self.assertContains(response, 'کیک تولد سفارشی')


class JalaliTests(TestCase):

    def test_known_dates(self):
        self.assertEqual(format_date(datetime.date(2026, 12, 20)), '۲۹ آذر ۱۴۰۵')
        self.assertEqual(format_date(datetime.date(2025, 3, 21), short=True), '۱۴۰۴/۰۱/۰۱')
        self.assertEqual(format_date(datetime.date(2026, 12, 26), weekday=True), 'شنبه ۵ دی ۱۴۰۵')
