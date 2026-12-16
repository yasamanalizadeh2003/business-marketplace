from django import forms

from .models import SellerProfile

# تبدیل ارقام فارسی و عربی به انگلیسی
DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


class SellerRegistrationForm(forms.ModelForm):

    class Meta:
        model = SellerProfile

        fields = [
            'shop_name',
            'national_code',
            'description',
            'city',
            'address',
            'contact_phone',
            'sample_photo',
            'accepts_custom_orders',
        ]

        widgets = {
            'shop_name': forms.TextInput(attrs={
                'class': 'form-input',
                'placeholder': 'نام فروشگاه خود را وارد کنید',
            }),
            'national_code': forms.TextInput(attrs={
                'class': 'form-input',
                'placeholder': 'کد ملی ۱۰ رقمی',
                'maxlength': '10',
                'inputmode': 'numeric',
            }),
            'description': forms.Textarea(attrs={
                'class': 'form-input',
                'rows': 4,
                'placeholder': 'درباره کسب‌وکار خود توضیح دهید',
            }),
            'city': forms.Select(attrs={
                'class': 'form-input',
            }),
            'address': forms.Textarea(attrs={
                'class': 'form-input',
                'rows': 3,
                'placeholder': 'آدرس محل فعالیت',
            }),
            'contact_phone': forms.TextInput(attrs={
                'class': 'form-input',
                'placeholder': '09123456789',
                'maxlength': '11',
                'inputmode': 'numeric',
            }),
            'sample_photo': forms.ClearableFileInput(attrs={
                'class': 'form-input',
                'accept': 'image/*',
            }),
            'accepts_custom_orders': forms.CheckboxInput(attrs={
                'class': 'form-checkbox',
            }),
        }

    def _is_taken(self, **lookup):
        # رکورد خودِ کاربر (ارسال دوباره بعد از رد شدن) تکراری حساب نمی‌شود
        return (
            SellerProfile.objects
            .filter(is_deleted=False, **lookup)
            .exclude(pk=self.instance.pk)
            .exists()
        )

    def clean_national_code(self):
        national_code = str(self.cleaned_data['national_code']).translate(DIGITS)

        if self._is_taken(national_code=national_code):
            raise forms.ValidationError(
                'با این کد ملی قبلاً درخواست فروشندگی ثبت شده است.'
            )

        return national_code

    def clean_contact_phone(self):
        phone = str(self.cleaned_data['contact_phone']).translate(DIGITS)

        if self._is_taken(contact_phone=phone):
            raise forms.ValidationError(
                'این شماره تماس قبلاً ثبت شده است.'
            )

        return phone