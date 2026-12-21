
from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from .models import CustomerAddress
from locations.models import City

User = get_user_model()


DIGITS = str.maketrans(
    '۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩',
    '01234567890123456789'
)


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
