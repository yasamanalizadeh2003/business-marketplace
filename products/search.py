"""
جست‌وجوی محصول در عنوان، توضیحات، دسته‌بندی، ویژگی‌ها و تنوع‌ها.

عبارت جست‌وجو به کلمه شکسته می‌شود و محصولی پیدا می‌شود که «همه‌ی» کلمه‌ها
جایی در اطلاعاتش آمده باشند؛ مثلاً «کیف چرم قرمز» محصولی را پیدا می‌کند که
عنوانش «کیف دوشی» است، جنسش «چرم» و یکی از تنوع‌هایش «قرمز».
برای جلوگیری از ردیف تکراری، ویژگی‌ها و تنوع‌ها با Exists بررسی می‌شوند.

«search_text» همین روش را برای فهرست‌های ساده (فروشگاه، کاربر، سفارش) به کار می‌برد.
"""

import re
from decimal import Decimal, InvalidOperation

from django.db.models import Exists, OuterRef, Q

from core.shop_names import PREFIX as SHOP_WORD
from products.models import (
    ProductAttribute,
    ProductAttributeValue,
    ProductVariant,
    VariantAttributeValue,
)

MAX_TERMS = 6

DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
TO_PERSIAN_DIGITS = str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')

# حروف عربی رایج در متن فارسی؛ هر دو شکل جست‌وجو می‌شوند.
TO_PERSIAN = str.maketrans({'ي': 'ی', 'ى': 'ی', 'ك': 'ک'})
TO_ARABIC = str.maketrans({'ی': 'ي', 'ک': 'ك'})


def search_terms(query):
    """کلمه‌های جست‌وجو؛ فاصله‌ی مجازی فاصله حساب می‌شود و کلمه‌های تکراری حذف می‌شوند."""

    text = (query or '').replace('\u200c', ' ').translate(TO_PERSIAN).translate(DIGITS)
    terms = []

    for word in re.split(r'[\s،,]+', text):
        word = word.strip('.-_/\\()[]«»"\'')

        if word and word not in terms:
            terms.append(word)

    return terms[:MAX_TERMS]


def _spellings(term):
    """شکل‌های یک کلمه در دیتابیس: حرف فارسی یا عربی، و رقم لاتین یا فارسی («۲» در «کیک ۲ طبقه»)."""

    spellings = [term, term.translate(TO_ARABIC)]
    spellings += [spelling.translate(TO_PERSIAN_DIGITS) for spelling in spellings]
    return list(dict.fromkeys(spellings))


def _text_q(fields, term):
    condition = Q()

    for spelling in _spellings(term):
        for field in fields:
            condition |= Q(**{f'{field}__icontains': spelling})

    return condition


def _number_q(term):
    """کلمه‌ی عددی با مقدار عددی ویژگی هم مقایسه می‌شود (مثلاً «۵۰۰» با وزن ۵۰۰)."""

    try:
        number = Decimal(term)
    except (InvalidOperation, ValueError):
        return Q()

    condition = Q(value_decimal=number)

    if number == number.to_integral_value():
        condition |= Q(value_integer=int(number))

    return condition


def _attribute_q(term):
    """
    مقدار متنی، گزینه یا عدد ویژگی. نام ویژگی هم جست‌وجو می‌شود؛ برای ویژگی
    بله/خیر (مثل «بدون شکر») فقط وقتی که مقدارش «بله» باشد.
    """

    named = _text_q(['category_attribute__attribute__name'], term) & (
        ~Q(category_attribute__attribute__data_type=ProductAttribute.DataType.BOOLEAN)
        | Q(value_boolean=True)
    )

    return _text_q(['value_text', 'option__value'], term) | _number_q(term) | named


def _term_q(term):
    product_attributes = ProductAttributeValue.objects.filter(
        _attribute_q(term),
        product=OuterRef('pk'),
    )

    variant_attributes = VariantAttributeValue.objects.filter(
        _attribute_q(term),
        variant__product=OuterRef('pk'),
        variant__is_active=True,
        variant__is_deleted=False,
    )

    variants = ProductVariant.objects.filter(
        _text_q(['title'], term),
        product=OuterRef('pk'),
        is_active=True,
        is_deleted=False,
    )

    return (
        _text_q(['title', 'description', 'category__name', 'category__parent__name'], term)
        | Exists(product_attributes)
        | Exists(variant_attributes)
        | Exists(variants)
    )


def search_products(queryset, query):
    """فیلتر جست‌وجو روی یک کوئری‌ست محصول؛ عبارت خالی چیزی را فیلتر نمی‌کند."""

    for term in search_terms(query):
        queryset = queryset.filter(_term_q(term))

    return queryset


def search_text(queryset, query, fields, *, by_id=False):
    """
    جست‌وجو در چند فیلد متنی؛ هر کلمه باید در یکی از آن‌ها باشد، پس نام و نام خانوادگی با هم هم پیدا می‌شود.

    واژه‌ی «فروشگاه» اول نام فروشگاه‌ها فقط در نمایش اضافه می‌شود و در دیتابیس نیست؛ برای همین
    وقتی نام فروشگاه یکی از فیلدهاست، این واژه نادیده گرفته می‌شود.

    by_id: عدد با شماره‌ی خود ردیف هم مقایسه شود (مثل شماره سفارش).
    """

    has_shop_name = any(field.split('__')[-1] == 'shop_name' for field in fields)

    for term in search_terms(query):
        if has_shop_name and term == SHOP_WORD:
            continue

        condition = _text_q(fields, term)

        if by_id and term.isdecimal():
            condition |= Q(pk=int(term))

        queryset = queryset.filter(condition)

    return queryset
