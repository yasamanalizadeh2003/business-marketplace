
from django.shortcuts import render, get_object_or_404
from django.db.models import Prefetch

from custom_orders.services import custom_order_options
from products.models import Product, ProductImage, ProductVariant
from sellers.models import SellerProfile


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

    variant = (
        ProductVariant.objects
        .filter(
            product=product,
            is_default=True,
            is_active=True,
            is_deleted=False,
        )
        .select_related('inventory')
        .first()
    )

    return render(
        request,
        'products/product_detail.html',
        {
            'product': product,
            'variant': variant,
            'custom_options': custom_order_options(product),
            'reviews': (
                product.reviews
                .filter(is_visible=True)
                .select_related('user')[:10]
            ),
        }
    )
