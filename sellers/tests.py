from django.forms.models import model_to_dict
from django.test import TestCase
from django.urls import reverse

from core.testing import (
    default_variant,
    make_category,
    make_product,
    make_seller,
    make_user,
    place_order,
)
from products.models import Inventory, Product
from sellers.admin import SellerProfileAdminForm
from sellers.models import SellerProfile


class SellerApprovalTests(TestCase):

    def test_approved_at_is_set_on_approval(self):
        seller = make_seller(status=SellerProfile.Status.PENDING)
        self.assertIsNone(seller.approved_at)

        seller.status = SellerProfile.Status.APPROVED
        seller.save(update_fields=['status'])
        seller.refresh_from_db()

        self.assertIsNotNone(seller.approved_at)

    def test_approved_at_is_cleared_when_back_to_pending(self):
        seller = make_seller()
        self.assertIsNotNone(seller.approved_at)

        seller.status = SellerProfile.Status.PENDING
        seller.save()
        seller.refresh_from_db()

        self.assertIsNone(seller.approved_at)

    def _admin_form(self, seller, **changes):
        data = model_to_dict(seller, exclude=['sample_photo'])
        data.update(changes)
        return SellerProfileAdminForm(data=data, instance=seller)

    def test_admin_rejection_requires_reason(self):
        seller = make_seller(status=SellerProfile.Status.PENDING)

        form = self._admin_form(seller, status='REJECTED', rejection_reason='  ')

        self.assertFalse(form.is_valid())
        self.assertIn('rejection_reason', form.errors)

    def test_admin_rejection_with_reason_is_valid(self):
        seller = make_seller(status=SellerProfile.Status.PENDING)

        form = self._admin_form(
            seller, status='REJECTED', rejection_reason='عکس نمونه واضح نیست.'
        )

        self.assertTrue(form.is_valid(), form.errors)


class SellerProductViewTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.client.force_login(self.seller.user)
        self.category = make_category()

    def _product_data(self, **changes):
        data = {
            'title': 'نان سنتی',
            'category': self.category.pk,
            'description': '',
            'unit': 'PIECE',
            'has_stock': 'on',
            'stock_price': '۱۰۰۰۰',
            'stock_quantity': '3',
        }
        data.update(changes)
        return data

    def test_create_product_with_empty_description(self):
        response = self.client.post(
            reverse('seller_product_create'), self._product_data()
        )

        self.assertRedirects(
            response, reverse('seller_products'), fetch_redirect_response=False
        )
        product = Product.objects.get(title='نان سنتی')
        self.assertEqual(product.description, '')
        self.assertEqual(product.status, Product.Status.PENDING)
        self.assertEqual(
            Inventory.objects.get(variant__product=product).stock_quantity, 3
        )

    def test_preorder_max_without_min_defaults_min_to_one(self):
        data = self._product_data(
            has_stock='',
            stock_price='',
            stock_quantity='',
            accepts_preorders='on',
            preorder_pricing_type='FIXED',
            preorder_price='50000',
            preparation_days='2',
            daily_preorder_capacity='3',
            preorder_max_qty='4',
        )
        del data['has_stock']

        response = self.client.post(reverse('seller_product_create'), data)

        self.assertRedirects(
            response, reverse('seller_products'), fetch_redirect_response=False
        )
        variant = default_variant(Product.objects.get(title='نان سنتی'))
        self.assertEqual((variant.preorder_min_qty, variant.preorder_max_qty), (1, 4))

    def test_service_error_is_shown_on_main_form(self):
        product = make_product(self.seller, stock_quantity=5)
        Inventory.objects.filter(variant__product=product).update(
            reserved_quantity=3
        )

        response = self.client.post(
            reverse('seller_product_edit', args=[product.pk]),
            self._product_data(
                title=product.title,
                description='متن',
                stock_price='100000',
                stock_quantity='1',
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            'موجودی جدید نمی‌تواند کمتر از موجودی رزروشده باشد.',
            response.context['form'].non_field_errors(),
        )

    def test_product_list_shows_variant_price(self):
        make_product(
            self.seller,
            variant={'has_stock': True, 'stock_price': 123456},
            stock_quantity=1,
        )

        response = self.client.get(reverse('seller_products'))

        self.assertContains(response, '123,456')


class SellerProductDeleteTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.client.force_login(self.seller.user)
        self.product = make_product(self.seller, stock_quantity=5)

    def test_delete_is_blocked_while_product_has_open_order(self):
        place_order(make_user('09129999999'), default_variant(self.product))

        self.client.post(reverse('seller_product_delete', args=[self.product.pk]))

        self.product.refresh_from_db()
        self.assertFalse(self.product.is_deleted)

    def test_delete_without_open_orders_sets_deleted_at(self):
        response = self.client.post(
            reverse('seller_product_delete', args=[self.product.pk])
        )

        self.assertRedirects(
            response, reverse('seller_products'), fetch_redirect_response=False
        )
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_deleted)
        self.assertIsNotNone(self.product.deleted_at)

    def test_seller_cannot_delete_other_sellers_product(self):
        other = make_seller('09120000002')
        self.client.force_login(other.user)

        response = self.client.post(
            reverse('seller_product_delete', args=[self.product.pk])
        )

        self.assertEqual(response.status_code, 404)
        self.product.refresh_from_db()
        self.assertFalse(self.product.is_deleted)


# --------------------------------------------------
# سفارش‌ها و تنظیمات فروشگاه در پنل
# --------------------------------------------------

from django.contrib.messages import get_messages
from django.test import override_settings

from core.testing import make_shipping_method, pay_order
from orders.models import SellerOrder
from sellers.models import ShippingMethod


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class SellerOrdersPanelTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.variant = default_variant(make_product(self.seller, stock_quantity=10))
        self.paid_order = place_order(make_user('09121111111'), self.variant, quantity=2)
        pay_order(self.paid_order)
        self.unpaid_order = place_order(make_user('09122222222'), self.variant)
        self.paid_seller_order = self.paid_order.seller_orders.get()
        self.client.force_login(self.seller.user)

    def test_list_shows_only_paid_orders(self):
        response = self.client.get(reverse('seller_orders'))

        ids = [seller_order.order_id for seller_order in response.context['orders']]
        self.assertEqual(ids, [self.paid_order.pk])

    def test_new_filter(self):
        response = self.client.get(reverse('seller_orders'), {'status': 'new'})

        self.assertEqual(len(response.context['orders']), 1)
        self.assertEqual(response.context['new_orders_count'], 1)

    def test_detail_is_hidden_for_unpaid_and_other_sellers_orders(self):
        unpaid = self.unpaid_order.seller_orders.get()
        self.assertEqual(
            self.client.get(reverse('seller_order_detail', args=[unpaid.pk])).status_code, 404
        )

        self.client.force_login(make_seller('09120000002').user)
        self.assertEqual(
            self.client.get(
                reverse('seller_order_detail', args=[self.paid_seller_order.pk])
            ).status_code,
            404,
        )

    def test_detail_shows_customer_and_actions(self):
        response = self.client.get(
            reverse('seller_order_detail', args=[self.paid_seller_order.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '09121111111')
        self.assertEqual(
            [status for status, _ in response.context['actions']],
            [SellerOrder.Status.ACCEPTED, SellerOrder.Status.REJECTED],
        )

    def test_transition_view_changes_status(self):
        url = reverse('seller_order_transition', args=[self.paid_seller_order.pk])

        response = self.client.post(url, {'to_status': 'ACCEPTED'})

        self.assertRedirects(
            response,
            reverse('seller_order_detail', args=[self.paid_seller_order.pk]),
            fetch_redirect_response=False,
        )
        self.paid_seller_order.refresh_from_db()
        self.assertEqual(self.paid_seller_order.status, SellerOrder.Status.ACCEPTED)

    def test_reject_without_reason_shows_error(self):
        url = reverse('seller_order_transition', args=[self.paid_seller_order.pk])

        response = self.client.post(url, {'to_status': 'REJECTED', 'note': ' '})

        self.paid_seller_order.refresh_from_db()
        self.assertEqual(self.paid_seller_order.status, SellerOrder.Status.PENDING)
        errors = [str(m) for m in get_messages(response.wsgi_request) if m.level_tag == 'error']
        self.assertEqual(errors, ['دلیل رد سفارش را بنویسید.'])

    def test_dashboard_counts_new_orders_and_sales(self):
        response = self.client.get(reverse('seller_dashboard'))

        self.assertEqual(response.context['new_orders_count'], 1)
        self.assertEqual(response.context['total_sales'], 2 * 100000)


class SellerShopSettingsTests(TestCase):

    def setUp(self):
        self.seller = make_seller(accepting=False)
        self.client.force_login(self.seller.user)

    def _accepting(self):
        self.seller.refresh_from_db()
        return self.seller.is_accepting_orders

    def test_profile_page_renders(self):
        response = self.client.get(reverse('seller_profile'))
        self.assertEqual(response.status_code, 200)

    def test_cannot_accept_orders_without_shipping_method(self):
        self.client.post(reverse('seller_toggle_accepting'), {'accepting': '1'})
        self.assertFalse(self._accepting())

    def test_add_method_then_accept_orders(self):
        response = self.client.post(reverse('seller_shipping_create'), {
            'name': 'پیک درون‌شهری', 'cost': '۲۵,۰۰۰', 'description': '',
        })
        self.assertRedirects(response, reverse('seller_profile'), fetch_redirect_response=False)
        method = ShippingMethod.objects.get(seller=self.seller)
        self.assertEqual(method.cost, 25000)

        self.client.post(reverse('seller_toggle_accepting'), {'accepting': '1'})
        self.assertTrue(self._accepting())

    def test_duplicate_method_name_is_rejected(self):
        make_shipping_method(self.seller)

        response = self.client.post(reverse('seller_shipping_create'), {
            'name': 'پیک', 'cost': '1000',
        })

        self.assertEqual(response.status_code, 200)
        self.assertIn('name', response.context['form'].errors)
        self.assertEqual(ShippingMethod.objects.filter(seller=self.seller).count(), 1)

    def test_deactivating_last_method_stops_accepting_orders(self):
        method = make_shipping_method(self.seller)
        SellerProfile.objects.filter(pk=self.seller.pk).update(is_accepting_orders=True)

        self.client.post(reverse('seller_shipping_toggle', args=[method.pk]))

        method.refresh_from_db()
        self.assertFalse(method.is_active)
        self.assertFalse(self._accepting())

    def test_update_method(self):
        method = make_shipping_method(self.seller)

        self.client.post(reverse('seller_shipping_update', args=[method.pk]), {
            'name': 'پست پیشتاز', 'cost': '45000', 'description': '۳ تا ۵ روز',
        })

        method.refresh_from_db()
        self.assertEqual((method.name, method.cost), ('پست پیشتاز', 45000))

    def test_cannot_change_other_sellers_method(self):
        other_method = make_shipping_method(make_seller('09120000002'))

        response = self.client.post(reverse('seller_shipping_toggle', args=[other_method.pk]))

        self.assertEqual(response.status_code, 404)
