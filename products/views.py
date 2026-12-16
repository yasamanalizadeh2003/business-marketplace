from django.shortcuts import render,get_object_or_404
from django.db.models import Prefetch

from products.models import Product, ProductImage
from sellers.models import SellerProfile


# Create your views here.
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
            )
        ),
        pk=pk,
    )

    return render(
        request,
        'products/product_detail.html',
        {'product': product}
    )