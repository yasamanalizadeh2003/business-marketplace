from django.forms.models import model_to_dict
from django.test import TestCase
from django.urls import reverse

from core.testing import (
    default_variant,
    make_category,
    make_png,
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


# --------------------------------------------------
# مرحله ۳: تاریخچه وضعیت، صفحه فروشگاه، ویرایش اطلاعات، غیرفعال‌سازی
# --------------------------------------------------

import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile

from core.models import Notification
from core.testing import make_city
from products.models import ProductStatusHistory
from products.services import update_product
from sellers.models import SellerStatusHistory


def tiny_png():
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new('RGB', (2, 2), (200, 30, 40)).save(buffer, format='PNG')
    return SimpleUploadedFile('photo.png', buffer.getvalue(), content_type='image/png')


class SellerStatusHistoryTests(TestCase):

    def test_creation_and_changes_are_recorded(self):
        admin = make_user('09120000099', is_staff=True)
        seller = make_seller(status=SellerProfile.Status.PENDING)

        seller.status = SellerProfile.Status.REJECTED
        seller.rejection_reason = 'مدارک ناقص است.'
        seller._changed_by = admin
        seller.save()

        history = list(
            SellerStatusHistory.objects.filter(seller=seller)
            .values_list('from_status', 'to_status', 'changed_by', 'reason')
        )
        self.assertEqual(history, [
            ('', 'PENDING', None, ''),
            ('PENDING', 'REJECTED', admin.pk, 'مدارک ناقص است.'),
        ])

    def test_reapplying_after_rejection_is_recorded(self):
        seller = make_seller(status=SellerProfile.Status.REJECTED)
        SellerProfile.objects.filter(pk=seller.pk).update(rejection_reason='دلیل')
        self.client.force_login(seller.user)

        self.client.post(reverse('seller_signup'), {
            'shop_name': seller.shop_name,
            'national_code': seller.national_code,
            'description': 'اصلاح شد',
            'city': seller.city_id,
            'address': '',
            'accept_agreement': 'on',
            'sample_photo': make_png(),
        })

        last = SellerStatusHistory.objects.filter(seller=seller).latest('id')
        self.assertEqual((last.from_status, last.to_status), ('REJECTED', 'PENDING'))

    def test_other_field_updates_do_not_add_history(self):
        seller = make_seller()
        count = SellerStatusHistory.objects.count()

        seller.is_accepting_orders = False
        seller.save(update_fields=['is_accepting_orders'])
        SellerProfile.objects.get(pk=seller.pk).save()

        self.assertEqual(SellerStatusHistory.objects.count(), count)


class ShopPageTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        make_shipping_method(self.seller)
        self.visible = make_product(self.seller, 'مربای انجیر', stock_quantity=3)
        self.pending = make_product(
            self.seller, 'ترشی پیاز', status=Product.Status.PENDING, stock_quantity=3,
        )

    def test_shop_page_lists_only_visible_products(self):
        response = self.client.get(self.seller.get_absolute_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.seller.shop_name)
        self.assertContains(response, 'مربای انجیر')
        self.assertNotContains(response, 'ترشی پیاز')
        self.assertEqual(response.context['total_products'], 1)

    def test_search_inside_shop(self):
        make_product(self.seller, 'کیک گردویی', stock_quantity=1)

        response = self.client.get(self.seller.get_absolute_url(), {'q': 'کیک'})

        self.assertContains(response, 'کیک گردویی')
        self.assertNotContains(response, 'مربای انجیر')

    def test_unapproved_or_deleted_shop_is_not_public(self):
        pending = make_seller('09120000002', status=SellerProfile.Status.PENDING)
        deleted = make_seller('09120000003')
        SellerProfile.objects.filter(pk=deleted.pk).update(is_deleted=True)

        self.assertEqual(self.client.get(pending.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(deleted.get_absolute_url()).status_code, 404)

    def test_home_and_product_pages_link_to_shop(self):
        home = self.client.get(reverse('home'))
        detail = self.client.get(self.visible.get_absolute_url())

        self.assertContains(home, f'href="{self.seller.get_absolute_url()}"')
        self.assertContains(detail, f'href="{self.seller.get_absolute_url()}"')


class SellerShopEditTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.client.force_login(self.seller.user)

    def test_seller_updates_description_city_and_address(self):
        city = make_city('شیراز')

        response = self.client.post(reverse('seller_shop_update'), {
            'description': '  شیرینی‌های محلی  ',
            'city': city.pk,
            'address': 'خیابان زند',
            'shop_name': 'نام دیگر',
        })

        self.assertRedirects(response, reverse('seller_profile'), fetch_redirect_response=False)
        self.seller.refresh_from_db()
        self.assertEqual(self.seller.description, 'شیرینی‌های محلی')
        self.assertEqual(self.seller.city, city)
        self.assertEqual(self.seller.address, 'خیابان زند')
        self.assertNotEqual(self.seller.shop_name, 'نام دیگر')

    def test_city_is_required(self):
        response = self.client.post(reverse('seller_shop_update'), {
            'description': '', 'city': '', 'address': '',
        })

        self.assertEqual(response.status_code, 200)
        self.assertIn('city', response.context['shop_form'].errors)


class SellerDeactivateTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.client.force_login(self.seller.user)

    def _status(self):
        self.seller.refresh_from_db()
        return self.seller.status

    def test_wrong_confirmation_does_nothing(self):
        self.client.post(reverse('seller_deactivate'), {'confirm': 'اشتباه'})

        self.assertEqual(self._status(), SellerProfile.Status.APPROVED)

    def test_blocked_while_orders_are_open(self):
        variant = default_variant(make_product(self.seller, stock_quantity=2))
        place_order(make_user('09129999999'), variant)

        self.client.post(reverse('seller_deactivate'), {'confirm': self.seller.shop_name})

        self.assertEqual(self._status(), SellerProfile.Status.APPROVED)

    def test_deactivation_hides_shop_and_closes_panel(self):
        product = make_product(self.seller, stock_quantity=2)

        response = self.client.post(
            reverse('seller_deactivate'), {'confirm': self.seller.shop_name},
        )

        self.assertRedirects(response, reverse('seller_status'), fetch_redirect_response=False)
        self.assertEqual(self._status(), SellerProfile.Status.DEACTIVATED)
        self.assertFalse(self.seller.is_accepting_orders)

        last = SellerStatusHistory.objects.filter(seller=self.seller).latest('id')
        self.assertEqual(last.changed_by, self.seller.user)
        # خودش غیرفعال کرده؛ اعلان «غیرفعال شد» برایش فرستاده نمی‌شود.
        self.assertFalse(
            Notification.objects.filter(user=self.seller.user, title__contains='غیرفعال').exists()
        )

        self.assertRedirects(
            self.client.get(reverse('seller_dashboard')),
            reverse('seller_status'),
            fetch_redirect_response=False,
        )
        self.assertEqual(self.client.get(product.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(self.seller.get_absolute_url()).status_code, 404)


class SellerProductToggleTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.client.force_login(self.seller.user)
        self.product = make_product(self.seller, stock_quantity=2)

    def _toggle(self, active, product=None):
        return self.client.post(
            reverse('seller_product_toggle', args=[(product or self.product).pk]),
            {'active': '1' if active else '0'},
        )

    def _status(self):
        self.product.refresh_from_db()
        return self.product.status

    def test_seller_can_deactivate_and_reactivate(self):
        self._toggle(False)
        self.assertEqual(self._status(), Product.Status.INACTIVE)
        self.assertEqual(self.client.get(self.product.get_absolute_url()).status_code, 404)

        self._toggle(True)
        self.assertEqual(self._status(), Product.Status.APPROVED)

        history = list(
            ProductStatusHistory.objects.filter(product=self.product)
            .values_list('to_status', 'changed_by')
        )
        self.assertEqual(history[-2:], [
            ('INACTIVE', self.seller.user.pk),
            ('APPROVED', self.seller.user.pk),
        ])

    def test_product_deactivated_by_admin_stays_inactive(self):
        admin = make_user('09120000099', is_staff=True)
        self.product.status = Product.Status.INACTIVE
        self.product._changed_by = admin
        self.product.save()

        self.assertTrue(
            Notification.objects.filter(
                user=self.seller.user, title__contains='توسط مدیر غیرفعال شد',
            ).exists()
        )

        response = self._toggle(True)

        self.assertEqual(self._status(), Product.Status.INACTIVE)
        messages_text = ' '.join(m.message for m in get_messages(response.wsgi_request))
        self.assertIn('توسط مدیر چارسو غیرفعال شده است', messages_text)

    def test_pending_product_cannot_be_toggled(self):
        pending = make_product(self.seller, 'در انتظار', status=Product.Status.PENDING)

        self._toggle(False, pending)

        pending.refresh_from_db()
        self.assertEqual(pending.status, Product.Status.PENDING)

    def test_cannot_toggle_other_sellers_product(self):
        other_product = make_product(make_seller('09120000002'))

        response = self._toggle(False, other_product)

        self.assertEqual(response.status_code, 404)

    def test_product_list_shows_rejection_reason(self):
        Product.objects.filter(pk=self.product.pk).update(
            status=Product.Status.REJECTED, rejection_reason='عکس محصول تار است.',
        )

        response = self.client.get(reverse('seller_products'))

        self.assertContains(response, 'عکس محصول تار است.')


class ProductReviewOnEditTests(TestCase):

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()

        self.seller = make_seller()
        self.client.force_login(self.seller.user)
        self.product = make_product(self.seller, 'نان سنتی', stock_quantity=3)
        self.staff = make_user('09120000099', is_staff=True)

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def _edit(self, files=None, **changes):
        data = {
            'title': self.product.title,
            'category': self.product.category_id,
            'description': self.product.description,
            'unit': 'PIECE',
            'has_stock': 'on',
            'stock_price': '100000',
            'stock_quantity': '3',
        }
        data.update(changes)

        if files:
            data['images'] = files

        return self.client.post(reverse('seller_product_edit', args=[self.product.pk]), data)

    def _status(self):
        self.product.refresh_from_db()
        return self.product.status

    def test_price_and_stock_changes_keep_product_approved(self):
        self._edit(stock_price='120000', stock_quantity='8')

        self.assertEqual(self._status(), Product.Status.APPROVED)
        self.assertEqual(default_variant(self.product).stock_price, 120000)

    def test_title_change_sends_product_back_to_review(self):
        response = self._edit(title='نان سنتی کنجدی')

        self.assertEqual(self._status(), Product.Status.PENDING)
        self.assertTrue(Notification.objects.filter(user=self.staff, title__contains='ویرایش شد').exists())
        messages_text = ' '.join(m.message for m in get_messages(response.wsgi_request))
        self.assertIn('برای بررسی دوباره', messages_text)

        last = ProductStatusHistory.objects.filter(product=self.product).latest('id')
        self.assertEqual(
            (last.from_status, last.to_status, last.changed_by),
            ('APPROVED', 'PENDING', self.seller.user),
        )

    def test_new_image_sends_product_back_to_review(self):
        self._edit(files=[tiny_png()])

        self.assertEqual(self._status(), Product.Status.PENDING)
        self.assertEqual(self.product.images.count(), 1)

    def test_editing_rejected_product_resubmits_it(self):
        Product.objects.filter(pk=self.product.pk).update(
            status=Product.Status.REJECTED, rejection_reason='قیمت نامشخص',
        )

        self._edit(stock_price='90000')

        self.assertEqual(self._status(), Product.Status.PENDING)
        self.assertEqual(self.product.rejection_reason, '')

    @override_settings(PRODUCT_EDIT_REQUIRES_REVIEW=False)
    def test_review_can_be_turned_off(self):
        self._edit(title='عنوان تازه')

        self.assertEqual(self._status(), Product.Status.APPROVED)

    def test_stale_status_in_memory_is_not_written_back(self):
        stale = Product.objects.get(pk=self.product.pk)
        Product.objects.filter(pk=self.product.pk).update(status=Product.Status.INACTIVE)

        update_product(
            product=stale,
            product_data={'gift_packaging_fee': 5000},
            variant_data={},
            stock_quantity=3,
            created_by=self.seller.user,
        )

        self.assertEqual(self._status(), Product.Status.INACTIVE)
        self.assertEqual(self.product.gift_packaging_fee, 5000)
