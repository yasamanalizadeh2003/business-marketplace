
from django import forms
from django.core.validators import MaxLengthValidator
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from .models import CustomerAddress
from .password_validation import PASSWORD_HINT
from locations.models import City

User = get_user_model()


DIGITS = str.maketrans(
    '۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩',
    '01234567890123456789'
)


class RegisterForm(UserCreationForm):

    error_messages = {
        'password_mismatch': 'رمز عبور و تکرار آن یکی نیستند.',
    }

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

        widgets = {
            'first_name': forms.TextInput(attrs={
                'placeholder': 'نام خود را وارد کنید',
            }),
            'last_name': forms.TextInput(attrs={
                'placeholder': 'نام خانوادگی خود را وارد کنید',
            }),
            'phone_number': forms.TextInput(attrs={
                'placeholder': '09123456789',
                'maxlength': '11',
                'inputmode': 'numeric',
                'autocomplete': 'tel',
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # طبق داکیومنت، نام و نام خانوادگی در ثبت‌نام الزامی است.
        for name, label in (
            ('first_name', 'نام'),
            ('last_name', 'نام خانوادگی'),
        ):
            field = self.fields[name]
            field.required = True
            field.error_messages['required'] = f'{label} را وارد کنید.'

        # جنگو فیلد نام کاربری (موبایل) را خودکار فوکوس می‌کند؛ فیلد اول فرم «نام» است.
        self.fields['phone_number'].widget.attrs.pop('autofocus', None)
        self.fields['first_name'].widget.attrs['autofocus'] = True
        self.fields['phone_number'].error_messages['required'] = 'شماره موبایل را وارد کنید.'

        password1 = self.fields['password1']
        password1.label = 'رمز عبور'
        password1.help_text = PASSWORD_HINT
        password1.error_messages['required'] = 'رمز عبور را وارد کنید.'

        password2 = self.fields['password2']
        password2.label = 'تکرار رمز عبور'
        password2.help_text = ''
        password2.error_messages['required'] = 'رمز عبور را دوباره وارد کنید.'

    def validate_password_for_user(self, user, password_field_name='password1'):
        # خطای قوانین رمز زیر خود «رمز عبور» نمایش داده شود، نه زیر تکرار آن.
        return super().validate_password_for_user(user, password_field_name=password_field_name)

    def clean_phone_number(self):
        phone = self.cleaned_data['phone_number'].translate(DIGITS)

        if User.objects.filter(phone_number=phone).exists():
            raise forms.ValidationError(
                'این شماره موبایل قبلاً ثبت شده است.'
            )

        return phone


class LoginForm(forms.Form):

    phone_number = forms.CharField(
        label='شماره موبایل',
        max_length=11,
        widget=forms.TextInput(attrs={
            'placeholder': '09123456789',
            'maxlength': '11',
            'inputmode': 'numeric',
            'autocomplete': 'tel',
        })
    )

    password = forms.CharField(
        label='رمز عبور',
        widget=forms.PasswordInput(attrs={
            'autocomplete': 'current-password',
        })
    )

    def clean_phone_number(self):
        return self.cleaned_data['phone_number'].translate(DIGITS)

class CustomerAddressForm(forms.ModelForm):

    class Meta:
        model = CustomerAddress
        # عنوان آدرس دیگر پرسیده نمی‌شود؛ از خود آدرس ساخته می‌شود (CustomerAddress.save).
        fields = [
            'city',
            'address',
            'postal_code',
            'plaque',
            'unit',
            'is_default',
        ]

        labels = {
            'city': 'شهر',
            'address': 'آدرس کامل',
            'postal_code': 'کد پستی',
            'plaque': 'پلاک',
            'unit': 'واحد',
            'is_default': 'انتخاب به‌عنوان آدرس پیش‌فرض',
        }

        widgets = {
            'city': forms.Select(),
            'address': forms.Textarea(attrs={
                'rows': 3,
                'placeholder': 'استان، خیابان، کوچه و ...',
            }),
            'postal_code': forms.TextInput(attrs={
                'maxlength': '10',
                'inputmode': 'numeric',
            }),
            'plaque': forms.TextInput(attrs={
                'placeholder': 'شماره پلاک',
            }),
            'unit': forms.TextInput(attrs={
                'placeholder': 'شماره واحد',
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['city'].queryset = City.objects.select_related(
            'province'
        ).order_by('province__name', 'name')
        for field in self.fields.values():
            field.widget.attrs['class'] = 'input'

        self.fields['is_default'].widget.attrs['class'] = (
            'h-4 w-4 accent-primary'
)

        postal_code = self.fields['postal_code']
        # ارقام فارسی و خط تیره را هم می‌پذیرد؛ طول ۱۰ رقم را clean_postal_code بررسی می‌کند
        postal_code.max_length = None
        postal_code.validators = [
            validator for validator in postal_code.validators
            if not isinstance(validator, MaxLengthValidator)
        ]
        postal_code.widget.attrs['maxlength'] = '14'
        postal_code.required = True
        postal_code.error_messages['required'] = 'کد پستی را وارد کنید.'
        postal_code.widget.attrs['placeholder'] = 'کد پستی ۱۰ رقمی'
        self.fields['city'].error_messages['required'] = 'شهر را انتخاب کنید.'
        self.fields['address'].error_messages['required'] = 'آدرس کامل را بنویسید.'

    def clean_postal_code(self):
        postal_code = (
            str(self.cleaned_data.get('postal_code') or '')
            .translate(DIGITS)
            .replace(' ', '')
            .replace('-', '')
        )

        if not postal_code.isdigit() or len(postal_code) != 10:
            raise forms.ValidationError('کد پستی باید ۱۰ رقم باشد.')

        return postal_code

    def save(self, commit=True):
        address = super().save(commit=False)
        address.title = CustomerAddress.make_title(address.address, address.city if address.city_id else None)

        if commit:
            address.save()

        return address


class AccountForm(forms.ModelForm):
    """ویرایش نام و نام خانوادگی. شماره موبایل نام کاربری است و از اینجا تغییر نمی‌کند."""

    class Meta:
        model = User
        fields = ['first_name', 'last_name']
        labels = {
            'first_name': 'نام',
            'last_name': 'نام خانوادگی',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for name, label in (
            ('first_name', 'نام'),
            ('last_name', 'نام خانوادگی'),
        ):
            field = self.fields[name]
            field.required = True
            field.error_messages['required'] = f'{label} را وارد کنید.'

    def clean_first_name(self):
        return self.cleaned_data['first_name'].strip()

    def clean_last_name(self):
        return self.cleaned_data['last_name'].strip()
