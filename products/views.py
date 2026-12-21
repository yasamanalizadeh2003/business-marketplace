
from django.shortcuts import render, get_object_or_404
from django.db.models import Prefetch
from django.utils import timezone

from cart.views import current_quantity
from custom_orders.services import custom_order_options, free_capacity_on, request_allowance
from products.models import (
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductVariant,
    VariantAttributeValue,
)
from sellers.models import SellerProfile


def _specs(values):
    """ویژگی‌های پرشده به ترتیب تعریف دسته‌بندی؛ برای جدول مشخصات."""

    rows = []

    for value in values:
        shown = value.display_value

        if shown:
            rows.append({'name': value.category_attribute.attribute.name, 'value': shown})

    return rows


def _preorder_today(variant):
    """
    پیش‌سفارش با قیمت ثابت از ظرفیت «امروز» مصرف می‌کند؛ خریدار باید بداند امروز
    چند عدد می‌تواند سفارش دهد.
    """

    # تا وقتی آماده موجود است، ساخت همین محصول با قیمت ثابت پیشنهاد نمی‌شود.
    if not variant or not variant.fixed_preorder_open:
        return None

    free = free_capacity_on(variant, timezone.localdate())
    max_now = min(free, variant.preorder_max_qty) if variant.preorder_max_qty else free
    min_qty = variant.preorder_min_qty or 1

    return {
        'daily': variant.daily_preorder_capacity or 0,
        'free': free,
        'max': max_now,
        'min': min_qty,
        'can_order': max_now >= min_qty,
    }


def product_detail(request, pk):
    product = get_object_or_404(
        Product.objects.filter(
            status=Product.Status.APPROVED,
            is_deleted=False,
            seller__status=SellerProfile.Status.APPROVED,
            seller__is_deleted=False,
            category__is_active=True,
            category__is_deleted=False,
        )
        .select_related(
            'seller',
            'seller__city',
            'category',
        )
        .prefetch_related(
            Prefetch(
                'images',
                queryset=ProductImage.objects.order_by(
                    '-is_primary', 'sort_order', 'id'
                ),
                to_attr='all_images',
            ),
        ),
        pk=pk,
    )

    variants = list(
        ProductVariant.objects
        .filter(
            product=product,
            is_active=True,
            is_deleted=False,
        )
        .select_related('inventory')
        .prefetch_related(
            Prefetch(
                'attribute_values',
                queryset=(
                    VariantAttributeValue.objects
                    .select_related('category_attribute__attribute', 'option')
                    .order_by('category_attribute__sort_order', 'id')
                ),
            ),
        )
        .order_by('-is_default', 'id')
    )

    variant = next((item for item in variants if item.is_default), None)

    for item in variants:
        item.specs = _specs(item.attribute_values.all())
        # تعداد فعلی در سبد برای دکمه‌های + و −
        item.cart_quantity = current_quantity(request, item.id, 'STOCK')
        item.preorder_cart_quantity = (
            current_quantity(request, item.id, 'PREORDER') if item.accepts_preorders else 0
        )

    specs = _specs(
        ProductAttributeValue.objects
        .filter(product=product, category_attribute__attribute__is_active=True)
        .select_related('category_attribute__attribute', 'option')
        .order_by('category_attribute__sort_order', 'id')
    )

    custom_options = custom_order_options(product)

    return render(
        request,
        'products/product_detail.html',
        {
            'product': product,
            'variant': variant,
            'other_variants': [item for item in variants if not item.is_default],
            'specs': specs,
            'preorder_today': _preorder_today(variant),
            'custom_options': custom_options,
            'custom_allowance': (
                request_allowance(request.user, product.seller) if custom_options else None
            ),
            'reviews': (
                product.reviews
                .filter(is_visible=True)
                .select_related('user')[:10]
            ),
        }
    )
