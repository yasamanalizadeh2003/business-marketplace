from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Avg, Count
from django.urls import reverse

from core.notifications import SELLER, notify
from orders.models import SellerOrder
from products.models import Product
from reviews.models import ProductReview, SellerReview
from sellers.models import SellerProfile


def _average(value):
    if value is None:
        return Decimal('0')

    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def recompute_product_rating(product_id):
    stats = (
        ProductReview.objects
        .filter(product_id=product_id, is_visible=True)
        .aggregate(avg=Avg('rating'), count=Count('id'))
    )

    # update مستقیم تا سیگنال‌ها و تاریخچه وضعیت محصول درگیر نشوند
    Product.objects.filter(pk=product_id).update(
        rating_avg=_average(stats['avg']),
        rating_count=stats['count'],
    )


def recompute_seller_rating(seller_id):
    stats = (
        SellerReview.objects
        .filter(seller_id=seller_id, is_visible=True)
        .aggregate(avg=Avg('rating'), count=Count('id'))
    )

    SellerProfile.objects.filter(pk=seller_id).update(
        rating_avg=_average(stats['avg']),
        rating_count=stats['count'],
    )


def reviewable_seller_order(user, seller_order_id):
    """فقط سفارش تحویل‌شده‌ی خود خریدار قابل نظر دادن است."""

    try:
        seller_order = (
            SellerOrder.objects
            .select_related('order', 'seller__user')
            .get(pk=seller_order_id, order__user=user)
        )
    except SellerOrder.DoesNotExist:
        raise SellerOrder.DoesNotExist

    # خریدار دیگر تحویل را تأیید نمی‌کند؛ از زمان ارسال می‌تواند نظر بدهد.
    if seller_order.status not in (SellerOrder.Status.SHIPPED, SellerOrder.Status.COMPLETED):
        raise ValidationError('بعد از ارسال سفارش می‌توانید نظر بدهید.')

    return seller_order


def _clean_rating(value, label):
    try:
        rating = int(value)
    except (TypeError, ValueError):
        raise ValidationError(f'امتیاز {label} را انتخاب کنید.')

    if not 1 <= rating <= 5:
        raise ValidationError(f'امتیاز {label} باید بین ۱ تا ۵ باشد.')

    return rating


@transaction.atomic
def save_reviews(*, user, seller_order_id, seller_rating, seller_comment='', items=None):
    """
    ثبت یا ویرایش نظرهای یک سفارش فروشنده.
    items: {order_item_id: (rating یا None, comment)} — قلمی که امتیاز ندارد نادیده گرفته می‌شود.
    """

    seller_order = reviewable_seller_order(user, seller_order_id)
    items = items or {}
    order_items = {item.pk: item for item in seller_order.items.select_related('variant__product')}

    seller_rating = _clean_rating(seller_rating, 'فروشنده')
    seller_review, created_seller = SellerReview.objects.update_or_create(
        seller_order=seller_order,
        defaults={
            'user': user,
            'seller': seller_order.seller,
            'rating': seller_rating,
            'comment': (seller_comment or '').strip()[:1000],
        },
    )

    touched_products = set()
    new_product_reviews = []

    for item_id, (rating, comment) in items.items():
        item = order_items.get(int(item_id))

        if item is None or rating in (None, ''):
            continue

        rating = _clean_rating(rating, f'«{item.product_title}»')
        review, created = ProductReview.objects.update_or_create(
            order_item=item,
            defaults={
                'user': user,
                'product': item.variant.product,
                'rating': rating,
                'comment': (comment or '').strip()[:1000],
            },
        )
        touched_products.add(review.product_id)

        if created:
            new_product_reviews.append(review)

    recompute_seller_rating(seller_order.seller_id)

    for product_id in touched_products:
        recompute_product_rating(product_id)

    if created_seller or new_product_reviews:
        stars = '★' * seller_rating + '☆' * (5 - seller_rating)
        notify(
            seller_order.seller.user,
            f'نظر تازه برای سفارش #{seller_order.pk}: {stars}',
            seller_review.comment[:200],
            reverse('reviews:seller_reviews'),
            audience=SELLER,
        )

    return seller_review


def set_visibility(queryset, visible):
    """پنهان/نمایش نظرها توسط مدیر و به‌روز کردن میانگین‌ها."""

    model = queryset.model
    ids = list(queryset.values_list('id', flat=True))
    model.objects.filter(pk__in=ids).update(is_visible=visible)

    if model is ProductReview:
        for product_id in set(model.objects.filter(pk__in=ids).values_list('product_id', flat=True)):
            recompute_product_rating(product_id)
    else:
        for seller_id in set(model.objects.filter(pk__in=ids).values_list('seller_id', flat=True)):
            recompute_seller_rating(seller_id)

    return len(ids)
