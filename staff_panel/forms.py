"""فرم‌های ثبت فروشنده، محصول و سفارش توسط مدیر در پنل مدیریت."""

from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError
from django.forms import formset_factory

from cart.models import CartItem
from core.models import PlatformSetting
from locations.models import City
from products.forms import ProductVariantForm
from products.models import Product, ProductAttribute, ProductVariant
from sellers.models import SellerProfile
from sellers.models import validate_national_code
from users.forms import DIGITS
from users.models import phone_validator
from users.password_validation import PASSWORD_HINT

User = get_user_model()

INPUT = 'w-full rounded-xl border border-line bg-white px-4 py-3 text-sm text-ink outline-none focus:border-primary'
AREA = INPUT + ' leading-7'


def _digits(value):
    return str(value or '').translate(DIGITS).strip()


def _styled(form):
    for field in form.fields.values():
        widget = field.widget

        if isinstance(widget, (forms.CheckboxInput, forms.RadioSelect, forms.FileInput)):
            continue

        widget.attrs.setdefault('class', AREA if isinstance(widget, forms.Textarea) else INPUT)


def _city_field(**kwargs):
    field = forms.ModelChoiceField(
        queryset=City.objects.select_related('province').order_by('province__name', 'name'),
        label='شهر',
        error_messages={'required': 'شهر را انتخاب کنید.'},
        **kwargs,
    )
    field.empty_label = 'انتخاب شهر'
    return field


class PaymentMethodForm(forms.Form):
    """روش پرداخت خریداران؛ درستی شماره‌ها در staff_panel.services.set_payment_method بررسی می‌شود."""

    payment_method = forms.ChoiceField(
        label='روش پرداخت خریداران',
        choices=PlatformSetting.PaymentMethod.choices,
        widget=forms.RadioSelect,
        error_messages={'required': 'روش پرداخت را انتخاب کنید.'},
    )
    card_number = forms.CharField(
        label='شماره کارت ۱۶ رقمی',
        max_length=30,
        required=False,
        widget=forms.TextInput(attrs={'inputmode': 'numeric', 'dir': 'ltr', 'autocomplete': 'off'}),
    )
    card_owner = forms.CharField(label='نام صاحب کارت', max_length=100, required=False)
    card_bank = forms.CharField(
        label='نام بانک (اختیاری)',
        max_length=50,
        required=False,
        widget=forms.TextInput(attrs={'placeholder': 'مثلاً: بانک ملت'}),
    )
    card_iban = forms.CharField(
        label='شبای همین حساب (اختیاری)',
        max_length=40,
        required=False,
        widget=forms.TextInput(attrs={'dir': 'ltr', 'autocomplete': 'off', 'placeholder': 'IR...'}),
        help_text='برای سفارش‌هایی که از سقف روزانه‌ی کارت‌به‌کارت بیشترند.',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _styled(self)


class AccountFieldsForm(forms.Form):
    """شماره موبایل؛ اگر حساب نداشته باشد، نام و رمز عبور هم برای ساخت حساب لازم است."""

    phone_number = forms.CharField(
        label='شماره موبایل',
        max_length=11,
        widget=forms.TextInput(attrs={'inputmode': 'numeric', 'placeholder': '09123456789', 'dir': 'ltr'}),
        error_messages={'required': 'شماره موبایل را وارد کنید.'},
    )
    first_name = forms.CharField(label='نام', max_length=150, required=False)
    last_name = forms.CharField(label='نام خانوادگی', max_length=150, required=False)
    password = forms.CharField(
        label='رمز عبور (فقط برای حساب تازه)',
        required=False,
        strip=False,
        help_text=PASSWORD_HINT + ' رمز را به خود او بدهید تا بعداً عوضش کند.',
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
    )

    def clean_phone_number(self):
        phone = _digits(self.cleaned_data.get('phone_number'))
        phone_validator(phone)
        return phone

    def resolve_account(self, cleaned):
        """کاربر موجود را پیدا می‌کند یا اطلاعات حساب تازه را بررسی می‌کند."""

        phone = cleaned.get('phone_number')

        if not phone:
            return None

        user = User.objects.filter(phone_number=phone).first()

        if user is not None:
            if not user.is_active:
                self.add_error('phone_number', 'حساب این شماره غیرفعال است؛ اول از بخش «کاربران» فعالش کنید.')
            return user

        for name, label in (('first_name', 'نام'), ('last_name', 'نام خانوادگی')):
            if not (cleaned.get(name) or '').strip():
                self.add_error(name, f'این شماره در چارسو حساب ندارد؛ {label} را برای ساخت حساب بنویسید.')

        password = cleaned.get('password') or ''

        if not password:
            self.add_error('password', 'این شماره در چارسو حساب ندارد؛ یک رمز عبور برای ساخت حساب بگذارید.')
        else:
            candidate = User(
                phone_number=phone,
                username=phone,
                first_name=(cleaned.get('first_name') or '').strip(),
                last_name=(cleaned.get('last_name') or '').strip(),
            )

            try:
                password_validation.validate_password(password, candidate)
            except ValidationError as exc:
                self.add_error('password', exc)

        return None


# --------------------------------------------------
# فروشنده
# --------------------------------------------------

class StaffSellerForm(AccountFieldsForm):
    """فروشگاه تازه، از همان ابتدا تأییدشده."""

    shop_name = forms.CharField(
        label='نام فروشگاه',
        max_length=150,
        error_messages={'required': 'نام فروشگاه را وارد کنید.'},
    )
    national_code = forms.CharField(
        label='کد ملی فروشنده',
        max_length=10,
        widget=forms.TextInput(attrs={'inputmode': 'numeric', 'dir': 'ltr'}),
        error_messages={'required': 'کد ملی را وارد کنید.'},
    )
    city = _city_field()
    address = forms.CharField(label='آدرس محل فعالیت (اختیاری)', required=False, widget=forms.Textarea(attrs={'rows': 2}))
    description = forms.CharField(label='درباره‌ی فروشگاه (اختیاری)', required=False, widget=forms.Textarea(attrs={'rows': 3}))
    accepts_custom_orders = forms.BooleanField(label='سفارش اختصاصی هم می‌پذیرد', required=False)
    sample_photo = forms.ImageField(label='عکس نمونه‌ی کار (اختیاری)', required=False)

    shipping_name = forms.CharField(
        label='روش ارسال (اختیاری)',
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={'placeholder': 'مثلاً: پست پیشتاز'}),
    )
    shipping_cost = forms.CharField(
        label='هزینه‌ی ارسال (تومان)',
        required=False,
        widget=forms.TextInput(attrs={'inputmode': 'numeric', 'placeholder': 'برای رایگان ۰ بنویسید'}),
    )
    is_accepting_orders = forms.BooleanField(
        label='از همین حالا سفارش بپذیرد',
        required=False,
        help_text='فقط وقتی روش ارسال تعریف شده باشد.',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _styled(self)

    def clean_national_code(self):
        code = _digits(self.cleaned_data.get('national_code'))
        validate_national_code(code)

        if SellerProfile.objects.filter(national_code=code, is_deleted=False).exists():
            raise ValidationError('با این کد ملی قبلاً فروشگاه ثبت شده است.')

        return code

    def clean_shop_name(self):
        return ' '.join(self.cleaned_data['shop_name'].split())

    def clean_sample_photo(self):
        photo = self.cleaned_data.get('sample_photo')

        if photo and photo.size > 5 * 1024 * 1024:
            raise ValidationError('حجم عکس باید کمتر از ۵ مگابایت باشد.')

        return photo

    def clean_shipping_cost(self):
        raw = _digits(self.cleaned_data.get('shipping_cost')).replace(',', '').replace('٬', '')

        if not raw:
            return None

        if not raw.isdigit():
            raise ValidationError('هزینه را به‌صورت عدد بنویسید.')

        return int(raw)

    def clean(self):
        cleaned = super().clean()
        phone = cleaned.get('phone_number')
        user = self.resolve_account(cleaned)

        if user is not None and SellerProfile.objects.filter(user=user, is_deleted=False).exists():
            self.add_error('phone_number', 'این کاربر همین حالا فروشگاه دارد.')

        if phone and SellerProfile.objects.filter(contact_phone=phone).exclude(user=user).exists():
            self.add_error('phone_number', 'این شماره، شماره‌ی تماس فروشگاه دیگری است.')

        name = (cleaned.get('shipping_name') or '').strip()
        cost = cleaned.get('shipping_cost')

        if name and cost is None:
            self.add_error('shipping_cost', 'هزینه‌ی ارسال را بنویسید (برای رایگان ۰).')
        elif cost is not None and not name:
            self.add_error('shipping_name', 'نام روش ارسال را بنویسید.')

        if cleaned.get('is_accepting_orders') and not name:
            self.add_error('is_accepting_orders', 'برای پذیرش سفارش، یک روش ارسال تعریف کنید.')

        cleaned['existing_user'] = user
        return cleaned


# --------------------------------------------------
# محصول
# --------------------------------------------------

class ProductSellerForm(forms.Form):
    """فروشگاهی که مدیر برایش محصول ثبت می‌کند (بالای جادوی افزودن محصول)."""

    seller = forms.ModelChoiceField(
        queryset=SellerProfile.objects.filter(
            status=SellerProfile.Status.APPROVED,
            is_deleted=False,
        ).order_by('shop_name'),
        label='فروشگاه',
        error_messages={
            'required': 'فروشگاه صاحب محصول را انتخاب کنید.',
            'invalid_choice': 'این فروشگاه پیدا نشد یا تأییدشده نیست.',
        },
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields['seller']
        field.empty_label = 'انتخاب فروشگاه'
        field.label_from_instance = lambda seller: f'{seller.shop_name} ({seller.user.phone_number})'
        field.queryset = field.queryset.select_related('user')
        field.widget.attrs['class'] = INPUT


# --------------------------------------------------
# سفارش
# --------------------------------------------------

def orderable_variants():
    return (
        ProductVariant.objects
        .filter(
            is_active=True,
            is_deleted=False,
            product__status=Product.Status.APPROVED,
            product__is_deleted=False,
            product__seller__status=SellerProfile.Status.APPROVED,
            product__seller__is_deleted=False,
            product__seller__is_accepting_orders=True,
        )
        .select_related('product__seller', 'inventory')
        .order_by('product__seller__shop_name', 'product__title', 'id')
    )


class VariantChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, variant):
        parts = [variant.product.seller.shop_name, variant.product.title]

        if variant.title:
            parts.append(variant.title)

        offers = []

        if variant.has_stock:
            offers.append(f'آماده: {variant.ready_quantity} · {variant.stock_price:,} تومان')

        if variant.accepts_preorders and variant.preorder_pricing_type == ProductVariant.PricingType.FIXED:
            offers.append(f'ساخت: {variant.preorder_price:,} تومان')

        return ' — '.join(parts) + (f' ({" | ".join(offers)})' if offers else '')


class StaffOrderItemForm(forms.Form):
    variant = VariantChoiceField(queryset=ProductVariant.objects.none(), required=False, label='محصول')
    supply_type = forms.ChoiceField(
        label='نوع',
        required=False,
        choices=[
            (CartItem.SupplyType.STOCK, 'محصول آماده'),
            (CartItem.SupplyType.PREORDER, 'سفارش ساخت (قیمت ثابت)'),
        ],
        initial=CartItem.SupplyType.STOCK,
    )
    quantity = forms.IntegerField(label='تعداد', min_value=1, initial=1, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['variant'].queryset = orderable_variants()
        self.fields['variant'].empty_label = '— انتخاب محصول —'
        _styled(self)
        self.fields['quantity'].widget.attrs.update({'class': INPUT, 'inputmode': 'numeric'})

    def clean(self):
        cleaned = super().clean()
        variant = cleaned.get('variant')

        if not variant:
            return cleaned

        quantity = cleaned.get('quantity') or 0

        if quantity < 1:
            self.add_error('quantity', 'تعداد را بنویسید.')

        cleaned['supply_type'] = cleaned.get('supply_type') or CartItem.SupplyType.STOCK

        if cleaned['supply_type'] == CartItem.SupplyType.STOCK:
            if not variant.has_stock:
                self.add_error('supply_type', 'این محصول آماده نیست؛ «سفارش ساخت» را انتخاب کنید.')
        elif not variant.fixed_preorder_open:
            if variant.ready_quantity > 0:
                self.add_error('supply_type', 'این محصول آماده موجود است؛ «محصول آماده» را انتخاب کنید.')
            else:
                self.add_error('supply_type', 'این محصول سفارش ساخت با قیمت ثابت ندارد.')

        return cleaned


StaffOrderItemFormSet = formset_factory(StaffOrderItemForm, extra=4, max_num=8)


class StaffOrderForm(AccountFieldsForm):
    """مشتری، آدرس و پرداخت سفارشی که مدیر ثبت می‌کند."""

    city = _city_field()
    address = forms.CharField(
        label='آدرس کامل',
        widget=forms.Textarea(attrs={'rows': 2, 'placeholder': 'استان، خیابان، کوچه و ...'}),
        error_messages={'required': 'آدرس کامل را بنویسید.'},
    )
    postal_code = forms.CharField(
        label='کد پستی',
        max_length=12,
        widget=forms.TextInput(attrs={'inputmode': 'numeric', 'dir': 'ltr', 'placeholder': 'کد پستی ۱۰ رقمی'}),
        error_messages={'required': 'کد پستی را وارد کنید.'},
    )
    plaque = forms.CharField(label='پلاک', max_length=20, required=False)
    unit = forms.CharField(label='واحد', max_length=20, required=False)

    payment = forms.ChoiceField(
        label='پرداخت',
        widget=forms.RadioSelect,
        initial='unpaid',
        choices=[
            ('unpaid', 'مشتری خودش در سایت پرداخت کند'),
            ('paid', 'پرداخت بیرون از سایت انجام شده (مثلاً کارت به کارت)'),
        ],
        error_messages={'required': 'روش پرداخت را انتخاب کنید.'},
    )
    payment_reference = forms.CharField(
        label='کد پیگیری پرداخت',
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={'dir': 'ltr'}),
    )
    customer_note = forms.CharField(label='توضیح سفارش (اختیاری)', required=False, widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _styled(self)

    def clean_postal_code(self):
        code = _digits(self.cleaned_data.get('postal_code')).replace(' ', '').replace('-', '')

        if not code.isdigit() or len(code) != 10:
            raise ValidationError('کد پستی باید ۱۰ رقم باشد.')

        return code

    def clean(self):
        cleaned = super().clean()
        cleaned['existing_user'] = self.resolve_account(cleaned)

        if cleaned.get('payment') == 'paid' and not (cleaned.get('payment_reference') or '').strip():
            self.add_error('payment_reference', 'کد پیگیری یا شماره‌ی تراکنش پرداخت را بنویسید.')

        return cleaned



# --------------------------------------------------
# ویژگی‌ها و تنوع‌ها
# --------------------------------------------------

TYPE_HELP = (
    'متن: هر نوشته‌ای · عدد صحیح و اعشاری: مثل وزن یا ابعاد · بله یا خیر: مثل «بدون شکر» · '
    'انتخاب از گزینه‌ها: فهرست ثابت، مثل رنگ‌ها یا اندازه‌ها.'
)


class AttributeForm(forms.Form):
    name = forms.CharField(
        label='نام ویژگی',
        max_length=100,
        widget=forms.TextInput(attrs={'placeholder': 'مثلاً رنگ، اندازه، وزن یا طعم'}),
        error_messages={'required': 'نام ویژگی را بنویسید.'},
    )
    data_type = forms.ChoiceField(
        label='نوع مقدار',
        choices=ProductAttribute.DataType.choices,
        help_text=TYPE_HELP,
    )
    is_active = forms.BooleanField(
        label='فعال (در فرم محصولات و صفحه‌ی محصول نمایش داده شود)',
        required=False,
        initial=True,
    )

    def __init__(self, *args, lock_type=False, **kwargs):
        super().__init__(*args, **kwargs)

        if lock_type:
            self.fields['data_type'].disabled = True
            self.fields['data_type'].help_text = 'این ویژگی به دسته‌بندی وصل است و نوعش عوض نمی‌شود.'

        _styled(self)


class AttachAttributeForm(forms.Form):
    """افزودن یک ویژگی موجود، یا ساخت ویژگی تازه، به یک دسته."""

    attribute = forms.ModelChoiceField(
        label='ویژگی موجود',
        queryset=ProductAttribute.objects.none(),
        required=False,
        empty_label='انتخاب از ویژگی‌های تعریف‌شده',
    )
    new_name = forms.CharField(
        label='یا ویژگی تازه',
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={'placeholder': 'نام ویژگی تازه'}),
    )
    new_type = forms.ChoiceField(
        label='نوع ویژگی تازه',
        choices=[('', 'نوع مقدار')] + list(ProductAttribute.DataType.choices),
        required=False,
    )
    is_variant = forms.BooleanField(
        label='سازنده‌ی تنوع است',
        required=False,
        help_text='مثل رنگ یا اندازه: برای هر تنوع محصول جدا ثبت می‌شود. بقیه‌ی ویژگی‌ها یک بار برای کل محصول پر می‌شوند.',
    )
    is_required = forms.BooleanField(label='پر کردنش الزامی است', required=False)

    def __init__(self, *args, category, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['attribute'].queryset = (
            ProductAttribute.objects
            .exclude(category_attributes__category=category)
            .order_by('name')
        )
        self.fields['attribute'].label_from_instance = (
            lambda item: f'{item.name} ({item.get_data_type_display()}){"" if item.is_active else " · غیرفعال"}'
        )
        _styled(self)

    def clean(self):
        cleaned = super().clean()
        attribute = cleaned.get('attribute')
        new_name = ' '.join((cleaned.get('new_name') or '').split())

        if attribute and new_name:
            raise ValidationError('یا یک ویژگی موجود انتخاب کنید یا نام ویژگی تازه را بنویسید، نه هر دو.')

        if not attribute and not new_name:
            raise ValidationError('یک ویژگی موجود انتخاب کنید یا نام ویژگی تازه را بنویسید.')

        if new_name and not cleaned.get('new_type'):
            self.add_error('new_type', 'نوع ویژگی تازه را انتخاب کنید.')

        cleaned['new_name'] = new_name
        return cleaned


class StaffVariantForm(ProductVariantForm):
    """تنظیمات فروش یک تنوع به‌اضافه‌ی عنوانش؛ برای افزودن و ویرایش تنوع در پنل مدیریت."""

    class Meta(ProductVariantForm.Meta):
        fields = ['title', *ProductVariantForm.Meta.fields]
        labels = {**ProductVariantForm.Meta.labels, 'title': 'عنوان تنوع'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        title = self.fields['title']
        title.required = False
        title.widget.attrs['placeholder'] = 'مثلاً «یک کیلویی» یا «قرمز، سایز ۳۸»'
        title.help_text = 'اگر خالی بماند، از ویژگی‌های همین تنوع ساخته می‌شود.'
        self.fields['stock_quantity'].help_text = 'کل موجودی انبار؛ تغییرش در تاریخچه‌ی موجودی ثبت می‌شود.'
        _styled(self)
