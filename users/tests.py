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
