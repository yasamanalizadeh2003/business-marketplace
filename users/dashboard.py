"""داده‌های داشبورد پنل کاربری خریدار."""

from datetime import timedelta

from django.utils import timezone

from custom_orders.models import CustomOrderRequest
from orders.models import Order, SellerOrder
from orders.payment_services import with_review_flag

# سفارش‌هایی که فروشنده هنوز ارسالشان نکرده است
IN_PROGRESS = (
    SellerOrder.Status.PENDING,
    SellerOrder.Status.ACCEPTED,
    SellerOrder.Status.PROCESSING,
    SellerOrder.Status.READY,
)

# سفارش ارسال‌شده تا این مدت در کادر «در راه رسیدن به شما» می‌ماند
ON_THE_WAY_DAYS = 14


def paid_seller_orders(user):
    return SellerOrder.objects.filter(
        order__user=user,
        order__payment_status=Order.PaymentStatus.PAID,
    )


def reviews_due(user):
    """سفارش‌های ارسال‌شده‌ای که خریدار هنوز برایشان نظر نداده است."""

    return (
        paid_seller_orders(user)
        .filter(
            status=SellerOrder.Status.SHIPPED,
            review__isnull=True,
        )
        .order_by('-id')
    )


def _unpaid_orders(user):
    return with_review_flag(Order.objects.filter(
        user=user,
        status=Order.Status.PENDING_PAYMENT,
        payment_status=Order.PaymentStatus.UNPAID,
    ))


def payable_orders(user, now=None):
    now = now or timezone.now()

    return _unpaid_orders(user).filter(
        payment_expires_at__gt=now,
        in_review=False,
    ).order_by('payment_expires_at')


def orders_in_review(user):
    """پول را واریز کرده و رسید فرستاده؛ منتظر بررسی مدیر."""

    return _unpaid_orders(user).filter(in_review=True).order_by('id')


def dashboard_context(user):
    in_progress = paid_seller_orders(user).filter(status__in=IN_PROGRESS)

    return {
        'stats': {
            'in_progress': in_progress.count(),
            'payable': payable_orders(user).count(),
            'custom_open': CustomOrderRequest.objects.filter(
                buyer=user,
                status__in=CustomOrderRequest.OPEN_STATUSES,
            ).count(),
            'reviews_due': reviews_due(user).count(),
        },
        'payable': list(payable_orders(user)[:3]),
        'in_review': list(orders_in_review(user)),
        'to_confirm': list(
            paid_seller_orders(user)
            .filter(
                status=SellerOrder.Status.SHIPPED,
                shipped_at__gte=timezone.now() - timedelta(days=ON_THE_WAY_DAYS),
            )
            .select_related('order')
            .order_by('-shipped_at', '-id')[:5]
        ),
        'recent_orders': list(
            with_review_flag(Order.objects.filter(user=user))
            .prefetch_related('seller_orders')
            .order_by('-created_at', '-id')[:5]
        ),
        'due_reviews': list(reviews_due(user)[:3]),
    }
