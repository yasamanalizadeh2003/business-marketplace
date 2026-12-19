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
