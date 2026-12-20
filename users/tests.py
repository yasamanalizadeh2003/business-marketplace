from django.test import TestCase
from django.urls import reverse

from core.testing import PASSWORD, make_user
from users.models import CustomerProfile, User


class RegisterTests(TestCase):

    def test_first_and_last_name_are_required(self):
        response = self.client.post(reverse('users:register'), {
            'phone_number': '09121234567',
            'password1': PASSWORD,
            'password2': PASSWORD,
        })

        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertIn('first_name', form.errors)
        self.assertIn('last_name', form.errors)
        self.assertFalse(
            User.objects.filter(phone_number='09121234567').exists()
        )

    def test_registration_creates_profile_and_logs_in(self):
        response = self.client.post(reverse('users:register'), {
            'first_name': 'سارا',
            'last_name': 'محمدی',
            'phone_number': '۰۹۱۲۱۲۳۴۵۶۷',
            'password1': PASSWORD,
            'password2': PASSWORD,
        })

        self.assertRedirects(
            response, reverse('home'), fetch_redirect_response=False
        )
        user = User.objects.get(phone_number='09121234567')
        self.assertTrue(CustomerProfile.objects.filter(user=user).exists())
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)


class LoginTests(TestCase):

    def test_login_accepts_persian_digits(self):
        make_user('09121234567')

        response = self.client.post(reverse('users:login'), {
            'phone_number': '۰۹۱۲۱۲۳۴۵۶۷',
            'password': PASSWORD,
        })

        self.assertRedirects(
            response, reverse('home'), fetch_redirect_response=False
        )


# --------------------------------------------------
# مرحله ۳: صفحه حساب کاربری
# --------------------------------------------------

class AccountPageTests(TestCase):

    def setUp(self):
        self.user = make_user('09125555555')
        self.client.force_login(self.user)
        self.url = reverse('users:account')

    def test_requires_login(self):
        self.client.logout()

        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_update_names(self):
        response = self.client.post(self.url, {
            'action': 'account', 'first_name': ' سارا ', 'last_name': 'محمدی',
        })

        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertEqual((self.user.first_name, self.user.last_name), ('سارا', 'محمدی'))

    def test_names_are_required(self):
        response = self.client.post(self.url, {
            'action': 'account', 'first_name': '', 'last_name': 'محمدی',
        })

        self.assertEqual(response.status_code, 200)
        self.assertIn('first_name', response.context['account_form'].errors)

    def test_wrong_old_password_is_rejected(self):
        response = self.client.post(self.url, {
            'action': 'password',
            'old_password': 'wrong-password',
            'new_password1': 'Another-pass-5678',
            'new_password2': 'Another-pass-5678',
        })

        self.assertEqual(response.status_code, 200)
        self.assertIn('old_password', response.context['password_form'].errors)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_password_change_keeps_user_logged_in(self):
        response = self.client.post(self.url, {
            'action': 'password',
            'old_password': PASSWORD,
            'new_password1': 'Another-pass-5678',
            'new_password2': 'Another-pass-5678',
        })

        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('Another-pass-5678'))
        self.assertEqual(self.client.get(self.url).status_code, 200)


class AddressReturnLinkTests(TestCase):

    def setUp(self):
        from core.testing import make_city

        self.user = make_user('09126565656')
        self.client.force_login(self.user)
        self.city = make_city()

    def _post(self, next_url):
        return self.client.post(reverse('users:address_create'), {
            'title': 'خانه',
            'city': self.city.pk,
            'address': 'خیابان انقلاب، کوچه دوم، پلاک ۴',
            'postal_code': '1234567890',
            'plaque': '4',
            'unit': '',
            'next': next_url,
        })

    def test_returns_to_internal_page(self):
        response = self._post('/orders/checkout/')

        self.assertRedirects(response, '/orders/checkout/', fetch_redirect_response=False)

    def test_external_link_is_ignored(self):
        response = self._post('https://evil.example/')

        self.assertRedirects(response, reverse('users:address_list'), fetch_redirect_response=False)
