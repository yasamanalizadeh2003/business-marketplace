from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import redirect, render

from orders.models import SellerOrder
from reviews.models import ProductReview, SellerReview
from reviews.services import reviewable_seller_order, save_reviews
from sellers.decorators import seller_required


@login_required
def review_order(request, seller_order_id):
    try:
        seller_order = reviewable_seller_order(request.user, seller_order_id)
    except SellerOrder.DoesNotExist:
        raise Http404
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('orders:order_list')

    items = list(seller_order.items.select_related('review'))
    existing_seller = SellerReview.objects.filter(seller_order=seller_order).first()
    error = ''

    if request.method == 'POST':
        item_data = {
            item.pk: (
                request.POST.get(f'rating_{item.pk}') or None,
                request.POST.get(f'comment_{item.pk}', ''),
            )
            for item in items
        }

        try:
            save_reviews(
                user=request.user,
                seller_order_id=seller_order.pk,
                seller_rating=request.POST.get('seller_rating'),
                seller_comment=request.POST.get('seller_comment', ''),
                items=item_data,
            )
        except ValidationError as exc:
            error = ' '.join(exc.messages)
        else:
            messages.success(request, 'نظر شما ثبت شد. ممنون که تجربه‌تان را به اشتراک گذاشتید.')
            return redirect('orders:order_detail', order_id=seller_order.order_id)

    for item in items:
        try:
            review = item.review
        except ProductReview.DoesNotExist:
            review = None

        item.rating_field = f'rating_{item.pk}'
        item.current_rating = request.POST.get(f'rating_{item.pk}') or (review.rating if review else '')
        item.current_comment = request.POST.get(f'comment_{item.pk}', review.comment if review else '')

    return render(request, 'reviews/review_form.html', {
        'seller_order': seller_order,
        'items': items,
        'seller_rating': request.POST.get('seller_rating') or (existing_seller.rating if existing_seller else ''),
        'seller_comment': request.POST.get('seller_comment', existing_seller.comment if existing_seller else ''),
        'error': error,
        'is_edit': existing_seller is not None,
        'stars': [1, 2, 3, 4, 5],
    })


@seller_required
def seller_reviews(request):
    seller = request.seller
    product_reviews = (
        ProductReview.objects
        .filter(product__seller=seller)
        .select_related('product', 'user')
    )
    shop_reviews = SellerReview.objects.filter(seller=seller).select_related('user')

    return render(request, 'reviews/seller_reviews.html', {
        'seller': seller,
        'product_reviews': Paginator(product_reviews, 20).get_page(request.GET.get('page')),
        'shop_reviews': shop_reviews[:20],
    })
