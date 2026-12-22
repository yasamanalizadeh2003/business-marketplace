

from django import forms

from .models import (
    Category,
    Product,
    ProductVariant,
    Inventory,
    CategoryAttribute,
    ProductAttributeValue,
)


class PersianIntegerField(forms.IntegerField):
    """پذیرش ارقام فارسی و عربی."""

    def to_python(self, value):
        if isinstance(value, str):
            value = value.translate(str.maketrans(
                '۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩',
                '01234567890123456789',
            ))
        return super().to_python(value)


class ProductForm(forms.ModelForm):


    class Meta:
        model = Product
        fields = [
            'title',
            'category',
            'description',
            'supports_gift_packaging',
            'gift_packaging_fee',
        ]
        widgets = {
            'category': forms.RadioSelect(),
            'description': forms.Textarea(attrs={'rows': 4}),
            'gift_packaging_fee': forms.TextInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['category'].queryset = Category.objects.filter(
            is_active=True,
            is_deleted=False,
        ).order_by('name')

        self.fields['category'].empty_label = None
        self.fields['description'].required = False
        self.fields['gift_packaging_fee'].required = False

        self.fields['title'].error_messages['required'] = (
            'اسم محصول را وارد کنید.'
        )

        self.fields['category'].error_messages.update({
            'required': 'یک دسته‌بندی انتخاب کنید.',
            'invalid_choice': 'دسته‌بندی انتخاب‌شده معتبر نیست.',
        })

        self.fields['gift_packaging_fee'].error_messages.update({
            'invalid': 'یک عدد معتبر وارد کنید.',
            'min_value': 'هزینه بسته‌بندی نمی‌تواند منفی باشد.',
            'max_value': 'هزینه بسته‌بندی بیش از حد مجاز است.',
        })

    def clean(self):
        cleaned = super().clean()

        supports_gift = cleaned.get('supports_gift_packaging')
        fee = cleaned.get('gift_packaging_fee')

        if supports_gift:
            if fee is None and 'gift_packaging_fee' not in self.errors:
                self.add_error(
                    'gift_packaging_fee',
                    'هزینه بسته‌بندی را وارد کنید. '
                    'اگر رایگان است، ۰ بنویسید.',
                )
        else:
            cleaned['gift_packaging_fee'] = 0

        return cleaned


class ProductAttributeForm(forms.Form):
    """
    فرم پویا برای دریافت ویژگی‌های توصیفی محصول.
    ویژگی‌ها بر اساس دسته‌بندی انتخاب‌شده ساخته می‌شوند.
    VariantAttributeForm همین فرم است برای ویژگی‌های سازنده‌ی تنوع (مثل رنگ یا اندازه).
    """

    for_variants = False

    INPUT_CLASS = (
        'w-full rounded-xl border border-[#ECE6DE] bg-white '
        'px-4 py-3 text-sm text-ink outline-none transition '
        'focus:border-primary focus:ring-2 focus:ring-primary/10'
    )

    TEXTAREA_CLASS = (
        'w-full rounded-xl border border-[#ECE6DE] bg-white '
        'px-4 py-3 text-sm text-ink outline-none transition '
        'focus:border-primary focus:ring-2 focus:ring-primary/10 '
        'resize-y'
    )

    def __init__(
        self,
        *args,
        category=None,
        product=None,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.category = category
        self.product = product
        self.category_attributes = []

        if not category:
            return

        self.category_attributes = list(
            CategoryAttribute.objects
            .filter(
                category=category,
                is_variant=self.for_variants,
                attribute__is_active=True,
            )
            .select_related('attribute')
            .prefetch_related('options')
            .order_by('sort_order', 'id')
        )

        existing_values = self.existing_values()

        for category_attribute in self.category_attributes:
            attribute = category_attribute.attribute
            field_name = f'attribute_{category_attribute.id}'
            existing = existing_values.get(category_attribute.id)

            initial = None

            if existing:
                if attribute.data_type == 'TEXT':
                    initial = existing.value_text

                elif attribute.data_type == 'INTEGER':
                    initial = existing.value_integer

                elif attribute.data_type == 'DECIMAL':
                    initial = existing.value_decimal

                elif attribute.data_type == 'BOOLEAN':
                    initial = existing.value_boolean

                elif attribute.data_type == 'OPTION':
                    initial = existing.option_id

            field_kwargs = {
                'label': attribute.name,
                'required': category_attribute.is_required,
                'initial': initial,
            }

            if attribute.data_type == 'TEXT':
                field = forms.CharField(
                    **field_kwargs,
                    widget=forms.Textarea(
                        attrs={
                            'rows': 3,
                            'class': self.TEXTAREA_CLASS,
                            'placeholder': f'{attribute.name} را وارد کنید',
                        }
                    ),
                )

            elif attribute.data_type == 'INTEGER':
                field = PersianIntegerField(
                    **field_kwargs,
                    widget=forms.NumberInput(
                        attrs={
                            'class': self.INPUT_CLASS,
                            'placeholder': 'عدد صحیح وارد کنید',
                        }
                    ),
                )

            elif attribute.data_type == 'DECIMAL':
                field = forms.DecimalField(
                    **field_kwargs,
                    max_digits=12,
                    decimal_places=3,
                    widget=forms.NumberInput(
                        attrs={
                            'class': self.INPUT_CLASS,
                            'step': 'any',
                            'placeholder': f'{attribute.name} را وارد کنید',
                        }
                    ),
                )

            elif attribute.data_type == 'BOOLEAN':
                field = forms.NullBooleanField(
                    **field_kwargs,
                    widget=forms.NullBooleanSelect(
                        attrs={
                            'class': self.INPUT_CLASS,
                        }
                    ),
                )

            elif attribute.data_type == 'OPTION':
                field = forms.ModelChoiceField(
                    queryset=category_attribute.options.filter(
                        is_active=True,
                    ).order_by('sort_order', 'id'),
                    empty_label='انتخاب کنید',
                    **field_kwargs,
                    widget=forms.Select(
                        attrs={
                            'class': self.INPUT_CLASS,
                        }
                    ),
                )

            else:
                continue

            self.fields[field_name] = field

    def get_values(self):
        """
        آماده‌سازی مقادیر معتبر برای ذخیره در ProductAttributeValue.
        """

        values = []

        for category_attribute in self.category_attributes:
            field_name = f'attribute_{category_attribute.id}'
            value = self.cleaned_data.get(field_name)

            if value is None or value == '':
                continue

            data = {
                'category_attribute': category_attribute,
                'value_text': None,
                'value_integer': None,
                'value_decimal': None,
                'value_boolean': None,
                'option': None,
            }

            data_type = category_attribute.attribute.data_type

            if data_type == 'TEXT':
                data['value_text'] = value

            elif data_type == 'INTEGER':
                data['value_integer'] = value

            elif data_type == 'DECIMAL':
                data['value_decimal'] = value

            elif data_type == 'BOOLEAN':
                data['value_boolean'] = value

            elif data_type == 'OPTION':
                data['option'] = value

            values.append(data)

        return values

    def existing_values(self):
        """مقدارهای ذخیره‌شده‌ی قبلی، برای پر کردن فرم ویرایش."""

        if self.product and self.product.pk:
            return {
                item.category_attribute_id: item
                for item in self.product.attribute_values.all()
            }

        return {}


class VariantAttributeForm(ProductAttributeForm):
    """مقدار ویژگی‌های سازنده‌ی تنوع (مثل رنگ یا اندازه) برای یک تنوع محصول."""

    for_variants = True

    def __init__(self, *args, category=None, variant=None, **kwargs):
        self.variant = variant
        super().__init__(*args, category=category, **kwargs)

    def existing_values(self):
        if self.variant is not None and self.variant.pk:
            return {
                item.category_attribute_id: item
                for item in self.variant.attribute_values.all()
            }

        return {}


class ProductVariantForm(forms.ModelForm):
    """
    تنظیمات فروش یک تنوع محصول.

    مقدار موجودی اولیه در این فرم دریافت می‌شود،
    اما در مدل Inventory ذخیره خواهد شد.
    """

    stock_quantity = PersianIntegerField(
        required=False,
        min_value=0,
        label='تعداد موجودی آماده',
        error_messages={
            'min_value': 'موجودی نمی‌تواند منفی باشد.',
            'invalid': 'تعداد موجودی را به‌صورت عدد وارد کنید.',
        },
    )

    # قیمت‌ها در مدل BigIntegerField هستند؛ بنابراین عدد صحیح می‌گیریم.
    stock_price = PersianIntegerField(
        required=False,
        min_value=1,
        label='قیمت هر واحد آماده (تومان)',
        error_messages={
            'min_value': 'قیمت باید بیشتر از صفر باشد.',
            'invalid': 'قیمت را به‌صورت عدد صحیح وارد کنید.',
        },
    )

    preorder_price = PersianIntegerField(
        required=False,
        min_value=1,
        label='قیمت هر واحد سفارشی (تومان)',
        error_messages={
            'min_value': 'قیمت باید بیشتر از صفر باشد.',
            'invalid': 'قیمت را به‌صورت عدد صحیح وارد کنید.',
        },
    )

    preparation_days = PersianIntegerField(
        required=False,
        min_value=1,
        label='مدت آماده‌سازی (روز)',
    )
    daily_preorder_capacity = PersianIntegerField(
    required=False,
    min_value=1,
    label='ظرفیت تولید روزانه',
    error_messages={
        'min_value': 'ظرفیت باید بیشتر از صفر باشد.',
        'invalid': 'ظرفیت را به‌صورت عدد وارد کنید.',
    },
)

    preorder_min_qty = PersianIntegerField(
        required=False,
        min_value=1,
        label='حداقل تعداد سفارش سفارشی',
    )

    preorder_max_qty = PersianIntegerField(
        required=False,
        min_value=1,
        label='حداکثر تعداد سفارش سفارشی',
    )

    class Meta:
        model = ProductVariant
        fields = [
            'unit',
            'has_stock',
            'stock_price',
            'accepts_preorders',
            'preorder_pricing_type',
            'preorder_price',
            'preparation_days',
            'daily_preorder_capacity',
            'preorder_min_qty',
            'preorder_max_qty',
        ]

        widgets = {
            'unit': forms.Select(),
            'preorder_pricing_type': forms.Select(),
        }

        labels = {
            'unit': 'واحد فروش',
            'has_stock': 'موجودی آماده دارم',
            'accepts_preorders': 'سفارش سفارشی می‌پذیرم',
            'preorder_pricing_type': 'روش قیمت‌گذاری سفارش سفارشی',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['unit'].empty_label = None

        self.fields['preorder_pricing_type'].required = False
        self.fields['has_stock'].required = False
        self.fields['accepts_preorders'].required = False

        # در ویرایش، موجودی از Inventory خوانده می‌شود.
        if self.instance and self.instance.pk:
            try:
                inventory = self.instance.inventory
            except Inventory.DoesNotExist:
                inventory = None

            if inventory is not None:
                self.fields['stock_quantity'].initial = (
                    inventory.stock_quantity
                )

    def clean(self):
        cleaned = super().clean()

        has_stock = cleaned.get('has_stock')
        accepts_preorders = cleaned.get('accepts_preorders')
        product = self.instance.product

        
        if not has_stock and not accepts_preorders:
            raise forms.ValidationError(
                'حداقل یکی از روش‌های فروش موجودی آماده یا سفارش سفارشی را فعال کنید.'
            )

        # موجودی آماده
        if has_stock:
            if cleaned.get('stock_price') is None:
                self.add_error(
                    'stock_price',
                    'قیمت محصول آماده را وارد کنید.',
                )

            if cleaned.get('stock_quantity') is None:
                self.add_error(
                    'stock_quantity',
                    'تعداد موجودی آماده را وارد کنید.',
                )
        else:
            cleaned['stock_price'] = None
            cleaned['stock_quantity'] = 0

        # سفارش سفارشی
        if accepts_preorders:
            pricing_type = cleaned.get('preorder_pricing_type')
            if cleaned.get('daily_preorder_capacity') is None:
                self.add_error(
                    'daily_preorder_capacity',
                    'ظرفیت تولید روزانه را وارد کنید.',
                )

            if not pricing_type:
                self.add_error(
                    'preorder_pricing_type',
                    'روش قیمت‌گذاری سفارش سفارشی را انتخاب کنید.',
                )

            if cleaned.get('preparation_days') is None:
                self.add_error(
                    'preparation_days',
                    'مدت آماده‌سازی را وارد کنید.',
                )

            if pricing_type == ProductVariant.PricingType.FIXED:
                if cleaned.get('preorder_price') is None:
                    self.add_error(
                        'preorder_price',
                        'قیمت سفارش سفارشی را وارد کنید.',
                    )

            elif pricing_type == ProductVariant.PricingType.NEGOTIABLE:
                cleaned['preorder_price'] = None

            min_qty = cleaned.get('preorder_min_qty')
            max_qty = cleaned.get('preorder_max_qty')

            # قید دیتابیس وقتی حداکثر تعیین شده، حداقل را هم لازم دارد.
            if max_qty is not None and min_qty is None:
                min_qty = 1
                cleaned['preorder_min_qty'] = 1

            if (
                min_qty is not None
                and max_qty is not None
                and min_qty > max_qty
            ):
                self.add_error(
                    'preorder_max_qty',
                    'حداکثر تعداد نباید از حداقل تعداد کمتر باشد.',
                )

        else:
            cleaned['preorder_pricing_type'] = None
            cleaned['preorder_price'] = None
            cleaned['preparation_days'] = None
            cleaned['preorder_min_qty'] = None
            cleaned['preorder_max_qty'] = None
            cleaned['daily_preorder_capacity'] = None

        return cleaned
