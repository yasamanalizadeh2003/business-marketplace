from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm

User = get_user_model()


class RegisterForm(UserCreationForm):

    class Meta:
        model = User
        fields = [
            'first_name',
            'last_name',
            'phone_number',
        ]

        labels = {
            'first_name': 'نام',
            'last_name': 'نام خانوادگی',
            'phone_number': 'شماره موبایل',
        }


class LoginForm(forms.Form):

    phone_number = forms.CharField(
        label='شماره موبایل',
        max_length=11
    )

    password = forms.CharField(
        label='رمز عبور',
        widget=forms.PasswordInput
    )