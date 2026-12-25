from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Max, Min, Prefetch, Q, Sum
from django.http import Http404
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from core.banking import group_card
from core.models import PlatformSetting
from disputes.models import Dispute, Refund
from disputes.services import cancel_refund, complete_refund
from finance.models import Payout, SellerBankAccount
from finance.services import (
    cancel_payout,
    create_due_payouts,
    default_bank_account,
    holding_days,
    mark_payout_paid,
    payout_min_amount,
    reject_bank_account,
    seller_balances,
    verify_bank_account,
)
from orders.card_payments import CARD_GATEWAY, approve_receipt, reject_receipt, repeated_tracking_codes
from orders.gateways import gateway_ready
from orders.models import Order, Payment, SellerOrder
from orders.payment_services import with_review_flag
from orders.services import PAYMENT_TIMEOUT_MINUTES
from products.forms import VariantAttributeForm
from products.models import (
    AttributeOption,
    Category,
    CategoryAttribute,
    Product,
    ProductAttribute,
    ProductImage,
    ProductVariant,
    VariantAttributeValue,
)
from products.search import search_text
from products.services import VARIANT_SALE_FIELDS, save_variant, set_default_variant, set_variant_active
from reviews.models import ProductReview, SellerReview
from reviews.services import set_visibility
from sellers.models import SellerProfile
from staff_panel.context_processors import StaffCounts
from staff_panel.dashboard import dashboard_context
from staff_panel.decorators import staff_required
from staff_panel.catalog import (
    OPTION_ACTIONS,
    add_options,
    attach_attribute,
    option_action,
    remove_link,
    save_attribute,
    update_link,
)
from staff_panel.forms import (
    AttachAttributeForm,
    AttributeForm,
    PaymentMethodForm,
    ProductSellerForm,
    StaffOrderForm,
    StaffOrderItemFormSet,
    StaffSellerForm,
    StaffVariantForm,
)
from staff_panel.order_stats import (
    GROUPS,
    RANGE_LABELS,
    RANGES,
    STATE_LABELS,
    STATES,
    in_range,
    order_stats,
    with_state,
)
from users.forms import DIGITS
from staff_panel.services import (
    PRODUCT_ACTIONS,
    SELLER_ACTIONS,
    STAFF_ORDER_PAYMENT_HOURS,
    change_product_status,
    change_seller_status,
    create_order_for_customer,
    create_seller_by_staff,
    set_commission_rate,
    set_payment_method,
    set_user_active,
)
from users.models import User

PER_PAGE = 20


# --------------------------------------------------
# ابزارهای مشترک
# --------------------------------------------------

def _tabs(request, choices, counts, default, keep=()):
    """
    زبانه‌های وضعیت؛ choices = [(کلید، عنوان)] و کلید 'all' یعنی همه.
    keep: فیلترهای دیگری که با عوض شدن زبانه باید بمانند (q همیشه می‌ماند).
    """

    current = request.GET.get('status') or default

    if current not in {key for key, _ in choices}:
        current = default

    kept = {name: request.GET.get(name, '').strip() for name in ('q', *keep)}
    kept = {name: value for name, value in kept.items() if value}
    tabs = []

    for key, label in choices:
        params = urlencode({'status': key, **kept})
        tabs.append({
            'key': key,
            'label': label,
            'count': sum(counts.values()) if key == 'all' else counts.get(key, 0),
            'query': params,
            'active': key == current,
        })

    return current, tabs


def _counts(queryset, field='status'):
    return dict(queryset.order_by().values(field).annotate(n=Count('id')).values_list(field, 'n'))


def _page(request, queryset, per_page=PER_PAGE):
    return Paginator(queryset, per_page).get_page(request.GET.get('page'))


def _keep_query(request):
    """پارامترهای فعلی بدون شماره صفحه، برای لینک‌های صفحه‌بندی."""

    params = request.GET.copy()
    params.pop('page', None)
    return params.urlencode()


def _report(request, exc):
    messages.error(request, ' '.join(exc.messages))


def _back(request, fallback, *args, **kwargs):
    target = request.POST.get('next', '')

    if target and url_has_allowed_host_and_scheme(target, {request.get_host()}, request.is_secure()):
        return redirect(target)

    return redirect(fallback, *args, **kwargs)


def _with_images(queryset):
    return queryset.prefetch_related(
        Prefetch(
            'images',
            queryset=ProductImage.objects.order_by('-is_primary', 'sort_order', 'id'),
            to_attr='all_images',
        ),
        Prefetch(
            'variants',
            queryset=ProductVariant.objects.filter(is_default=True, is_deleted=False).select_related('inventory'),
            to_attr='default_variants',
        ),
    )


# --------------------------------------------------
# داشبورد
# --------------------------------------------------

@staff_required
def dashboard(request):
    return render(request, 'staff_panel/dashboard.html', dashboard_context())


# --------------------------------------------------
# فروشندگان
# --------------------------------------------------

SELLER_TABS = [
    ('PENDING', 'در انتظار تأیید'),
    ('APPROVED', 'تأییدشده'),
    ('REJECTED', 'ردشده'),
    ('DEACTIVATED', 'غیرفعال'),
    ('all', 'همه'),
]

SELLER_SEARCH = [
    'shop_name', 'national_code', 'contact_phone', 'user__phone_number', 'user__first_name', 'user__last_name',
]

SELLER_DONE = {
    'approve': 'فروشنده تأیید شد و پنل فروشندگی‌اش فعال شد.',
    'reject': 'درخواست رد شد و دلیل آن برای فروشنده فرستاده شد.',
    'deactivate': 'فروشنده غیرفعال شد؛ محصولاتش دیگر نمایش داده نمی‌شوند.',
    'reactivate': 'فروشنده دوباره فعال شد.',
}


@staff_required
def sellers(request):
    base = SellerProfile.objects.filter(is_deleted=False)
    status, tabs = _tabs(request, SELLER_TABS, _counts(base), 'PENDING')
    q = request.GET.get('q', '').strip()

    queryset = base.select_related('user', 'city__province').annotate(
        products_count=Count('products', filter=Q(products__is_deleted=False), distinct=True),
        requested_at=Min('status_history__created_at'),
    )

    if status != 'all':
        queryset = queryset.filter(status=status)

    queryset = search_text(queryset, q, SELLER_SEARCH)

    # صف بررسی از قدیمی‌ترین؛ بقیه از تازه‌ترین
    queryset = queryset.order_by('id' if status == 'PENDING' else '-id')

    return render(request, 'staff_panel/sellers.html', {
        'sellers': _page(request, queryset),
        'tabs': tabs,
        'status': status,
        'q': q,
        'keep_query': _keep_query(request),
    })


@staff_required
def seller_detail(request, pk):
    seller = get_object_or_404(
        SellerProfile.objects.select_related('user', 'city__province'),
        pk=pk,
        is_deleted=False,
    )

    paid_orders = SellerOrder.objects.filter(seller=seller, order__payment_status=Order.PaymentStatus.PAID)

    return render(request, 'staff_panel/seller_detail.html', {
        'seller': seller,
        'requested_at': seller.status_history.order_by('created_at', 'id').values_list('created_at', flat=True).first(),
        'product_counts': _counts(seller.products.filter(is_deleted=False)),
        'orders_count': paid_orders.count(),
        'completed_sales': (
            paid_orders.filter(status=SellerOrder.Status.SHIPPED).aggregate(v=Sum('total_price'))['v'] or 0
        ),
        'open_disputes': Dispute.objects.filter(seller_order__seller=seller, status=Dispute.Status.OPEN).count(),
        'history': seller.status_history.select_related('changed_by').order_by('-created_at', '-id')[:20],
        'actions': [a for a, (sources, _) in SELLER_ACTIONS.items() if seller.status in sources],
        'recent_products': _with_images(seller.products.filter(is_deleted=False)).order_by('-id')[:6],
    })


@staff_required
@require_POST
def seller_action(request, pk, action):
    try:
        change_seller_status(seller_id=pk, by=request.user, action=action, reason=request.POST.get('reason', ''))
    except SellerProfile.DoesNotExist:
        raise Http404
    except ValidationError as exc:
        _report(request, exc)
    else:
        messages.success(request, SELLER_DONE[action])

    return _back(request, 'staff:seller_detail', pk=pk)


# --------------------------------------------------
# محصولات
# --------------------------------------------------

PRODUCT_TABS = [
    ('PENDING', 'در انتظار بررسی'),
    ('APPROVED', 'تأییدشده'),
    ('REJECTED', 'ردشده'),
    ('INACTIVE', 'غیرفعال'),
    ('all', 'همه'),
]

# در صفحه‌ی یک فروشگاه، اول همه‌ی محصولاتش دیده می‌شود
SHOP_PRODUCT_TABS = [('all', 'همه'), *(tab for tab in PRODUCT_TABS if tab[0] != 'all')]

SHOPS_PER_PAGE = 24

PRODUCT_DONE = {
    'approve': 'محصول تأیید شد و به خریداران نمایش داده می‌شود.',
    'reject': 'محصول رد شد و دلیل آن برای فروشنده فرستاده شد.',
    'deactivate': 'محصول غیرفعال شد و دیگر نمایش داده نمی‌شود.',
    'reactivate': 'محصول دوباره فعال شد.',
}


def _product_list(request, base, tabs, default, search_fields):
    """زبانه‌ی وضعیت، جست‌وجو و صفحه‌بندی؛ مشترک بین همه‌ی محصولات و محصولات یک فروشگاه."""

    base = base.filter(is_deleted=False)
    status, tabs = _tabs(request, tabs, _counts(base), default)
    q = request.GET.get('q', '').strip()

    queryset = _with_images(
        base.select_related('seller', 'category').annotate(last_change=Max('status_history__created_at'))
    )

    if status != 'all':
        queryset = queryset.filter(status=status)

    queryset = search_text(queryset, q, search_fields)

    # صف بررسی از قدیمی‌ترین؛ بقیه از تازه‌ترین
    queryset = queryset.order_by('id' if status == 'PENDING' else '-id')

    return {
        'products': _page(request, queryset),
        'tabs': tabs,
        'status': status,
        'q': q,
        'keep_query': _keep_query(request),
    }


@staff_required
def products(request):
    return render(request, 'staff_panel/products.html', _product_list(
        request, Product.objects.all(), PRODUCT_TABS, 'PENDING', ['title', 'category__name', 'seller__shop_name'],
    ))


@staff_required
def product_shops(request):
    """محصولات بر اساس فروشگاه: فروشگاه‌ها با تعداد محصول؛ آن‌هایی که محصول منتظر بررسی دارند اول می‌آیند."""

    q = request.GET.get('q', '').strip()
    live = Q(products__is_deleted=False)

    shops = (
        SellerProfile.objects
        .filter(is_deleted=False)
        .select_related('user', 'city')
        .annotate(
            products_count=Count('products', filter=live),
            pending_count=Count('products', filter=live & Q(products__status=Product.Status.PENDING)),
        )
        # درخواست فروشندگی تأییدنشده تا وقتی محصولی ندارد فقط در بخش «فروشندگان» است
        .filter(Q(products_count__gt=0) | Q(status=SellerProfile.Status.APPROVED))
        .order_by('-pending_count', '-products_count', 'shop_name', 'id')
    )

    return render(request, 'staff_panel/product_shops.html', {
        'shops': _page(request, search_text(shops, q, SELLER_SEARCH), SHOPS_PER_PAGE),
        'q': q,
        'keep_query': _keep_query(request),
    })


@staff_required
def shop_products(request, pk):
    seller = get_object_or_404(SellerProfile.objects.select_related('user', 'city'), pk=pk, is_deleted=False)

    # نام خود فروشگاه جست‌وجو نمی‌شود؛ وگرنه کلمه‌ای از آن همه‌ی محصولات را برمی‌گرداند
    context = _product_list(request, seller.products.all(), SHOP_PRODUCT_TABS, 'all', ['title', 'category__name'])
    context['seller'] = seller

    return render(request, 'staff_panel/shop_products.html', context)


@staff_required
def product_detail(request, pk):
    product = get_object_or_404(
        _with_images(Product.objects.select_related('seller__user', 'category')),
        pk=pk,
        is_deleted=False,
    )
    variant = product.default_variants[0] if product.default_variants else None
    actions = [a for a, (sources, _) in PRODUCT_ACTIONS.items() if product.status in sources]
    variants = list(
        ProductVariant.objects
        .filter(product=product, is_deleted=False)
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

    deactivated_by_owner = (
        product.status == Product.Status.INACTIVE and not product.deactivated_by_admin()
    )

    if deactivated_by_owner and 'reactivate' in actions:
        actions.remove('reactivate')

    return render(request, 'staff_panel/product_detail.html', {
        'product': product,
        'variant': variant,
        'variants': variants,
        'unlabeled_default': (
            len(variants) > 1
            and variants[0].is_default
            and not variants[0].title
            and not variants[0].attribute_values.all()
        ),
        'attributes': (
            product.attribute_values
            .select_related('category_attribute__attribute', 'option')
            .order_by('category_attribute__sort_order', 'id')
        ),
        'history': product.status_history.select_related('changed_by').order_by('-created_at', '-id')[:20],
        'actions': actions,
        'deactivated_by_owner': deactivated_by_owner,
        'is_live': product.status == Product.Status.APPROVED and product.seller.is_approved,
    })


@staff_required
@require_POST
def product_action(request, pk, action):
    try:
        change_product_status(product_id=pk, by=request.user, action=action, reason=request.POST.get('reason', ''))
    except Product.DoesNotExist:
        raise Http404
    except ValidationError as exc:
        _report(request, exc)
    else:
        messages.success(request, PRODUCT_DONE[action])

    return _back(request, 'staff:product_detail', pk=pk)


# --------------------------------------------------
# سفارش‌ها (فقط مشاهده)
# --------------------------------------------------

ORDER_TABS = [
    ('PAID', 'پرداخت‌شده'),
    ('UNPAID', 'پرداخت‌نشده'),
    ('REFUNDED', 'بازپرداخت‌شده'),
    ('all', 'همه'),
]


def _choice(request, name, allowed, default=''):
    value = request.GET.get(name, default)
    return value if value in allowed else default


@staff_required
def orders(request):
    q = request.GET.get('q', '').strip().lstrip('#')
    state = _choice(request, 'state', STATE_LABELS)
    range_key = _choice(request, 'range', RANGE_LABELS, 'all')
    filtered = bool(q or state or range_key != 'all')

    base = with_state(in_range(Order.objects.all(), range_key))

    if state:
        base = base.filter(state=state)

    # با جست‌وجو یا فیلتر، همه‌ی سفارش‌ها دیده می‌شوند؛ وگرنه مثلاً «منقضی شده» در
    # زبانه‌ی «پرداخت‌شده» همیشه خالی است.
    status, tabs = _tabs(
        request,
        ORDER_TABS,
        _counts(base, 'payment_status'),
        'all' if filtered else 'PAID',
        keep=('state', 'range'),
    )

    queryset = with_review_flag(base).select_related('user').annotate(
        sellers_count=Count('seller_orders', distinct=True),
    )

    if status != 'all':
        queryset = queryset.filter(payment_status=status)

    if q:
        queryset = search_text(
            queryset,
            q,
            ['user__phone_number', 'user__first_name', 'user__last_name', 'seller_orders__shop_name'],
            by_id=True,
        ).distinct()

    return render(request, 'staff_panel/orders.html', {
        'orders': _page(request, queryset.order_by('-created_at', '-id')),
        'tabs': tabs,
        'status': status,
        'q': q,
        'state': state,
        'states': [(key, label) for key, label, _, _ in STATES],
        'range_key': range_key,
        'ranges': RANGES,
        'filtered': filtered,
        'keep_query': _keep_query(request),
    })


@staff_required
def order_statistics(request):
    range_key = _choice(request, 'range', RANGE_LABELS, 'all')

    return render(request, 'staff_panel/order_stats.html', {
        'stats': order_stats(range_key),
        'groups': GROUPS,
        'range_key': range_key,
        'range_label': RANGE_LABELS[range_key],
        'tabs': [
            {'label': label, 'query': f'range={key}', 'active': key == range_key}
            for key, label in RANGES
        ],
    })


@staff_required
def order_detail(request, pk):
    order = get_object_or_404(Order.objects.select_related('user'), pk=pk)

    return render(request, 'staff_panel/order_detail.html', {
        'order': order,
        'waiting_receipt': order.payments.filter(status=Payment.Status.REVIEW).first(),
        'seller_orders': (
            order.seller_orders
            .select_related('seller')
            .prefetch_related('items')
            .order_by('id')
        ),
        'payments': order.payments.select_related('receipt').order_by('-created_at', '-id'),
        'refunds': Refund.objects.filter(payment__order=order).select_related('seller_order').order_by('-created_at'),
        'disputes': Dispute.objects.filter(seller_order__order=order).select_related('seller_order'),
    })


# --------------------------------------------------
# پشتیبانی
# --------------------------------------------------

SUPPORT_TABS = [
    ('waiting', 'منتظر پاسخ'),
    ('answered', 'پاسخ‌داده‌شده'),
    ('closed', 'بسته‌شده'),
    ('all', 'همه'),
]


@staff_required
def disputes(request):
    """درخواست‌های پشتیبانی خریداران و فروشندگان."""

    base = Dispute.objects.all()
    open_requests = base.filter(status=Dispute.Status.OPEN)
    counts = {
        'waiting': open_requests.filter(answered=False).count(),
        'answered': open_requests.filter(answered=True).count(),
        'closed': base.exclude(status=Dispute.Status.OPEN).count(),
    }
    status, tabs = _tabs(request, SUPPORT_TABS, counts, 'waiting')
    queryset = base.select_related('seller_order', 'user').annotate(
        messages_count=Count('messages', distinct=True),
    )

    if status == 'waiting':
        queryset = queryset.filter(status=Dispute.Status.OPEN, answered=False).order_by('updated_at', 'id')
    elif status == 'answered':
        queryset = queryset.filter(status=Dispute.Status.OPEN, answered=True).order_by('-updated_at', '-id')
    elif status == 'closed':
        queryset = queryset.exclude(status=Dispute.Status.OPEN).order_by('-updated_at', '-id')
    else:
        queryset = queryset.order_by('-updated_at', '-id')

    return render(request, 'staff_panel/disputes.html', {
        'disputes': _page(request, queryset),
        'tabs': tabs,
        'status': status,
        'keep_query': _keep_query(request),
    })


# --------------------------------------------------
# مالی: بازپرداخت، حساب بانکی، تسویه
# --------------------------------------------------

REFUND_TABS = [('PENDING', 'انجام‌نشده'), ('DONE', 'انجام‌شده'), ('CANCELLED', 'لغوشده'), ('all', 'همه')]
ACCOUNT_TABS = [('PENDING', 'در انتظار تأیید'), ('VERIFIED', 'تأییدشده'), ('REJECTED', 'ردشده'), ('all', 'همه')]
PAYOUT_TABS = [('PENDING', 'در انتظار واریز'), ('PAID', 'واریزشده'), ('CANCELLED', 'لغوشده'), ('all', 'همه')]


@staff_required
def finance(request):
    """«مالی و تسویه» در منو؛ رسیدهای واریز اگر سایت واریز به کارت دارد، وگرنه بازپرداخت‌ها."""

    return redirect('staff:receipts' if StaffCounts().show_receipts else 'staff:refunds')


RECEIPT_TABS = [
    ('REVIEW', 'منتظر بررسی'),
    ('approved', 'تأییدشده'),
    ('FAILED', 'ردشده'),
    ('all', 'همه'),
]

# پولی که رسیده است؛ چه سفارش قطعی شده باشد، چه مبلغ برگشت خورده یا باید برگردد
APPROVED_RECEIPTS = (
    Payment.Status.SUCCESS,
    *Payment.NEEDS_REFUND_STATUSES,
    Payment.Status.REFUNDED,
)


@staff_required
def receipts(request):
    """رسیدهای واریز به کارت: دیدن پول در حساب بانکی، بعد تأیید یا رد."""

    base = Payment.objects.filter(gateway=CARD_GATEWAY, receipt__isnull=False)
    counts = _counts(base)
    counts['approved'] = sum(counts.get(status, 0) for status in APPROVED_RECEIPTS)
    status, tabs = _tabs(request, RECEIPT_TABS, counts, 'REVIEW')
    queryset = base.select_related('order__user', 'receipt__reviewed_by')

    if status == 'approved':
        queryset = queryset.filter(status__in=APPROVED_RECEIPTS)
    elif status != 'all':
        queryset = queryset.filter(status=status)

    page = _page(request, queryset.order_by('id' if status == 'REVIEW' else '-id'))
    repeated = repeated_tracking_codes(page.object_list)

    for payment in page:
        payment.amount_rial = payment.amount * 10  # گردش حساب بانکی به ریال است
        payment.repeated_in = repeated[payment.pk]
        payment.order_open = (
            payment.order.status == Order.Status.PENDING_PAYMENT
            and payment.order.payment_status == Order.PaymentStatus.UNPAID
        )

    return render(request, 'staff_panel/receipts.html', {
        'receipts': page,
        'tabs': tabs,
        'status': status,
        'keep_query': _keep_query(request),
        'finance_tab': 'receipts',
        'retry_hours': settings.CARD_RETRY_HOURS,
    })


@staff_required
@require_POST
def receipt_action(request, pk, action):
    try:
        if action == 'approve':
            payment = approve_receipt(payment_id=pk, by=request.user)

            if payment.status == Payment.Status.SUCCESS:
                messages.success(request, f'واریز تأیید شد و سفارش #{payment.order_id} برای فروشنده فرستاده شد.')
            else:
                messages.warning(
                    request,
                    f'واریز تأیید شد، ولی سفارش #{payment.order_id} دیگر قابل انجام نبود؛ '
                    'مبلغ در «بازپرداخت به خریدار» ثبت شد.',
                )
        elif action == 'reject':
            payment = reject_receipt(
                payment_id=pk,
                by=request.user,
                reason=request.POST.get('reason', ''),
                close_order=request.POST.get('close_order') == 'on',
            )
            messages.success(request, f'رسید سفارش #{payment.order_id} رد شد و دلیل آن برای خریدار فرستاده شد.')
        else:
            raise Http404
    except Payment.DoesNotExist:
        raise Http404
    except ValidationError as exc:
        _report(request, exc)

    return _back(request, 'staff:receipts')


@staff_required
def refunds(request):
    base = Refund.objects.all()
    status, tabs = _tabs(request, REFUND_TABS, _counts(base), 'PENDING')
    queryset = base.select_related('payment__order__user', 'seller_order', 'dispute')

    if status != 'all':
        queryset = queryset.filter(status=status)

    return render(request, 'staff_panel/refunds.html', {
        'refunds': _page(request, queryset.order_by('created_at' if status == 'PENDING' else '-created_at')),
        'tabs': tabs,
        'status': status,
        'keep_query': _keep_query(request),
        'finance_tab': 'refunds',
    })


@staff_required
@require_POST
def refund_action(request, pk, action):
    try:
        if action == 'complete':
            complete_refund(refund_id=pk, by=request.user, reference=request.POST.get('reference', ''))
            messages.success(request, 'بازپرداخت انجام‌شده ثبت شد و به خریدار اطلاع داده شد.')
        elif action == 'cancel':
            cancel_refund(refund_id=pk, by=request.user, description=request.POST.get('reason', ''))
            messages.success(request, 'بازپرداخت لغو شد.')
        else:
            raise Http404
    except Refund.DoesNotExist:
        raise Http404
    except ValidationError as exc:
        _report(request, exc)

    return _back(request, 'staff:refunds')


@staff_required
def bank_accounts(request):
    base = SellerBankAccount.objects.filter(is_active=True)
    status, tabs = _tabs(request, ACCOUNT_TABS, _counts(base), 'PENDING')
    queryset = base.select_related('seller__user')

    if status != 'all':
        queryset = queryset.filter(status=status)

    return render(request, 'staff_panel/bank_accounts.html', {
        'accounts': _page(request, queryset.order_by('created_at' if status == 'PENDING' else '-created_at')),
        'tabs': tabs,
        'status': status,
        'keep_query': _keep_query(request),
        'finance_tab': 'accounts',
    })


@staff_required
@require_POST
def bank_account_action(request, pk, action):
    try:
        if action == 'verify':
            verify_bank_account(account_id=pk, by=request.user)
            messages.success(request, 'حساب بانکی تأیید شد.')
        elif action == 'reject':
            reject_bank_account(account_id=pk, by=request.user, reason=request.POST.get('reason', ''))
            messages.success(request, 'حساب بانکی رد شد و دلیل آن برای فروشنده فرستاده شد.')
        else:
            raise Http404
    except SellerBankAccount.DoesNotExist:
        raise Http404
    except ValidationError as exc:
        _report(request, exc)

    return _back(request, 'staff:bank_accounts')


def _payout_candidates():
    """فروشندگانی که مانده‌ی قابل تسویه دارند؛ برای دید کلی قبل از ساخت تسویه."""

    minimum = payout_min_amount()
    rows = []

    sellers_with_money = (
        SellerProfile.objects
        .filter(ledger_entries__isnull=False)
        .distinct()
        .order_by('shop_name')
    )

    for seller in sellers_with_money:
        available = seller_balances(seller)['available']

        if available <= 0:
            continue

        has_account = default_bank_account(seller) is not None
        rows.append({
            'seller': seller,
            'available': available,
            'has_account': has_account,
            'ready': has_account and available >= minimum,
        })

    return rows


@staff_required
def payouts(request):
    base = Payout.objects.all()
    status, tabs = _tabs(request, PAYOUT_TABS, _counts(base), 'PENDING')
    queryset = base.select_related('seller')

    if status != 'all':
        queryset = queryset.filter(status=status)

    candidates = _payout_candidates()

    return render(request, 'staff_panel/payouts.html', {
        'payouts': _page(request, queryset.order_by('created_at' if status == 'PENDING' else '-created_at')),
        'tabs': tabs,
        'status': status,
        'keep_query': _keep_query(request),
        'finance_tab': 'payouts',
        'candidates': candidates,
        'ready_count': sum(1 for row in candidates if row['ready']),
        'min_amount': payout_min_amount(),
    })


@staff_required
@require_POST
def payouts_create(request):
    created = create_due_payouts(created_by=request.user)

    if created:
        messages.success(request, f'{len(created)} تسویه ساخته شد. بعد از واریز، کد پیگیری هرکدام را ثبت کنید.')
    else:
        messages.info(request, 'فروشنده‌ای با مانده‌ی کافی و حساب بانکی تأییدشده نبود.')

    return redirect('staff:payouts')


@staff_required
@require_POST
def payout_action(request, pk, action):
    try:
        if action == 'paid':
            mark_payout_paid(payout_id=pk, by=request.user, reference=request.POST.get('reference', ''))
            messages.success(request, 'واریز ثبت شد و به فروشنده اطلاع داده شد.')
        elif action == 'cancel':
            cancel_payout(payout_id=pk, by=request.user, note=request.POST.get('reason', ''))
            messages.success(request, 'تسویه لغو شد و مبلغ به مانده‌ی فروشنده برگشت.')
        else:
            raise Http404
    except Payout.DoesNotExist:
        raise Http404
    except ValidationError as exc:
        _report(request, exc)

    return _back(request, 'staff:payouts')


# --------------------------------------------------
# نظرها
# --------------------------------------------------

REVIEW_MODELS = {'product': ProductReview, 'seller': SellerReview}
REVIEW_TABS = [('all', 'همه'), ('visible', 'نمایش داده می‌شوند'), ('hidden', 'پنهان‌شده')]


@staff_required
def reviews(request):
    kind = request.GET.get('kind', 'product')
    kind = kind if kind in REVIEW_MODELS else 'product'
    model = REVIEW_MODELS[kind]

    base = model.objects.all()
    counts = {
        'visible': base.filter(is_visible=True).count(),
        'hidden': base.filter(is_visible=False).count(),
    }
    status, tabs = _tabs(request, REVIEW_TABS, counts, 'all')

    for tab in tabs:
        tab['query'] += f'&kind={kind}'

    related = ('user', 'product') if kind == 'product' else ('user', 'seller')
    queryset = base.select_related(*related)

    if status == 'visible':
        queryset = queryset.filter(is_visible=True)
    elif status == 'hidden':
        queryset = queryset.filter(is_visible=False)

    return render(request, 'staff_panel/reviews.html', {
        'reviews': _page(request, queryset.order_by('-created_at', '-id')),
        'tabs': tabs,
        'status': status,
        'kind': kind,
        'keep_query': _keep_query(request),
    })


@staff_required
@require_POST
def review_toggle(request, kind, pk):
    model = REVIEW_MODELS.get(kind)

    if model is None:
        raise Http404

    review = get_object_or_404(model, pk=pk)
    set_visibility(model.objects.filter(pk=review.pk), not review.is_visible)
    messages.success(request, 'نظر پنهان شد.' if review.is_visible else 'نظر دوباره نمایش داده می‌شود.')
    return _back(request, 'staff:reviews')


# --------------------------------------------------
# کاربران
# --------------------------------------------------

USER_TABS = [
    ('all', 'همه'),
    ('buyers', 'خریداران'),
    ('sellers', 'فروشندگان'),
    ('staff', 'مدیران'),
    ('inactive', 'غیرفعال'),
]


def _user_filters():
    return {
        'buyers': Q(seller_profile__isnull=True, is_staff=False),
        'sellers': Q(seller_profile__isnull=False),
        'staff': Q(is_staff=True),
        'inactive': Q(is_active=False),
    }


@staff_required
def users(request):
    filters = _user_filters()
    counts = {key: User.objects.filter(condition).count() for key, condition in filters.items()}
    counts_all = User.objects.count()
    status, tabs = _tabs(request, USER_TABS, counts, 'all')

    for tab in tabs:
        if tab['key'] == 'all':
            tab['count'] = counts_all

    q = request.GET.get('q', '').strip()
    queryset = User.objects.select_related('seller_profile').annotate(
        orders_count=Count('orders', filter=Q(orders__payment_status=Order.PaymentStatus.PAID), distinct=True),
    )

    if status != 'all':
        queryset = queryset.filter(filters[status])

    queryset = search_text(queryset, q, ['phone_number', 'first_name', 'last_name'])

    return render(request, 'staff_panel/users.html', {
        'users': _page(request, queryset.order_by('-date_joined', '-id')),
        'tabs': tabs,
        'status': status,
        'q': q,
        'keep_query': _keep_query(request),
    })


@staff_required
def user_detail(request, pk):
    account = get_object_or_404(User.objects.select_related('seller_profile'), pk=pk)
    paid = account.orders.filter(payment_status=Order.PaymentStatus.PAID)

    return render(request, 'staff_panel/user_detail.html', {
        'account': account,
        'seller': getattr(account, 'seller_profile', None),
        'orders': account.orders.order_by('-created_at', '-id')[:10],
        'paid_count': paid.count(),
        'paid_total': paid.aggregate(v=Sum('total_price'))['v'] or 0,
        'disputes_count': Dispute.objects.filter(user=account).count(),
        'can_toggle': account.pk != request.user.pk and (request.user.is_superuser or not account.is_superuser),
    })


@staff_required
@require_POST
def user_toggle(request, pk):
    activate = request.POST.get('active') == '1'

    try:
        set_user_active(user_id=pk, by=request.user, active=activate)
    except User.DoesNotExist:
        raise Http404
    except ValidationError as exc:
        _report(request, exc)
    else:
        messages.success(request, 'حساب کاربر فعال شد.' if activate else 'حساب کاربر غیرفعال شد و دیگر نمی‌تواند وارد شود.')

    return _back(request, 'staff:user_detail', pk=pk)


# --------------------------------------------------
# تنظیمات
# --------------------------------------------------

@staff_required
def settings_page(request):
    setting = PlatformSetting.objects.filter(singleton_key=1).first()
    error = ''
    value = setting.commission_rate if setting else ''
    payment_form = PaymentMethodForm(initial={
        'payment_method': setting.payment_method if setting else PlatformSetting.PaymentMethod.GATEWAY,
        'card_number': group_card(setting.card_number) if setting else '',
        'card_owner': setting.card_owner if setting else '',
        'card_bank': setting.card_bank if setting else '',
        'card_iban': setting.card_iban if setting else '',
    })

    if request.method == 'POST' and request.POST.get('section') == 'payment':
        payment_form = PaymentMethodForm(request.POST)

        if payment_form.is_valid():
            data = payment_form.cleaned_data

            try:
                set_payment_method(by=request.user, method=data.pop('payment_method'), **data)
            except ValidationError as exc:
                _form_service_errors(payment_form, exc)
            else:
                messages.success(request, 'روش پرداخت ذخیره شد و از همین حالا برای خریداران اعمال می‌شود.')
                return redirect(reverse('staff:settings') + '#payment')

    elif request.method == 'POST':
        value = request.POST.get('commission_rate', '')

        try:
            set_commission_rate(rate=value, by=request.user)
        except ValidationError as exc:
            error = ' '.join(exc.messages)
        else:
            messages.success(request, 'درصد کمیسیون ذخیره شد؛ برای سفارش‌های بعدی اعمال می‌شود.')
            return redirect('staff:settings')

    return render(request, 'staff_panel/settings.html', {
        'setting': setting,
        'value': value,
        'error': error,
        'payment_form': payment_form,
        'gateway_ready': gateway_ready(),
        'card_minutes': settings.CARD_PAYMENT_MINUTES,
        'gateway_minutes': PAYMENT_TIMEOUT_MINUTES,
        'holding_days': holding_days(),
        'payout_min': payout_min_amount(),
        'dispute_days': getattr(settings, 'DISPUTE_WINDOW_DAYS', 14),
        'custom_seller_hours': getattr(settings, 'CUSTOM_ORDER_SELLER_RESPONSE_HOURS', 24),
        'custom_payment_hours': getattr(settings, 'CUSTOM_ORDER_PAYMENT_HOURS', 24),
    }, status=400 if error or payment_form.errors else 200)


# --------------------------------------------------
# ثبت فروشنده، محصول و سفارش توسط مدیر
# --------------------------------------------------

def _form_service_errors(form, exc):
    """خطای سرویس را به فیلد درست فرم (یا خطای کلی) وصل می‌کند."""

    if hasattr(exc, 'error_dict'):
        for field, errors in exc.message_dict.items():
            form.add_error(field if field in form.fields else None, errors)
    else:
        form.add_error(None, exc.messages)


@staff_required
def seller_create(request):
    form = StaffSellerForm(request.POST or None, request.FILES or None)

    if request.method == 'POST' and form.is_valid():
        try:
            seller = create_seller_by_staff(by=request.user, data=form.cleaned_data)
        except ValidationError as exc:
            _form_service_errors(form, exc)
        else:
            messages.success(
                request,
                f'«{seller.shop_name}» ثبت و تأیید شد. فروشنده با شماره‌ی {seller.user.phone_number} وارد پنلش می‌شود '
                'و با اولین ورود قرارداد همکاری را می‌پذیرد.',
            )
            return redirect('staff:seller_detail', pk=seller.pk)

    return render(request, 'staff_panel/seller_form.html', {'form': form})


@staff_required
def product_create(request):
    from sellers.views import product_create_flow

    initial = {}

    if request.GET.get('seller'):
        initial['seller'] = request.GET['seller']

    seller_form = ProductSellerForm(request.POST or None, initial=initial)
    seller = seller_form.cleaned_data['seller'] if request.method == 'POST' and seller_form.is_valid() else None

    product, context = product_create_flow(request, seller, approved_by=request.user)

    if product is not None:
        messages.success(request, f'محصول «{product.title}» برای {product.seller.shop_name} ثبت و تأیید شد.')
        return redirect('staff:product_detail', pk=product.pk)

    # از صفحه‌ی یک فروشگاه آمده باشد، «انصراف» به همان صفحه برمی‌گردد
    shop = SellerProfile.objects.filter(pk=_int(request.GET.get('seller')), is_deleted=False).first()

    context.update({
        'staff_mode': True,
        'seller_form': seller_form,
        'cancel_url': reverse('staff:shop_products', args=[shop.pk]) if shop else reverse('staff:products'),
        'attributes_url': reverse('staff:product_category_attributes'),
    })
    return render(request, 'sellers/add_product.html', context)


@staff_required
def product_category_attributes(request):
    from products.forms import ProductAttributeForm
    from products.models import Category

    category = get_object_or_404(
        Category,
        pk=request.GET.get('category_id'),
        is_active=True,
        is_deleted=False,
    )

    return render(request, 'sellers/partials/product_attributes.html', {
        'attribute_form': ProductAttributeForm(category=category),
    })


@staff_required
def order_create(request):
    form = StaffOrderForm(request.POST or None)
    items = StaffOrderItemFormSet(request.POST or None, prefix='items')

    if request.method == 'POST':
        form_valid = form.is_valid()
        items_valid = items.is_valid()
        chosen = [
            (row.cleaned_data['variant'], row.cleaned_data['supply_type'], row.cleaned_data.get('quantity') or 1)
            for row in items.forms
            if items_valid and row.cleaned_data.get('variant')
        ]

        if items_valid and not chosen:
            items_valid = False
            form.add_error(None, 'دست‌کم یک محصول برای سفارش انتخاب کنید.')

        if form_valid and items_valid:
            try:
                with transaction.atomic():
                    order = create_order_for_customer(by=request.user, data=form.cleaned_data, items=chosen)
            except ValidationError as exc:
                _form_service_errors(form, exc)
            else:
                if order.payment_status == Order.PaymentStatus.PAID:
                    messages.success(request, f'سفارش #{order.pk} ثبت شد و پرداخت‌شده برای فروشنده فرستاده شد.')
                else:
                    messages.success(
                        request,
                        f'سفارش #{order.pk} ثبت شد. مشتری تا {STAFF_ORDER_PAYMENT_HOURS} ساعت از صفحه‌ی سفارش در سایت پرداخت می‌کند.',
                    )
                return redirect('staff:order_detail', pk=order.pk)

    return render(request, 'staff_panel/order_form.html', {
        'form': form,
        'items': items,
        'payment_hours': STAFF_ORDER_PAYMENT_HOURS,
    })




# --------------------------------------------------
# تنوع‌های محصول
# --------------------------------------------------

VARIANT_DONE = {
    'default': 'تنوع اصلی محصول عوض شد.',
    'activate': 'تنوع فعال شد.',
    'deactivate': 'تنوع غیرفعال شد و دیگر به خریداران نمایش داده نمی‌شود.',
}


def _staff_product(pk):
    return get_object_or_404(
        Product.objects.select_related('seller', 'category'),
        pk=pk,
        is_deleted=False,
    )


def _variant_page(request, product, variant=None):
    form = StaffVariantForm(
        request.POST or None,
        instance=variant or ProductVariant(product=product),
        prefix='sale',
    )
    attribute_form = VariantAttributeForm(
        request.POST or None,
        category=product.category,
        variant=variant,
        prefix='attrs',
    )

    if request.method == 'POST':
        sale_ok = form.is_valid()
        attributes_ok = attribute_form.is_valid()

        if sale_ok and attributes_ok:
            data = {field: form.cleaned_data.get(field) for field in VARIANT_SALE_FIELDS}
            data['title'] = form.cleaned_data.get('title') or ''
            data['stock_quantity'] = form.cleaned_data.get('stock_quantity') or 0

            try:
                saved = save_variant(
                    product=product,
                    variant_data=data,
                    attribute_values=attribute_form.get_values(),
                    created_by=request.user,
                    variant_id=variant.pk if variant else None,
                )
            except ValidationError as exc:
                _form_service_errors(form, exc)
            else:
                label = saved.title or 'تنوع اصلی'
                messages.success(
                    request,
                    f'تنوع «{label}» ذخیره شد.' if variant else f'تنوع «{label}» به محصول اضافه شد.',
                )
                return redirect('staff:product_detail', pk=product.pk)

    return render(request, 'staff_panel/variant_form.html', {
        'product': product,
        'variant': variant,
        'form': form,
        'attribute_form': attribute_form,
    })


@staff_required
def product_variant_create(request, pk):
    return _variant_page(request, _staff_product(pk))


@staff_required
def product_variant_edit(request, pk, variant_id):
    product = _staff_product(pk)
    variant = get_object_or_404(
        ProductVariant.objects.select_related('inventory').prefetch_related('attribute_values'),
        pk=variant_id,
        product=product,
        is_deleted=False,
    )
    return _variant_page(request, product, variant)


@staff_required
@require_POST
def product_variant_action(request, pk, variant_id, action):
    product = _staff_product(pk)

    try:
        if action == 'default':
            set_default_variant(product=product, variant_id=variant_id)
        elif action in ('activate', 'deactivate'):
            set_variant_active(product=product, variant_id=variant_id, active=action == 'activate')
        else:
            raise Http404
    except ProductVariant.DoesNotExist:
        raise Http404
    except ValidationError as exc:
        _report(request, exc)
    else:
        messages.success(request, VARIANT_DONE[action])

    return redirect('staff:product_detail', pk=product.pk)


# --------------------------------------------------
# دسته‌ها و ویژگی‌ها
# --------------------------------------------------

def _int(value, default=0):
    try:
        return int(str(value).translate(DIGITS).strip())
    except (TypeError, ValueError):
        return default


def _form_errors(form):
    return ' '.join(str(error) for errors in form.errors.values() for error in errors)


def _category_tree():
    """دسته‌ها به ترتیب درخت (هر زیردسته بعد از دسته‌ی والدش) با عمق هر کدام."""

    categories = list(
        Category.objects
        .filter(is_deleted=False)
        .annotate(
            attribute_count=Count('category_attributes', distinct=True),
            product_count=Count('products', filter=Q(products__is_deleted=False), distinct=True),
        )
        .order_by('sort_order', 'name')
    )
    children = {}

    for category in categories:
        children.setdefault(category.parent_id, []).append(category)

    tree = []

    def walk(parent_id, depth):
        for category in children.get(parent_id, []):
            category.depth = depth
            category.indent = range(depth)
            tree.append(category)

            if depth < 8:
                walk(category.pk, depth + 1)

    walk(None, 0)

    placed = {category.pk for category in tree}

    for category in categories:
        if category.pk not in placed:
            category.depth = 0
            category.indent = range(0)
            tree.append(category)

    return tree


@staff_required
def catalog(request):
    return render(request, 'staff_panel/catalog.html', {
        'categories': _category_tree(),
        'attributes': (
            ProductAttribute.objects
            .annotate(category_count=Count('category_attributes'))
            .order_by('-is_active', 'name')
        ),
        'form': AttributeForm(),
    })


@staff_required
@require_POST
def catalog_attribute_create(request):
    form = AttributeForm(request.POST)

    if not form.is_valid():
        messages.error(request, _form_errors(form))
        return redirect('staff:catalog')

    try:
        attribute = save_attribute(
            name=form.cleaned_data['name'],
            data_type=form.cleaned_data['data_type'],
            is_active=form.cleaned_data['is_active'],
        )
    except ValidationError as exc:
        _report(request, exc)
    else:
        messages.success(request, f'ویژگی «{attribute.name}» ساخته شد؛ حالا از فهرست دسته‌ها آن را به دسته‌ی مناسب اضافه کنید.')

    return redirect('staff:catalog')


@staff_required
def catalog_attribute_edit(request, pk):
    attribute = get_object_or_404(ProductAttribute, pk=pk)
    links = attribute.category_attributes.select_related('category').order_by('category__name')
    form = AttributeForm(
        request.POST or None,
        initial={'name': attribute.name, 'data_type': attribute.data_type, 'is_active': attribute.is_active},
        lock_type=links.exists(),
    )

    if request.method == 'POST' and form.is_valid():
        try:
            save_attribute(
                name=form.cleaned_data['name'],
                data_type=form.cleaned_data['data_type'],
                is_active=form.cleaned_data['is_active'],
                attribute_id=attribute.pk,
            )
        except ValidationError as exc:
            _form_service_errors(form, exc)
        else:
            messages.success(request, 'ویژگی ذخیره شد.')
            return redirect('staff:catalog')

    return render(request, 'staff_panel/catalog_attribute.html', {
        'attribute': attribute,
        'form': form,
        'links': links,
    })


@staff_required
def catalog_category(request, pk):
    category = get_object_or_404(Category.objects.select_related('parent'), pk=pk, is_deleted=False)
    links = list(
        category.category_attributes
        .select_related('attribute')
        .prefetch_related(
            Prefetch('options', queryset=AttributeOption.objects.order_by('sort_order', 'id')),
        )
        .annotate(
            product_uses=Count('product_values', distinct=True),
            variant_uses=Count('variant_values', distinct=True),
        )
        .order_by('sort_order', 'id')
    )

    return render(request, 'staff_panel/catalog_category.html', {
        'category': category,
        'links': links,
        'attach_form': AttachAttributeForm(category=category),
        'product_count': category.products.filter(is_deleted=False).count(),
    })


@staff_required
@require_POST
def catalog_category_attach(request, pk):
    category = get_object_or_404(Category, pk=pk, is_deleted=False)
    form = AttachAttributeForm(request.POST, category=category)

    if not form.is_valid():
        messages.error(request, _form_errors(form))
        return redirect('staff:catalog_category', pk=pk)

    try:
        with transaction.atomic():
            attribute = form.cleaned_data['attribute'] or save_attribute(
                name=form.cleaned_data['new_name'],
                data_type=form.cleaned_data['new_type'],
            )
            attach_attribute(
                category=category,
                attribute=attribute,
                is_variant=form.cleaned_data['is_variant'],
                is_required=form.cleaned_data['is_required'],
            )
    except ValidationError as exc:
        _report(request, exc)
    else:
        note = ' حالا گزینه‌هایش را اضافه کنید.' if attribute.data_type == ProductAttribute.DataType.OPTION else ''
        messages.success(request, f'«{attribute.name}» به دسته‌ی «{category.name}» اضافه شد.{note}')

    return redirect('staff:catalog_category', pk=pk)


def _link(pk):
    return get_object_or_404(CategoryAttribute.objects.select_related('attribute'), pk=pk)


@staff_required
@require_POST
def catalog_link_update(request, pk):
    link = _link(pk)

    try:
        update_link(
            link_id=link.pk,
            is_variant=request.POST.get('is_variant') == 'on',
            is_required=request.POST.get('is_required') == 'on',
            sort_order=_int(request.POST.get('sort_order'), link.sort_order),
        )
    except ValidationError as exc:
        _report(request, exc)
    else:
        messages.success(request, f'تنظیم «{link.attribute.name}» ذخیره شد.')

    return redirect('staff:catalog_category', pk=link.category_id)


@staff_required
@require_POST
def catalog_link_remove(request, pk):
    link = _link(pk)

    try:
        name = remove_link(link_id=link.pk)
    except ValidationError as exc:
        _report(request, exc)
    else:
        messages.success(request, f'«{name}» از این دسته برداشته شد.')

    return redirect('staff:catalog_category', pk=link.category_id)


@staff_required
@require_POST
def catalog_option_add(request, pk):
    link = _link(pk)

    try:
        created = add_options(link_id=link.pk, text=request.POST.get('values', ''))
    except ValidationError as exc:
        _report(request, exc)
    else:
        messages.success(request, f'{len(created)} گزینه به «{link.attribute.name}» اضافه شد.')

    return redirect(reverse('staff:catalog_category', args=[link.category_id]) + f'#link-{link.pk}')


@staff_required
@require_POST
def catalog_option_action(request, pk, action):
    if action not in OPTION_ACTIONS:
        raise Http404

    option = get_object_or_404(AttributeOption.objects.select_related('category_attribute'), pk=pk)
    link = option.category_attribute

    try:
        done = option_action(option_id=option.pk, action=action, value=request.POST.get('value', ''))
    except ValidationError as exc:
        _report(request, exc)
    else:
        messages.success(request, f'گزینه‌ی «{option.value}» {done}.')

    return redirect(reverse('staff:catalog_category', args=[link.category_id]) + f'#link-{link.pk}')
