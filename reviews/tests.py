from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import Notification
from core.testing import default_variant, make_product, make_seller, make_user, pay_order, place_order
from orders.models import SellerOrder
from orders.workflow import BUYER, SELLER, change_seller_order_status
from products.models import Product
from reviews.models import ProductReview, SellerReview
from reviews.services import set_visibility
from sellers.models import SellerProfile


@override_settings(DEBUG=True, PAYMENT_GATEWAY='fake')
class ReviewTests(TestCase):

    def setUp(self):
        self.seller = make_seller()
        self.product = make_product(self.seller, 'مربای انجیر', stock_quantity=5)
        self.buyer = make_user('09127777777', first_name='مینا')
        self.order = place_order(self.buyer, default_variant(self.product))
        pay_order(self.order)
        self.seller_order = self.order.seller_orders.get()
        self.item = self.seller_order.items.get()
        self.url = reverse('reviews:review_order', args=[self.seller_order.pk])
        self.client.force_login(self.buyer)

    def _complete(self):
        for status in (SellerOrder.Status.ACCEPTED, SellerOrder.Status.SHIPPED):
            change_seller_order_status(
                seller_order_id=self.seller_order.pk, to_status=status,
                actor=self.seller.user, role=SELLER,
            )
        change_seller_order_status(
            seller_order_id=self.seller_order.pk, to_status=SellerOrder.Status.COMPLETED,
            actor=self.buyer, role=BUYER,
        )

    def _post(self, seller_rating='5', item_rating='4', **extra):
        data = {
            'seller_rating': seller_rating,
            'seller_comment': 'ارسال سریع و بسته‌بندی تمیز',
            f'rating_{self.item.pk}': item_rating,
            f'comment_{self.item.pk}': 'خوش‌طعم بود',
        }
        data.update(extra)
        return self.client.post(self.url, data)

    def test_reviews_only_after_delivery(self):
        response = self.client.get(self.url)

        self.assertRedirects(response, reverse('orders:order_list'), fetch_redirect_response=False)

    def test_other_users_cannot_review(self):
        self._complete()
        self.client.force_login(make_user('09121212121'))

        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_review_updates_ratings_and_notifies_seller(self):
        self._complete()

        response = self._post()

        self.assertRedirects(
            response, reverse('orders:order_detail', args=[self.order.pk]), fetch_redirect_response=False,
        )
        self.product.refresh_from_db()
        self.seller.refresh_from_db()
        self.assertEqual((self.product.rating_avg, self.product.rating_count), (Decimal('4.00'), 1))
        self.assertEqual((self.seller.rating_avg, self.seller.rating_count), (Decimal('5.00'), 1))
        self.assertTrue(Notification.objects.filter(user=self.seller.user, title__contains='نظر تازه').exists())

        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, 'خوش‌طعم بود')
        shop = self.client.get(self.seller.get_absolute_url())
        self.assertContains(shop, 'ارسال سریع و بسته‌بندی تمیز')

    def test_editing_review_recomputes(self):
        self._complete()
        self._post()

        self._post(seller_rating='2', item_rating='3')

        self.assertEqual(SellerReview.objects.count(), 1)
        self.assertEqual(ProductReview.objects.get().rating, 3)
        self.product.refresh_from_db()
        self.assertEqual(self.product.rating_avg, Decimal('3.00'))

    def test_invalid_rating_is_rejected(self):
        self._complete()

        response = self._post(seller_rating='')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['error'])

        self._post(seller_rating='5', item_rating='9')
        self.assertFalse(ProductReview.objects.exists())
        self.assertFalse(SellerReview.objects.exists())

    def test_hidden_reviews_do_not_count(self):
        self._complete()
        self._post()

        set_visibility(ProductReview.objects.all(), False)
        set_visibility(SellerReview.objects.all(), False)

        self.assertEqual(Product.objects.get(pk=self.product.pk).rating_count, 0)
        self.assertEqual(SellerProfile.objects.get(pk=self.seller.pk).rating_count, 0)
        self.assertNotContains(self.client.get(self.product.get_absolute_url()), 'خوش‌طعم بود')

    def test_seller_panel_lists_reviews(self):
        self._complete()
        self._post()
        self.client.force_login(self.seller.user)

        response = self.client.get(reverse('reviews:seller_reviews'))

        self.assertContains(response, 'خوش‌طعم بود')
