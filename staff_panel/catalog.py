"""
ویژگی‌های محصول و اتصالشان به دسته‌بندی‌ها، از پنل مدیریت.

- ویژگی (ProductAttribute): نام و نوع مقدار؛ مثل «رنگ» از نوع «انتخاب از گزینه‌ها».
- ویژگی دسته (CategoryAttribute): همان ویژگی در یک دسته؛ یا ویژگی کل محصول است یا سازنده‌ی تنوع.
- گزینه (AttributeOption): مقدارهای مجاز یک ویژگی انتخابی در همان دسته.

چیزی که در محصولی استفاده شده، پاک نمی‌شود و نقشش عوض نمی‌شود تا داده‌ی فروشنده‌ها خراب نشود.
"""

import re

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max

from products.models import AttributeOption, CategoryAttribute, ProductAttribute

OPTION = ProductAttribute.DataType.OPTION


def _clean_name(value):
    return ' '.join((value or '').split())


def link_usage(link):
    """چند محصول و تنوع برای این ویژگیِ دسته مقدار ثبت کرده‌اند."""

    return link.product_values.count() + link.variant_values.count()


@transaction.atomic
def save_attribute(*, name, data_type, is_active=True, attribute_id=None):
    name = _clean_name(name)

    if not name:
        raise ValidationError({'name': 'نام ویژگی را بنویسید.'})

    if data_type not in ProductAttribute.DataType.values:
        raise ValidationError({'data_type': 'نوع ویژگی را انتخاب کنید.'})

    duplicate = ProductAttribute.objects.filter(name=name)

    if attribute_id is not None:
        duplicate = duplicate.exclude(pk=attribute_id)

    if duplicate.exists():
        raise ValidationError({'name': 'ویژگی‌ای با همین نام وجود دارد.'})

    if attribute_id is None:
        attribute = ProductAttribute(name=name, data_type=data_type, is_active=is_active)
    else:
        attribute = ProductAttribute.objects.select_for_update().get(pk=attribute_id)

        if data_type != attribute.data_type and attribute.category_attributes.exists():
            raise ValidationError({
                'data_type': 'نوع ویژگی‌ای که به دسته‌بندی وصل شده عوض نمی‌شود؛ اگر نوع دیگری لازم دارید، ویژگی تازه بسازید.'
            })

        attribute.name = name
        attribute.data_type = data_type
        attribute.is_active = is_active

    attribute.full_clean()
    attribute.save()

    return attribute


@transaction.atomic
def attach_attribute(*, category, attribute, is_variant=False, is_required=False, sort_order=None):
    if CategoryAttribute.objects.filter(category=category, attribute=attribute).exists():
        raise ValidationError(f'«{attribute.name}» از قبل در این دسته هست.')

    if sort_order is None:
        sort_order = (category.category_attributes.aggregate(top=Max('sort_order'))['top'] or 0) + 1

    link = CategoryAttribute(
        category=category,
        attribute=attribute,
        is_variant=is_variant,
        is_required=is_required,
        sort_order=sort_order,
    )
    link.full_clean()
    link.save()

    return link


@transaction.atomic
def update_link(*, link_id, is_variant, is_required, sort_order):
    link = CategoryAttribute.objects.select_for_update().select_related('attribute').get(pk=link_id)

    if is_variant != link.is_variant:
        used = link_usage(link)

        if used:
            raise ValidationError(
                f'«{link.attribute.name}» در این دسته برای {used} محصول یا تنوع مقدار دارد؛ '
                'نقشش (ویژگی محصول یا سازنده‌ی تنوع) دیگر عوض نمی‌شود.'
            )

    link.is_variant = is_variant
    link.is_required = is_required
    link.sort_order = max(0, sort_order or 0)
    link.save(update_fields=['is_variant', 'is_required', 'sort_order'])

    return link


@transaction.atomic
def remove_link(*, link_id):
    link = CategoryAttribute.objects.select_for_update().select_related('attribute').get(pk=link_id)
    used = link_usage(link)

    if used:
        raise ValidationError(
            f'«{link.attribute.name}» برای {used} محصول یا تنوع ثبت شده و از دسته برداشته نمی‌شود. '
            'اگر دیگر لازم نیست، خود ویژگی را غیرفعال کنید.'
        )

    name = link.attribute.name
    link.delete()

    return name


def split_options(text):
    """هر خط یا هر مقداری که با ویرگول جدا شده، یک گزینه است."""

    values = []

    for part in re.split(r'[\n,،]+', text or ''):
        value = _clean_name(part)

        if value and value not in values:
            values.append(value)

    return values


@transaction.atomic
def add_options(*, link_id, text):
    link = CategoryAttribute.objects.select_for_update().select_related('attribute').get(pk=link_id)

    if link.attribute.data_type != OPTION:
        raise ValidationError('فقط ویژگی‌های «انتخاب از گزینه‌ها» گزینه دارند.')

    values = split_options(text)

    if not values:
        raise ValidationError('گزینه‌ای ننوشتید؛ هر گزینه را در یک خط یا با ویرگول جدا بنویسید.')

    too_long = [value for value in values if len(value) > 150]

    if too_long:
        raise ValidationError(f'گزینه‌ی «{too_long[0][:30]}…» بیشتر از ۱۵۰ حرف است.')

    existing = set(link.options.values_list('value', flat=True))
    order = (link.options.aggregate(top=Max('sort_order'))['top'] or 0) + 1
    created = []

    for value in values:
        if value in existing:
            continue

        AttributeOption.objects.create(category_attribute=link, value=value, sort_order=order)
        created.append(value)
        order += 1

    if not created:
        raise ValidationError('همه‌ی این گزینه‌ها از قبل هستند.')

    return created


OPTION_ACTIONS = ('toggle', 'rename', 'delete')


@transaction.atomic
def option_action(*, option_id, action, value=''):
    option = AttributeOption.objects.select_for_update().get(pk=option_id)

    if action == 'toggle':
        option.is_active = not option.is_active
        option.save(update_fields=['is_active'])
        return 'فعال شد' if option.is_active else 'غیرفعال شد'

    if action == 'rename':
        value = _clean_name(value)

        if not value:
            raise ValidationError('مقدار گزینه را بنویسید.')

        if len(value) > 150:
            raise ValidationError('گزینه نباید بیشتر از ۱۵۰ حرف باشد.')

        if AttributeOption.objects.filter(category_attribute_id=option.category_attribute_id, value=value).exclude(pk=option.pk).exists():
            raise ValidationError(f'گزینه‌ی «{value}» از قبل هست.')

        option.value = value
        option.save(update_fields=['value'])
        return 'ذخیره شد'

    if action == 'delete':
        if option.product_values.exists() or option.variant_values.exists():
            raise ValidationError(
                f'«{option.value}» در محصولاتی انتخاب شده و پاک نمی‌شود؛ اگر دیگر نباید انتخاب شود، غیرفعالش کنید.'
            )

        option.delete()
        return 'پاک شد'

    raise ValidationError('کار نامعتبر است.')
