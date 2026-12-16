from django import forms

from .models import Category, Product


class ProductForm(forms.ModelForm):
    """
    فرم افزودن محصول توسط فروشنده.

    «آماده دارم» جداگانه ذخیره نمی‌شود؛ با موجودی (stock) بیشتر از ۰ مشخص می‌شود.
    «سفارشی می‌سازم» همان made_to_order است.
    preparation_days = مدت آماده‌سازی (روز).
    min_order_qty و max_order_qty = حداقل و حداکثر تعداد.
    """

    NUMERIC_FIELDS = (
        'price', 'stock', 'preparation_days', 'min_order_qty',
        'max_order_qty', 'daily_capacity', 'gift_packaging_fee',
    )

    class Meta:
        model = Product
        fields = [
            'title', 'category', 'description',
            'made_to_order', 'pricing_type', 'price', 'unit', 'stock',
            'preparation_days', 'min_order_qty', 'max_order_qty', 'daily_capacity',
            'supports_gift_packaging', 'gift_packaging_fee',
        ]
        widgets = {
            'category': forms.RadioSelect(),
            'unit': forms.RadioSelect(),
            'pricing_type': forms.RadioSelect(),
            'price': forms.TextInput(),
            'stock': forms.TextInput(),
            'preparation_days': forms.TextInput(),
            'min_order_qty': forms.TextInput(),
            'max_order_qty': forms.TextInput(),
            'daily_capacity': forms.TextInput(),
            'gift_packaging_fee': forms.TextInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # فقط دسته‌بندی‌های فعال و حذف‌نشده؛ بدون گزینهٔ خالی
        self.fields['category'].queryset = Category.objects.filter(
            is_active=True, is_deleted=False
        )
        self.fields['category'].empty_label = None

        for name in ('unit', 'pricing_type'):
            self.fields[name].choices = [
                c for c in self.fields[name].choices if c[0] != ''
            ]

        # فیلدهایی که اجباری بودنشان در clean() بررسی می‌شود
        for name in (
            'description', 'price', 'preparation_days', 'min_order_qty',
            'max_order_qty', 'daily_capacity', 'gift_packaging_fee',
        ):
            self.fields[name].required = False

        self.fields['stock'].required = True

        # پیام‌های فارسی
        self.fields['title'].error_messages['required'] = 'اسم محصول را وارد کنید.'
        self.fields['category'].error_messages['required'] = 'یک دسته‌بندی انتخاب کنید.'
        self.fields['category'].error_messages['invalid_choice'] = 'دسته‌بندی انتخاب‌شده معتبر نیست.'
        self.fields['unit'].error_messages['required'] = 'واحد فروش را انتخاب کنید.'
        self.fields['stock'].error_messages['required'] = 'موجودی را وارد کنید. اگر آماده ندارید، ۰ بنویسید.'

        for name in self.NUMERIC_FIELDS:
            messages = self.fields[name].error_messages
            messages['invalid'] = 'یک عدد معتبر وارد کنید.'
            messages['max_value'] = 'عدد وارد شده بیش از حد بزرگ است.'
            messages['min_value'] = 'عدد نباید منفی باشد.'

        self.fields['price'].error_messages['min_value'] = 'قیمت باید بیشتر از صفر باشد.'
        self.fields['min_order_qty'].error_messages['min_value'] = 'حداقل تعداد باید بیشتر از صفر باشد.'
        self.fields['gift_packaging_fee'].error_messages['min_value'] = 'هزینهٔ بسته‌بندی نمی‌تواند منفی باشد.'

    def clean(self):
        cleaned = super().clean()

        made_to_order = cleaned.get('made_to_order')
        stock = cleaned.get('stock')
        price = cleaned.get('price')

        # ───── محصول غیرسفارشی ─────
        if not made_to_order:
            cleaned['pricing_type'] = Product.PricingType.FIXED
            cleaned['preparation_days'] = None
            cleaned['daily_capacity'] = None
            cleaned['min_order_qty'] = 1
            cleaned['max_order_qty'] = None

            if stock is not None and stock <= 0 and 'stock' not in self.errors:
                self.add_error('stock', 'اگر محصول آماده دارید، موجودی باید بیشتر از ۰ باشد.')

        # ───── محصول سفارشی ─────
        else:
            days = cleaned.get('preparation_days')
            min_qty = cleaned.get('min_order_qty')
            max_qty = cleaned.get('max_order_qty')
            capacity = cleaned.get('daily_capacity')

            if 'preparation_days' not in self.errors and not days:
                self.add_error('preparation_days', 'مدت آماده‌سازی را وارد کنید (حداقل ۱ روز).')

            if 'min_order_qty' not in self.errors and not min_qty:
                self.add_error('min_order_qty', 'حداقل تعداد را وارد کنید.')

            if 'max_order_qty' not in self.errors:
                if not max_qty:
                    self.add_error('max_order_qty', 'حداکثر تعداد را وارد کنید.')
                elif min_qty and min_qty > max_qty:
                    self.add_error('max_order_qty', 'حداکثر نباید از حداقل کمتر باشد.')

            if 'daily_capacity' not in self.errors and not capacity:
                self.add_error('daily_capacity', 'ظرفیت روزانه را وارد کنید (حداقل ۱).')

        # ───── قیمت ─────
        pricing_type = cleaned.get('pricing_type') or Product.PricingType.FIXED

        if pricing_type == Product.PricingType.NEGOTIABLE:
            if stock and stock > 0:
                self.add_error('pricing_type', 'اگر موجودی آماده دارید، قیمت باید مشخص باشد.')
            cleaned['price'] = None
        elif 'price' not in self.errors and not price:
            self.add_error('price', 'چون قیمت مشخص است، باید قیمت را وارد کنید.')

        # ───── بسته‌بندی هدیه و سوغاتی ─────
        if cleaned.get('supports_gift_packaging'):
            fee = cleaned.get('gift_packaging_fee')
            if fee is None and 'gift_packaging_fee' not in self.errors:
                self.add_error(
                    'gift_packaging_fee',
                    'هزینهٔ بسته‌بندی را وارد کنید. اگر رایگان است، ۰ بنویسید.'
                )
        else:
            cleaned['gift_packaging_fee'] = 0

        return cleaned