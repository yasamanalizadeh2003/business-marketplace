
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction

from .models import (
    Product,
    ProductVariant,
    Inventory,
    InventoryMovement,
    ProductAttributeValue,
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

    if variant.has_stock:
        inventory = (
            Inventory.objects
            .select_for_update()
            .filter(variant=variant)
            .first()
        )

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
                reason='اصلاح موجودی هنگام ویرایش محصول',
                created_by=created_by,
            )

    else:
        inventory = (
            Inventory.objects
            .select_for_update()
            .filter(variant=variant)
            .first()
        )

        if inventory:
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

    return product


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
