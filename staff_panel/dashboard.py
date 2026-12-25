"""داده‌های داشبورد پنل مدیریت: کارهای در انتظار، چند عدد کلیدی و آخرین درخواست‌ها."""

from datetime import timedelta

from django.db.models import Min, Prefetch, Sum
from django.urls import reverse
from django.utils import timezone

from disputes.models import Dispute, Refund
from finance.models import LedgerEntry, Payout, SellerBankAccount
from orders.models import Order, Payment
from orders.payment_services import pays_by_card
from products.models import Product, ProductImage
from sellers.models import SellerProfile
from users.models import User


def _receipt_task():
    """رسیدهای واریز به کارت؛ خریدار منتظر است و کالایش رزرو مانده، پس اول از همه."""

    waiting = Payment.objects.filter(status=Payment.Status.REVIEW).count()

    if not waiting and not pays_by_card():
        return []

    return [{
        'label': 'رسیدهای واریز منتظر بررسی',
        'hint': 'دیدن پول در حساب بانکی و تأیید سفارش',
        'count': waiting,
        'url': reverse('staff:receipts'),
        'icon': 'bank',
    }]


def pending_tasks():
    return _receipt_task() + [
        {
            'label': 'فروشندگان در انتظار تأیید',
            'hint': 'درخواست‌های فروشندگی تازه',
            'count': SellerProfile.objects.filter(status=SellerProfile.Status.PENDING, is_deleted=False).count(),
            'url': reverse('staff:sellers'),
            'icon': 'store',
        },
        {
            'label': 'محصولات در انتظار بررسی',
            'hint': 'محصول تازه یا ویرایش‌شده',
            'count': Product.objects.filter(status=Product.Status.PENDING, is_deleted=False).count(),
            'url': reverse('staff:products'),
            'icon': 'box',
        },
        {
            'label': 'پشتیبانی منتظر پاسخ',
            'hint': 'پاسخ به خریداران و فروشندگان',
            'count': Dispute.objects.filter(status=Dispute.Status.OPEN, answered=False).count(),
            'url': reverse('staff:disputes'),
            'icon': 'alert',
        },
        {
            'label': 'بازپرداخت‌های انجام‌نشده',
            'hint': 'واریز به خریدار و ثبت کد پیگیری',
            'count': Refund.objects.filter(status=Refund.Status.PENDING).count(),
            'url': reverse('staff:refunds'),
            'icon': 'refund',
        },
        {
            'label': 'حساب‌های بانکی در انتظار تأیید',
            'hint': 'بررسی نام صاحب حساب',
            'count': SellerBankAccount.objects.filter(
                status=SellerBankAccount.Status.PENDING, is_active=True,
            ).count(),
            'url': reverse('staff:bank_accounts'),
            'icon': 'bank',
        },
        {
            'label': 'تسویه‌های در انتظار واریز',
            'hint': 'واریز به فروشنده و ثبت کد پیگیری',
            'count': Payout.objects.filter(status=Payout.Status.PENDING).count(),
            'url': reverse('staff:payouts'),
            'icon': 'wallet',
        },
    ]


def key_numbers():
    now = timezone.now()
    today = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    month_ago = now - timedelta(days=30)

    paid = Order.objects.filter(payment_status=Order.PaymentStatus.PAID)
    paid_today = paid.filter(paid_at__gte=today)
    paid_month = paid.filter(paid_at__gte=month_ago)

    ledger = LedgerEntry.objects.filter(created_at__gte=month_ago)
    commission = (
        (ledger.filter(entry_type=LedgerEntry.EntryType.COMMISSION).aggregate(v=Sum('debit'))['v'] or 0)
        - (ledger.filter(entry_type=LedgerEntry.EntryType.COMMISSION_REVERSAL).aggregate(v=Sum('credit'))['v'] or 0)
    )

    return {
        'today_orders': paid_today.count(),
        'today_sales': paid_today.aggregate(v=Sum('total_price'))['v'] or 0,
        'month_orders': paid_month.count(),
        'month_sales': paid_month.aggregate(v=Sum('total_price'))['v'] or 0,
        'month_commission': commission,
        'new_users': User.objects.filter(date_joined__gte=now - timedelta(days=7)).count(),
        'active_sellers': SellerProfile.objects.filter(
            status=SellerProfile.Status.APPROVED, is_deleted=False,
        ).count(),
        'live_products': Product.objects.filter(
            status=Product.Status.APPROVED,
            is_deleted=False,
            seller__status=SellerProfile.Status.APPROVED,
        ).count(),
    }


def recent_pending():
    sellers = (
        SellerProfile.objects
        .filter(status=SellerProfile.Status.PENDING, is_deleted=False)
        .select_related('user', 'city__province')
        .annotate(requested_at=Min('status_history__created_at'))
        .order_by('id')[:5]
    )
    products = (
        Product.objects
        .filter(status=Product.Status.PENDING, is_deleted=False)
        .select_related('seller', 'category')
        .prefetch_related(
            Prefetch(
                'images',
                queryset=ProductImage.objects.order_by('-is_primary', 'sort_order', 'id'),
                to_attr='all_images',
            )
        )
        .order_by('id')[:5]
    )
    return {'pending_sellers': sellers, 'pending_products': products}


def dashboard_context():
    return {
        'tasks': pending_tasks(),
        'numbers': key_numbers(),
        **recent_pending(),
    }
