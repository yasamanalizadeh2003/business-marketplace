from django.test import TestCase

from core.testing import make_product, make_seller
from products.models import Product


class ProductDetailTests(TestCase):

    def setUp(self):
        self.seller = make_seller()

    def test_non_numeric_id_returns_404(self):
        response = self.client.get('/products/abc/')
        self.assertEqual(response.status_code, 404)

    def test_approved_product_is_visible(self):
        product = make_product(self.seller, stock_quantity=3)

        response = self.client.get(product.get_absolute_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, product.title)

    def test_pending_product_is_hidden(self):
        product = make_product(self.seller, status=Product.Status.PENDING)

        response = self.client.get(product.get_absolute_url())

        self.assertEqual(response.status_code, 404)


class SoftDeleteTimestampTests(TestCase):

    def test_deleted_at_follows_is_deleted(self):
        product = make_product(make_seller())

        product.is_deleted = True
        product.save(update_fields=['is_deleted'])
        product.refresh_from_db()
        self.assertIsNotNone(product.deleted_at)

        product.is_deleted = False
        product.save(update_fields=['is_deleted'])
        product.refresh_from_db()
        self.assertIsNone(product.deleted_at)


# --------------------------------------------------
# مرحله ۳: تاریخچه وضعیت محصول و تأیید در پنل مدیریت
# --------------------------------------------------

from django.contrib.admin.sites import AdminSite
from django.forms.models import model_to_dict
from django.test import RequestFactory

from core.models import Notification
from core.testing import make_user
from products.admin import ProductAdmin, ProductAdminForm
from products.models import ProductStatusHistory


class ProductStatusHistoryTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.admin_user = make_user('09120000099', is_staff=True, is_superuser=True)

    def test_new_product_is_recorded_and_staff_notified(self):
        product = make_product(self.seller, status=Product.Status.PENDING)

        history = ProductStatusHistory.objects.get(product=product)
        self.assertEqual((history.from_status, history.to_status), ('', 'PENDING'))
        self.assertTrue(
            Notification.objects.filter(
                user=self.admin_user, title__contains=product.title,
            ).exists()
        )

    def test_rejection_requires_reason(self):
        product = make_product(self.seller, status=Product.Status.PENDING)
        data = model_to_dict(product)
        data.update(status=Product.Status.REJECTED, rejection_reason='  ')

        form = ProductAdminForm(data=data, instance=product)

        self.assertFalse(form.is_valid())
        self.assertIn('rejection_reason', form.errors)

    def test_rejection_notifies_seller_with_reason(self):
        product = make_product(self.seller, status=Product.Status.PENDING)

        product.status = Product.Status.REJECTED
        product.rejection_reason = 'عکس محصول واضح نیست.'
        product._changed_by = self.admin_user
        product.save()

        notification = Notification.objects.filter(user=self.seller.user).latest('id')
        self.assertIn('رد شد', notification.title)
        self.assertEqual(notification.message, 'عکس محصول واضح نیست.')
        history = ProductStatusHistory.objects.filter(product=product).latest('id')
        self.assertEqual(history.changed_by, self.admin_user)
        self.assertEqual(history.reason, 'عکس محصول واضح نیست.')

    def test_bulk_approve_action_records_history(self):
        products = [
            make_product(self.seller, f'محصول {i}', status=Product.Status.PENDING)
            for i in range(2)
        ]
        request = RequestFactory().post('/admin/')
        request.user = self.admin_user
        model_admin = ProductAdmin(Product, AdminSite())
        model_admin.message_user = lambda *args, **kwargs: None

        model_admin.approve_products(
            request, Product.objects.filter(pk__in=[p.pk for p in products]),
        )

        for product in products:
            product.refresh_from_db()
            self.assertEqual(product.status, Product.Status.APPROVED)
            last = ProductStatusHistory.objects.filter(product=product).latest('id')
            self.assertEqual((last.to_status, last.changed_by), ('APPROVED', self.admin_user))
