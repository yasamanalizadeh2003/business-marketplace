
from django import forms

from .models import SellerProfile, ShippingMethod


DIGITS = str.maketrans(
    '۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩',
    '01234567890123456789'
)


class SellerRegistrationForm(forms.ModelForm):

    accept_agreement = forms.BooleanField(
        required=True,
        label='قرارداد همکاری فروشندگان چارسو را خوانده‌ام و می‌پذیرم',
        error_messages={
            'required': 'برای ثبت درخواست فروشندگی باید قرارداد همکاری را بخوانید و بپذیرید.',
        },
        widget=forms.CheckboxInput(attrs={'class': 'form-checkbox'}),
    )

    class Meta:
        model = SellerProfile

        fields = [
            'shop_name',
            'national_code',
            'description',
            'city',
            'address',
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
            'sample_photo': forms.ClearableFileInput(attrs={
                'class': 'form-input',
                'accept': 'image/*',
                'data-image-picker': '',
                'data-max': '1',
                'data-max-mb': '5',
            }),
            'accepts_custom_orders': forms.CheckboxInput(attrs={
                'class': 'form-checkbox',
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        photo = self.fields['sample_photo']
        photo.required = True
        photo.label = 'یک عکس از محصولی که خودتان ساخته‌اید'
        photo.help_text = 'با گوشی، در نور روز و روی زمینه‌ی ساده؛ حداکثر ۵ مگابایت. فقط مدیر آن را می‌بیند.'
        photo.error_messages['required'] = 'یک عکس از محصولی که خودتان ساخته‌اید بفرستید.'

        custom = self.fields['accepts_custom_orders']
        custom.label = 'سفارش اختصاصی هم می‌پذیرم'
        custom.help_text = (
            'یعنی خریدار می‌تواند طرح، رنگ یا اندازه‌ی دلخواهش را بنویسد و عکس بفرستد؛ '
            'شما قیمت و زمان آماده‌سازی را اعلام می‌کنید و با پرداخت خریدار سفارش قطعی می‌شود. '
            'بعداً از «اطلاعات فروشگاه» هم می‌توانید آن را روشن یا خاموش کنید.'
        )

    def clean_sample_photo(self):
        photo = self.cleaned_data.get('sample_photo')

        if photo and getattr(photo, 'size', 0) > 5 * 1024 * 1024:
            raise forms.ValidationError('حجم عکس باید کمتر از ۵ مگابایت باشد.')

        return photo

    def _is_taken(self, **lookup):
        return (
            SellerProfile.objects
            .filter(is_deleted=False, **lookup)
            .exclude(pk=self.instance.pk)
            .exists()
        )

    def clean_national_code(self):
        national_code = str(
            self.cleaned_data['national_code']
        ).translate(DIGITS)

        if self._is_taken(national_code=national_code):
            raise forms.ValidationError(
                'با این کد ملی قبلاً درخواست فروشندگی ثبت شده است.'
            )

        return national_code


class ShippingMethodForm(forms.ModelForm):

    cost = forms.CharField(
        label='هزینه ارسال (تومان)',
        error_messages={'required': 'هزینه ارسال را وارد کنید (برای رایگان ۰ بنویسید).'},
        widget=forms.TextInput(attrs={'inputmode': 'numeric'}),
    )

    class Meta:
        model = ShippingMethod
        fields = ['name', 'cost', 'description']
        labels = {
            'name': 'نام روش ارسال',
            'description': 'توضیحات (اختیاری)',
        }
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'مثلاً: پیک درون‌شهری'}),
            'description': forms.TextInput(attrs={'placeholder': 'مثلاً: تحویل ۱ تا ۲ روزه'}),
        }

    def __init__(self, *args, seller=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.seller = seller
        self.fields['name'].error_messages['required'] = 'نام روش ارسال را وارد کنید.'

    def clean_cost(self):
        raw = str(self.cleaned_data['cost']).strip().replace(',', '').translate(DIGITS)

        try:
            cost = int(raw)
        except ValueError:
            raise forms.ValidationError('هزینه را به‌صورت عدد وارد کنید.')

        if cost < 0:
            raise forms.ValidationError('هزینه ارسال نمی‌تواند منفی باشد.')

        return cost

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        seller = self.seller or getattr(self.instance, 'seller', None)

        if seller and (
            ShippingMethod.objects
            .filter(seller=seller, name=name)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise forms.ValidationError('روش ارسالی با همین نام دارید.')

        return name


class SellerShopForm(forms.ModelForm):
    """ویرایش اطلاعات عمومی فروشگاه توسط خود فروشنده."""

    class Meta:
        model = SellerProfile
        fields = ['description', 'city', 'address', 'accepts_custom_orders']
        labels = {
            'description': 'درباره فروشگاه',
            'city': 'شهر',
            'address': 'آدرس محل فعالیت',
            'accepts_custom_orders': 'برای محصولات سفارشی با قیمت ثابت هم درخواست اختصاصی (طرح و توضیح دلخواه خریدار) می‌پذیرم',
        }
        widgets = {
            'description': forms.Textarea(attrs={
                'rows': 4,
                'placeholder': 'درباره کسب‌وکار، محصولات و شیوه کارتان بنویسید',
            }),
            'address': forms.Textarea(attrs={
                'rows': 2,
                'placeholder': 'این آدرس در صفحه عمومی فروشگاه نمایش داده نمی‌شود',
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['city'].queryset = (
            self.fields['city'].queryset
            .select_related('province')
            .order_by('province__name', 'name')
        )
        self.fields['city'].empty_label = 'انتخاب شهر'

    def clean_description(self):
        return self.cleaned_data['description'].strip()
