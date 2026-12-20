from django.test import TestCase
from django.urls import reverse

from core.models import Notification
from core.notifications import SELLER, notify
from core.testing import make_seller, make_user
from sellers.models import SellerProfile


class SellerStatusNotificationTests(TestCase):

    def test_new_seller_request_notifies_staff(self):
        admin = make_user('09120000099', is_staff=True)

        seller = make_seller(status=SellerProfile.Status.PENDING)

        notification = Notification.objects.get(user=admin)
        self.assertEqual(notification.audience, Notification.Audience.ADMIN)
        self.assertIn(seller.shop_name, notification.message)
        self.assertEqual(
            notification.link,
            reverse('admin:sellers_sellerprofile_change', args=[seller.pk]),
        )

    def test_approval_and_rejection_notify_the_seller(self):
        seller = make_seller(status=SellerProfile.Status.PENDING)

        seller.status = SellerProfile.Status.APPROVED
        seller.save()

        approved = Notification.objects.get(user=seller.user)
        self.assertEqual(approved.audience, Notification.Audience.SELLER)
        self.assertEqual(approved.link, reverse('seller_dashboard'))

        seller.status = SellerProfile.Status.REJECTED
        seller.rejection_reason = 'عکس نمونه واضح نیست.'
        seller.save()

        rejected = Notification.objects.filter(user=seller.user).latest('id')
        self.assertEqual(rejected.message, 'عکس نمونه واضح نیست.')

    def test_saving_without_status_change_sends_nothing(self):
        seller = make_seller()
        before = Notification.objects.count()

        seller.description = 'توضیح تازه'
        seller.save()
        seller.is_accepting_orders = False
        seller.save(update_fields=['is_accepting_orders'])

        self.assertEqual(Notification.objects.count(), before)


class NotificationPageTests(TestCase):

    def setUp(self):
        self.user = make_user('09121000000')
        self.client.force_login(self.user)
        self.mine = notify(self.user, 'سفارش شما ارسال شد', link='/orders/')
        self.shop = notify(self.user, 'سفارش جدید', link='/sellers/panel/orders/', audience=SELLER)
        self.other = notify(make_user('09121000001'), 'مال دیگری')

    def test_list_shows_only_own_notifications(self):
        response = self.client.get(reverse('notifications:list'))

        self.assertContains(response, 'سفارش شما ارسال شد')
        self.assertContains(response, 'سفارش جدید')
        self.assertNotContains(response, 'مال دیگری')

    def test_audience_filter(self):
        response = self.client.get(reverse('notifications:list'), {'audience': 'SELLER'})

        self.assertContains(response, 'سفارش جدید')
        self.assertNotContains(response, 'سفارش شما ارسال شد')

    def test_open_marks_read_and_redirects_to_link(self):
        response = self.client.post(reverse('notifications:open', args=[self.mine.pk]))

        self.assertRedirects(response, '/orders/', fetch_redirect_response=False)
        self.mine.refresh_from_db()
        self.assertTrue(self.mine.is_read)

    def test_open_requires_post(self):
        response = self.client.get(reverse('notifications:open', args=[self.mine.pk]))

        self.assertEqual(response.status_code, 405)

    def test_cannot_open_someone_elses_notification(self):
        response = self.client.post(reverse('notifications:open', args=[self.other.pk]))

        self.assertEqual(response.status_code, 404)
        self.other.refresh_from_db()
        self.assertFalse(self.other.is_read)

    def test_external_link_is_not_followed(self):
        bad = notify(self.user, 'لینک بیرونی', link='https://evil.example/')

        response = self.client.post(reverse('notifications:open', args=[bad.pk]))

        self.assertRedirects(
            response, reverse('notifications:list'), fetch_redirect_response=False
        )

    def test_mark_all_read_respects_audience(self):
        self.client.post(reverse('notifications:read_all'), {'audience': 'SELLER'})

        self.mine.refresh_from_db()
        self.shop.refresh_from_db()
        self.assertFalse(self.mine.is_read)
        self.assertTrue(self.shop.is_read)

    def test_navbar_shows_unread_count(self):
        response = self.client.get(reverse('home'))

        self.assertEqual(response.context['notification_counts'].total, 2)
        self.assertEqual(response.context['notification_counts'].seller, 1)

    def test_list_requires_login(self):
        self.client.logout()

        response = self.client.get(reverse('notifications:list'))

        self.assertEqual(response.status_code, 302)
