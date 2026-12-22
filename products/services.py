
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction

from .models import (
    Product,
    ProductVariant,
    Inventory,
    InventoryMovement,
    ProductAttributeValue,
    VariantAttributeValue,
    attribute_display_value,
)


def _save_product_attributes(product, attribute_values):
    """
    ذخیره ویژگی‌های توصیفی محصول.
    مقادیر قبلی با مقادیر جدید فرم جایگزین می‌شوند.
    """

    ProductAttributeValue.objects.filter(
        product=product
    ).delete()

    for value_data in attribute_values:
        data = dict(value_data)

        category_attribute = data.pop('category_attribute')

        attribute_value = ProductAttributeValue(
            product=product,
            category_attribute=category_attribute,
            **data,
        )

        attribute_value.full_clean()
        attribute_value.save()


@transaction.atomic
def create_product(
    *,
    product,
    variant_data,
    stock_quantity=0,
    attribute_values=None,
    created_by=None,
):
    """
    ساخت محصول، ویژگی‌ها، تنوع پیش‌فرض و موجودی اولیه به‌صورت اتمیک.
    """

    product.full_clean()
    product.save()

    _save_product_attributes(
        product,
        attribute_values or [],
    )

    variant_data = dict(variant_data)
    stock_quantity = variant_data.pop(
        'stock_quantity',
        stock_quantity,
    )

    variant = ProductVariant(
        product=product,
        is_default=True,
        **variant_data,
    )

    variant.full_clean()
    variant.save()

    if variant.has_stock:
        if stock_quantity < 0:
            raise ValidationError(
                'موجودی نمی‌تواند منفی باشد.'
            )

        inventory = Inventory(
            variant=variant,
            stock_quantity=stock_quantity,
            reserved_quantity=0,
        )

        inventory.full_clean()
        inventory.save()

        if stock_quantity > 0:
            InventoryMovement.objects.create(
                inventory=inventory,
                movement_type=InventoryMovement.MovementType.INCOMING,
                stock_delta=stock_quantity,
                reserved_delta=0,
                stock_before=0,
                stock_after=stock_quantity,
                reserved_before=0,
                reserved_after=0,
                reason='ثبت موجودی اولیه هنگام ایجاد محصول',
                created_by=created_by,
            )

    return product


# تغییر این فیلدها در محصول تأییدشده، آن را برای بررسی دوباره می‌فرستد.
# قیمت، موجودی و هزینه بسته‌بندی چنین اثری ندارند.
REVIEW_FIELDS = ('title', 'description', 'category_id')


def _apply_review_rules(product, current, *, content_changed):
    """
    وضعیت محصول بعد از ویرایش فروشنده:
    - محصول ردشده با هر ویرایشی دوباره برای بررسی فرستاده می‌شود.
    - محصول تأییدشده یا غیرفعال، اگر محتوایش (عنوان، توضیحات، دسته یا عکس)
      عوض شود، دوباره بررسی می‌شود.
    """

    if not getattr(settings, 'PRODUCT_EDIT_REQUIRES_REVIEW', True):
        return

    status = current.status

    if status == Product.Status.REJECTED or (
        content_changed
        and status in (Product.Status.APPROVED, Product.Status.INACTIVE)
    ):
        product.status = Product.Status.PENDING
        product.rejection_reason = ''


@transaction.atomic
def update_product(
    *,
    product,
    product_data,
    variant_data,
    stock_quantity,
    attribute_values=None,
    created_by=None,
    has_new_images=False,
):
    """
    ویرایش محصول، ویژگی‌ها و تنوع پیش‌فرض.
    تغییر موجودی از طریق ثبت تاریخچه انجام می‌شود.
    """

    # نسخه فعلی محصول با قفل خوانده می‌شود تا وضعیتی که مدیر در همین فاصله
    # تغییر داده با مقدار قدیمی فرم بازنویسی نشود.
    current = Product.objects.select_for_update().get(pk=product.pk)

    variant = (
        ProductVariant.objects
        .select_for_update()
        .get(
            product=product,
            is_default=True,
            is_deleted=False,
        )
    )

    for field, value in product_data.items():
        setattr(product, field, value)

    product.status = current.status
    product.rejection_reason = current.rejection_reason
    product._loaded_status = current.status
    product._changed_by = created_by

    content_changed = has_new_images or any(
        getattr(current, field) != getattr(product, field)
        for field in REVIEW_FIELDS
    )

    _apply_review_rules(product, current, content_changed=content_changed)

    product.full_clean()
    product.save(update_fields=[*product_data.keys(), 'status', 'rejection_reason'])

    _save_product_attributes(
        product,
        attribute_values or [],
    )

    variant_data = dict(variant_data)
    stock_quantity = variant_data.pop(
        'stock_quantity',
        stock_quantity,
    )

    for field, value in variant_data.items():
        setattr(variant, field, value)

    variant.full_clean()
    variant.save()

    _sync_inventory(
        variant,
        stock_quantity,
        created_by=created_by,
        reason='اصلاح موجودی هنگام ویرایش محصول',
    )

    return product


def _sync_inventory(variant, stock_quantity, *, created_by, reason):
    """
    موجودی آماده‌ی یک تنوع را با عدد تازه هماهنگ می‌کند؛ هر تغییر در تاریخچه‌ی
    موجودی ثبت می‌شود. تنوعی که فروش آماده ندارد، نباید موجودی یا رزرو داشته باشد.
    """

    inventory = (
        Inventory.objects
        .select_for_update()
        .filter(variant=variant)
        .first()
    )

    if variant.has_stock:
        if inventory is None:
            inventory = Inventory.objects.create(
                variant=variant,
                stock_quantity=0,
                reserved_quantity=0,
            )

        if stock_quantity < inventory.reserved_quantity:
            raise ValidationError(
                'موجودی جدید نمی‌تواند کمتر از موجودی رزروشده باشد.'
            )

        if stock_quantity != inventory.stock_quantity:
            before = inventory.stock_quantity
            delta = stock_quantity - before

            inventory.stock_quantity = stock_quantity
            inventory.full_clean()
            inventory.save()

            InventoryMovement.objects.create(
                inventory=inventory,
                movement_type=(
                    InventoryMovement.MovementType.INCOMING
                    if delta > 0
                    else InventoryMovement.MovementType.ADJUSTMENT
                ),
                stock_delta=delta,
                reserved_delta=0,
                stock_before=before,
                stock_after=stock_quantity,
                reserved_before=inventory.reserved_quantity,
                reserved_after=inventory.reserved_quantity,
                reason=reason,
                created_by=created_by,
            )

    elif inventory:
        if (
            inventory.stock_quantity != 0
            or inventory.reserved_quantity != 0
        ):
            raise ValidationError(
                'تا زمانی که موجودی یا رزرو فعال وجود دارد، '
                'فروش از موجودی آماده را نمی‌توان غیرفعال کرد.'
            )

        if inventory.movements.exists():
            raise ValidationError(
                'به دلیل وجود تاریخچه تغییرات موجودی، '
                'غیرفعال‌کردن فروش محصول آماده مجاز نیست.'
            )

        inventory.delete()


@transaction.atomic
def set_product_active(*, product_id, seller, active, actor):
    """
    فعال یا غیرفعال کردن محصول توسط خود فروشنده.

    فقط محصول تأییدشده غیرفعال می‌شود و فقط محصولی که خود فروشنده غیرفعال
    کرده دوباره فعال می‌شود؛ محصولی که مدیر غیرفعال کرده باید با مدیر هماهنگ شود.
    """

    product = (
        Product.objects
        .select_for_update()
        .select_related('seller__user')
        .get(pk=product_id, seller=seller, is_deleted=False)
    )

    if active:
        if product.status != Product.Status.INACTIVE:
            raise ValidationError('فقط محصول غیرفعال را می‌توان فعال کرد.')

        if product.deactivated_by_admin():
            raise ValidationError(
                'این محصول توسط مدیر چارسو غیرفعال شده است. '
                'برای فعال‌سازی با پشتیبانی تماس بگیرید یا محصول را ویرایش کنید '
                'تا دوباره بررسی شود.'
            )

        product.status = Product.Status.APPROVED

    else:
        if product.status != Product.Status.APPROVED:
            raise ValidationError('فقط محصول تأییدشده و فعال را می‌توان غیرفعال کرد.')

        product.status = Product.Status.INACTIVE

    product._changed_by = actor
    product.save(update_fields=['status'])

    return product


# --------------------------------------------------
# تنوع‌های محصول (پنل مدیریت)
# --------------------------------------------------

VARIANT_SALE_FIELDS = (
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
)


def _value_token(value):
    """یک مقدار ویژگی (شیء ذخیره‌شده یا دیکشنری فرم) به شکل قابل مقایسه."""

    get = value.get if isinstance(value, dict) else (lambda name: getattr(value, name))

    option = get('option')
    if option is not None:
        return 'option', option.pk

    text = get('value_text')
    if text is not None and str(text).strip():
        return 'text', ' '.join(str(text).split()).casefold()

    for kind in ('value_integer', 'value_decimal', 'value_boolean'):
        number = get(kind)
        if number is not None:
            return kind, Decimal(number).normalize() if kind == 'value_decimal' else number

    return None


def _variant_identity(title, values):
    """
    چیزی که یک تنوع را از تنوع‌های دیگر همان محصول جدا می‌کند: مقدار ویژگی‌های
    سازنده‌ی تنوع، یا اگر ویژگی‌ای ندارد، عنوانش. خالی یعنی هنوز نشانی ندارد.
    """

    tokens = []

    for value in values:
        token = _value_token(value)
        if token is not None:
            category_attribute = value['category_attribute'] if isinstance(value, dict) else value.category_attribute
            tokens.append((category_attribute.pk, token))

    if tokens:
        return ('attributes', tuple(sorted(tokens)))

    title = ' '.join((title or '').split()).casefold()
    return ('title', title) if title else None


def variant_auto_title(attribute_values):
    """عنوان پیش‌فرض تنوع از مقدار ویژگی‌هایش؛ مثلاً «قرمز · بزرگ» یا «وزن: ۵۰۰»."""

    parts = []

    for data in attribute_values:
        category_attribute = data['category_attribute']
        shown = attribute_display_value(
            VariantAttributeValue(
                category_attribute=category_attribute,
                value_text=data.get('value_text'),
                value_integer=data.get('value_integer'),
                value_decimal=data.get('value_decimal'),
                value_boolean=data.get('value_boolean'),
                option=data.get('option'),
            )
        )

        if not shown:
            continue

        if category_attribute.attribute.data_type in ('OPTION', 'TEXT'):
            parts.append(shown)
        else:
            parts.append(f'{category_attribute.attribute.name}: {shown}')

    return ' · '.join(parts)[:150]


@transaction.atomic
def save_variant(*, product, variant_data, attribute_values, created_by, variant_id=None):
    """
    افزودن یک تنوع تازه به محصول یا ویرایش یکی از تنوع‌هایش (توسط مدیر).

    هر تنوع باید با ویژگی‌ها یا عنوانش از بقیه جدا باشد؛ دو تنوع یکسان ساخته نمی‌شود.
    موجودی آماده مثل ویرایش محصول با تاریخچه‌ی موجودی ثبت می‌شود.
    """

    product = Product.objects.select_for_update().get(pk=product.pk, is_deleted=False)

    if variant_id is None:
        variant = ProductVariant(
            product=product,
            is_default=not product.variants.filter(is_deleted=False).exists(),
        )
    else:
        variant = (
            ProductVariant.objects
            .select_for_update()
            .get(pk=variant_id, product=product, is_deleted=False)
        )

    variant_data = dict(variant_data)
    stock_quantity = variant_data.pop('stock_quantity', 0) or 0
    title = (variant_data.pop('title', '') or '').strip()
    attribute_values = list(attribute_values or [])

    for field in VARIANT_SALE_FIELDS:
        if field in variant_data:
            setattr(variant, field, variant_data[field])

    variant.title = title or variant_auto_title(attribute_values)

    identity = _variant_identity(variant.title, attribute_values)
    others = list(
        product.variants
        .filter(is_deleted=False)
        .exclude(pk=variant.pk)
        .prefetch_related('attribute_values__category_attribute', 'attribute_values__option')
    )

    if others and identity is None:
        raise ValidationError({
            'title': 'این محصول چند تنوع دارد؛ برای این تنوع عنوان یا ویژگی بنویسید تا خریدار آن را از بقیه تشخیص دهد.'
        })

    for other in others:
        if identity is not None and identity == _variant_identity(other.title, other.attribute_values.all()):
            raise ValidationError({
                'title': f'تنوعی با همین مشخصات برای این محصول ثبت شده است («{other.title or "تنوع اصلی"}»).'
            })

    variant.full_clean()
    variant.save()

    VariantAttributeValue.objects.filter(variant=variant).delete()

    for data in attribute_values:
        data = dict(data)
        category_attribute = data.pop('category_attribute')
        value = VariantAttributeValue(variant=variant, category_attribute=category_attribute, **data)
        value.full_clean()
        value.save()

    _sync_inventory(
        variant,
        stock_quantity,
        created_by=created_by,
        reason=(
            'اصلاح موجودی هنگام ویرایش تنوع'
            if variant_id is not None
            else 'ثبت موجودی اولیه هنگام افزودن تنوع'
        ),
    )

    return variant


@transaction.atomic
def set_default_variant(*, product, variant_id):
    """تنوعی که در کارت محصول، قیمت اصلی و پیش‌سفارش نمایش داده می‌شود."""

    variants = list(
        ProductVariant.objects
        .select_for_update()
        .filter(product=product, is_deleted=False)
        .order_by('id')
    )
    target = next((item for item in variants if item.pk == variant_id), None)

    if target is None:
        raise ValidationError('تنوع پیدا نشد.')

    if not target.is_active:
        raise ValidationError('اول این تنوع را فعال کنید، بعد آن را تنوع اصلی کنید.')

    if target.is_default:
        return target

    for item in variants:
        if item.is_default:
            item.is_default = False
            item.save(update_fields=['is_default'])

    target.is_default = True
    target.save(update_fields=['is_default'])

    return target


@transaction.atomic
def set_variant_active(*, product, variant_id, active):
    variant = (
        ProductVariant.objects
        .select_for_update()
        .get(pk=variant_id, product=product, is_deleted=False)
    )

    if not active and variant.is_default:
        raise ValidationError('تنوع اصلی را نمی‌شود غیرفعال کرد؛ اول تنوع دیگری را اصلی کنید.')

    variant.is_active = active
    variant.save(update_fields=['is_active'])

    return variant
