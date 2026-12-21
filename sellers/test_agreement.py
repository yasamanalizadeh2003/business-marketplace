from django.test import TestCase
from django.urls import reverse

from core.testing import make_city, make_platform_setting, make_png, make_product, make_seller, make_shipping_method, make_user
from sellers.agreement import AGREEMENT_VERSION, accept_agreement
from sellers.models import SellerProfile


class SellerAgreementTests(TestCase):

    def setUp(self):
        make_platform_setting(12)
        self.user = make_user('09125555555')
        self.client.force_login(self.user)
        self.data = {
            'shop_name': 'دست‌دوزی مریم',
            'national_code': '0499370899',
            'description': 'لباس و کیف دست‌دوز',
            'city': make_city().pk,
            'address': 'تهران',
        }

    def test_signup_requires_accepting_the_agreement(self):
        page = self.client.get(reverse('seller_signup'))
        self.assertContains(page, 'قرارداد همکاری فروشندگان چارسو')
        self.assertContains(page, '12 درصد')

        response = self.client.post(reverse('seller_signup'), {**self.data, 'sample_photo': make_png()})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'باید قرارداد همکاری را بخوانید و بپذیرید')
        self.assertFalse(SellerProfile.objects.exists())

        response = self.client.post(
            reverse('seller_signup'),
            {**self.data, 'accept_agreement': 'on', 'sample_photo': make_png()},
        )
        self.assertRedirects(response, reverse('seller_status'), fetch_redirect_response=False)

        seller = SellerProfile.objects.get(user=self.user)
        self.assertEqual(seller.agreement_version, AGREEMENT_VERSION)
        self.assertIsNotNone(seller.agreement_accepted_at)
        self.assertFalse(seller.needs_agreement)

    def test_agreement_page_is_public(self):
        self.client.logout()
        page = self.client.get(reverse('seller_agreement'))

        self.assertContains(page, 'قرارداد همکاری فروشندگان چارسو')
        self.assertContains(page, 'نسخه‌ی ' + AGREEMENT_VERSION)
        self.assertNotContains(page, 'پذیرش قرارداد</button>')

    def test_existing_seller_sees_banner_and_accepts(self):
        seller = make_seller('09126666666')
        make_shipping_method(seller)
        self.client.force_login(seller.user)

        dashboard = self.client.get(reverse('seller_dashboard'))
        self.assertContains(dashboard, 'خواندن و پذیرش قرارداد')

        page = self.client.get(reverse('seller_agreement'))
        self.assertContains(page, 'پذیرش قرارداد</button>')

        self.client.post(reverse('seller_agreement'), {})
        seller.refresh_from_db()
        self.assertIsNone(seller.agreement_accepted_at)

        response = self.client.post(reverse('seller_agreement'), {'accept': '1'})
        self.assertRedirects(response, reverse('seller_dashboard'), fetch_redirect_response=False)
        seller.refresh_from_db()
        self.assertEqual(seller.agreement_version, AGREEMENT_VERSION)

        self.assertNotContains(self.client.get(reverse('seller_dashboard')), 'خواندن و پذیرش قرارداد')

    def test_new_version_asks_again(self):
        seller = make_seller('09126666666')
        accept_agreement(seller)
        SellerProfile.objects.filter(pk=seller.pk).update(agreement_version='1404.9')
        seller.refresh_from_db()

        self.assertTrue(seller.needs_agreement)

    def test_staff_sees_acceptance(self):
        seller = make_seller('09126666666')
        accept_agreement(seller)
        staff = make_user('09129990001', is_staff=True)
        self.client.force_login(staff)

        page = self.client.get(reverse('staff:seller_detail', args=[seller.pk]))
        self.assertContains(page, 'قرارداد همکاری')
        self.assertContains(page, 'نسخه‌ی ' + AGREEMENT_VERSION)


class SellerVisibilityHintTests(TestCase):

    def test_dashboard_explains_hidden_products(self):
        seller = make_seller(accepting=False)
        accept_agreement(seller)
        make_product(seller, 'مربا', stock_quantity=0)
        self.client.force_login(seller.user)

        page = self.client.get(reverse('seller_dashboard'))

        steps = {step['action']: step['done'] for step in page.context['getting_started']}
        self.assertEqual(steps['روشن کردن'], False)
        self.assertEqual(steps['افزودن روش ارسال'], False)
        self.assertEqual(steps['افزودن محصول'], True)
        self.assertEqual(steps['خواندن قرارداد'], True)
        self.assertContains(page, 'شروع کار در چارسو')
        self.assertContains(page, '1 محصول تأییدشده‌ی شما موجودی ندارد')
