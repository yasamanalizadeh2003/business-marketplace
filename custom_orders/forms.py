import datetime
from datetime import timedelta

from django import forms
from django.conf import settings
from django.utils import timezone

from core.jalali import format_date
from custom_orders.services import (
    MAX_DESCRIPTION,
    MAX_IMAGES,
    MIN_DESCRIPTION,
    REJECTION_REASONS,
    free_capacity,
)
from sellers.models import ShippingMethod
from users.models import CustomerAddress

DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


def parse_number(raw, label):
    text = str(raw or '').strip().replace(',', '').replace('٬', '').translate(DIGITS)

    if not text:
        return None

    try:
        value = int(text)
    except ValueError:
        raise forms.ValidationError(f'{label} را به‌صورت عدد وارد کنید.')

    if value <= 0:
        raise forms.ValidationError(f'{label} باید بیشتر از صفر باشد.')

    return value


def parse_date(raw):
    try:
        return datetime.date.fromisoformat(raw)
    except (TypeError, ValueError):
        raise forms.ValidationError('تاریخ معتبر نیست.')


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault('widget', MultipleFileInput(attrs={'accept': 'image/*'}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        if not data:
            return []

        files = data if isinstance(data, (list, tuple)) else [data]
        single_clean = super().clean

        return [single_clean(item, initial) for item in files]


class CustomOrderRequestForm(forms.Form):
    """فرم درخواست خریدار؛ همه محدودیت‌ها دوباره در سرویس بررسی می‌شوند."""

    quantity = forms.CharField(label='تعداد')

    requested_delivery_date = forms.CharField(label='تاریخ تحویل درخواستی')

    description = forms.CharField(
        label='توضیحات سفارش',
        widget=forms.Textarea(attrs={'rows': 5}),
        min_length=MIN_DESCRIPTION,
        max_length=MAX_DESCRIPTION,
        error_messages={
            'required': 'توضیحات سفارش را بنویسید.',
            'min_length': f'توضیحات حداقل {MIN_DESCRIPTION} حرف باشد تا فروشنده دقیق متوجه شود.',
            'max_length': f'توضیحات حداکثر {MAX_DESCRIPTION} حرف می‌تواند باشد.',
        },
    )

    address = forms.ModelChoiceField(
        label='آدرس تحویل',
        queryset=CustomerAddress.objects.none(),
        empty_label=None,
        error_messages={'required': 'آدرس تحویل را انتخاب کنید.', 'invalid_choice': 'آدرس معتبر نیست.'},
    )

    shipping_method = forms.ModelChoiceField(
        label='روش ارسال',
        queryset=ShippingMethod.objects.none(),
        empty_label=None,
        error_messages={'required': 'روش ارسال را انتخاب کنید.', 'invalid_choice': 'روش ارسال معتبر نیست.'},
    )

    images = MultipleImageField(
        label=f'تصویر نمونه (اختیاری، حداکثر {MAX_IMAGES} تصویر)',
        required=False,
    )

    def __init__(self, *args, buyer, options, seller, **kwargs):
        super().__init__(*args, **kwargs)
        self.options = options

        self.fields['address'].queryset = (
            CustomerAddress.objects
            .filter(profile__user=buyer, is_active=True)
            .select_related('city')
            .order_by('-is_default', 'id')
        )
        self.fields['shipping_method'].queryset = (
            seller.shipping_methods.filter(is_active=True).order_by('cost', 'id')
        )
        self.fields['quantity'].initial = options.min_quantity

    def clean_quantity(self):
        value = parse_number(self.cleaned_data.get('quantity'), 'تعداد')

        if value is None:
            raise forms.ValidationError('تعداد را وارد کنید.')

        if value < self.options.min_quantity:
            raise forms.ValidationError(f'حداقل تعداد {self.options.min_quantity} است.')

        if self.options.max_quantity and value > self.options.max_quantity:
            raise forms.ValidationError(f'حداکثر تعداد {self.options.max_quantity} است.')

        return value

    def clean_requested_delivery_date(self):
        value = parse_date(self.cleaned_data.get('requested_delivery_date'))

        if not (self.options.min_date <= value <= self.options.max_date):
            raise forms.ValidationError('تاریخ تحویل در بازه مجاز نیست.')

        return value

    def clean_images(self):
        images = self.cleaned_data.get('images') or []

        if len(images) > MAX_IMAGES:
            raise forms.ValidationError(f'حداکثر {MAX_IMAGES} تصویر می‌توانید بفرستید.')

        return images


class AcceptRequestForm(forms.Form):
    confirmed_delivery_date = forms.CharField(label='تاریخ تحویل')

    unit_price = forms.CharField(label='قیمت هر عدد (تومان)', required=False)

    seller_note = forms.CharField(
        label='توضیح برای خریدار (اختیاری)',
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={'rows': 3}),
    )

    def __init__(self, *args, request_obj, **kwargs):
        super().__init__(*args, **kwargs)
        self.request_obj = request_obj
        self.needs_price = request_obj.pricing_type == request_obj.PricingType.NEGOTIABLE
        self.fields['confirmed_delivery_date'].initial = request_obj.requested_delivery_date.isoformat()

    def date_choices(self):
        """از امروز تا سقف بازه؛ روزهای بدون ظرفیت کافی غیرفعال‌اند."""

        variant = self.request_obj.variant
        today = timezone.localdate()
        last = max(
            today + timedelta(days=getattr(settings, 'CUSTOM_ORDER_MAX_LEAD_DAYS', 60)),
            self.request_obj.requested_delivery_date,
        )
        used = free_capacity(variant, today, last)
        daily = variant.daily_preorder_capacity or 0
        selected = self['confirmed_delivery_date'].value()

        choices = []
        day = today

        while day <= last:
            free = used.get(day, daily)
            choices.append({
                'value': day.isoformat(),
                'label': format_date(day, weekday=True),
                'free': free,
                'disabled': free < self.request_obj.quantity,
                'selected': day.isoformat() == selected,
            })
            day += timedelta(days=1)

        return choices

    def clean_confirmed_delivery_date(self):
        return parse_date(self.cleaned_data.get('confirmed_delivery_date'))

    def clean_unit_price(self):
        value = parse_number(self.cleaned_data.get('unit_price'), 'قیمت')

        if self.needs_price and value is None:
            raise forms.ValidationError('قیمت هر عدد را وارد کنید.')

        return value


class RejectRequestForm(forms.Form):
    OTHER = 'other'

    reason_choice = forms.ChoiceField(
        label='دلیل رد',
        choices=[(reason, reason) for reason in REJECTION_REASONS] + [(OTHER, 'دلیل دیگر')],
        error_messages={'required': 'دلیل رد را انتخاب کنید.'},
    )

    reason_text = forms.CharField(
        label='توضیح بیشتر',
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={'rows': 2}),
    )

    def clean(self):
        cleaned = super().clean()
        choice = cleaned.get('reason_choice')
        text = (cleaned.get('reason_text') or '').strip()

        if choice == self.OTHER and not text:
            self.add_error('reason_text', 'دلیل رد را بنویسید.')
        elif choice:
            cleaned['reason'] = text if choice == self.OTHER else (
                f'{choice} {text}'.strip()
            )

        return cleaned
