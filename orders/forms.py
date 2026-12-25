"""فرم‌های خریدار برای واریز به کارت و برگشت پول."""

from django import forms

from orders.card_payments import MAX_RECEIPT_BYTES

# MPO همان JPEG بعضی گوشی‌هاست. پسوند فایل از قالب واقعی تصویر می‌آید، نه از نامی که کاربر فرستاده
RECEIPT_FORMATS = {'JPEG': '.jpg', 'MPO': '.jpg', 'PNG': '.png', 'WEBP': '.webp'}

INPUT = 'w-full rounded-xl border border-line bg-white px-4 py-3 text-sm text-ink outline-none focus:border-primary'


class CardReceiptForm(forms.Form):
    tracking_code = forms.CharField(
        label='شماره پیگیری (یا شماره ارجاع)',
        max_length=60,
        widget=forms.TextInput(attrs={
            'class': INPUT, 'dir': 'ltr', 'inputmode': 'numeric', 'autocomplete': 'off',
        }),
        error_messages={'required': 'شماره پیگیری را از روی رسید بنویسید.'},
    )
    payer_last4 = forms.CharField(
        label='۴ رقم آخر کارت شما',
        max_length=8,
        widget=forms.TextInput(attrs={
            'class': INPUT, 'dir': 'ltr', 'inputmode': 'numeric', 'maxlength': '4', 'autocomplete': 'off',
        }),
        error_messages={'required': '۴ رقم آخر کارتی را که با آن واریز کردید بنویسید.'},
    )
    image = forms.ImageField(
        label='تصویر رسید',
        widget=forms.FileInput(attrs={
            # فهرست صریح فرمت‌ها: آیفون عکس HEIC را خودش به JPEG تبدیل می‌کند
            'accept': 'image/jpeg,image/png,image/webp',
            'data-image-picker': '',
            'data-max': '1',
            'data-max-mb': str(MAX_RECEIPT_BYTES // (1024 * 1024)),
        }),
        error_messages={
            'required': 'تصویر رسید را انتخاب کنید.',
            'invalid_image': 'این فایل تصویر نیست؛ عکس یا اسکرین‌شات رسید را انتخاب کنید.',
        },
    )
    note = forms.CharField(
        label='توضیح (اختیاری)',
        max_length=300,
        required=False,
        widget=forms.TextInput(attrs={
            'class': INPUT, 'placeholder': 'مثلاً: با کارت همسرم واریز کردم',
        }),
    )


    def clean_image(self):
        image = self.cleaned_data['image']
        suffix = RECEIPT_FORMATS.get(image.image.format)

        if suffix is None:
            raise forms.ValidationError('عکس را با فرمت JPG یا PNG بفرستید.')

        image.name = f'receipt{suffix}'
        return image


class RefundCardForm(forms.Form):
    card_number = forms.CharField(
        label='شماره کارت ۱۶ رقمی',
        max_length=30,
        widget=forms.TextInput(attrs={
            'class': INPUT, 'dir': 'ltr', 'inputmode': 'numeric', 'autocomplete': 'off',
        }),
        error_messages={'required': 'شماره کارت را بنویسید.'},
    )
    card_owner = forms.CharField(
        label='نام صاحب کارت',
        max_length=100,
        widget=forms.TextInput(attrs={'class': INPUT}),
        error_messages={'required': 'نام صاحب کارت را بنویسید.'},
    )
