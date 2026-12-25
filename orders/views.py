
import mimetypes
from collections import defaultdict

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Prefetch
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from cart.models import Cart
from core.ajax_forms import add_service_errors, ajax_errors, ajax_redirect, wants_ajax
from orders.card_payments import (
    CARD_GATEWAY,
    LATE,
    OPEN,
    platform_card,
    receipt_state,
    submit_receipt,
)
from orders.forms import CardReceiptForm, RefundCardForm
from orders.models import (
    CardReceipt,
    Order,
    OrderItem,
    Payment,
    SellerOrder,
    SellerOrderStatusHistory,
)
from orders.payment_services import (
    order_is_payable,
    pays_by_card,
    process_callback,
    start_payment,
    with_review_flag,
)
from orders.stages import build_steps
from orders.services import create_order
from sellers.models import ShippingMethod
from users.models import CustomerAddress


@login_required
@require_http_methods(["GET", "POST"])
def checkout(request):
    cart = Cart.objects.filter(user=request.user).first()

    if not cart:
        messages.error(request, 'سبد خرید شما خالی است.')
        return redirect('cart:detail')

    items = list(
        cart.items.select_related(
            'variant',
            'variant__product',
            'variant__product__seller',
        ).all()
    )

    if not items:
        messages.error(request, 'سبد خرید شما خالی است.')
        return redirect('cart:detail')

    addresses = CustomerAddress.objects.filter(
        profile__user=request.user,
        is_active=True,
    ).select_related('city__province')

    if not addresses.exists():
        messages.error(
            request,
            'برای ثبت سفارش ابتدا یک آدرس فعال ثبت کنید.'
        )
        return redirect('users:address_list')

    grouped_items = defaultdict(list)

    for item in items:
        seller = item.variant.product.seller
        grouped_items[seller.pk].append(item)

    sellers_data = []

    for seller_id, seller_items in grouped_items.items():
        seller = seller_items[0].variant.product.seller

        # ارزان‌ترین روش ارسال، پیش‌فرض انتخاب می‌شود.
        shipping_methods = list(
            ShippingMethod.objects
            .filter(seller=seller, is_active=True)
            .order_by('cost', 'id')
        )

        sellers_data.append({
            'seller': seller,
            'items': seller_items,
            'shipping_methods': shipping_methods,
            'selected_method_id': shipping_methods[0].pk if shipping_methods else None,
            'subtotal': sum(item.total_price for item in seller_items),
        })

    selected_address_id = next(
        (address.pk for address in addresses if address.is_default),
        addresses[0].pk,
    )

    if request.method == 'POST':
        address_id = request.POST.get('address_id')
        customer_note = request.POST.get('customer_note', '').strip()

        shipping_methods = {
            seller_data['seller'].pk: request.POST.get(
                f"shipping_method_{seller_data['seller'].pk}"
            )
            for seller_data in sellers_data
        }

        try:
            order = create_order(
                user=request.user,
                address_id=address_id,
                shipping_methods=shipping_methods,
                customer_note=customer_note,
            )
        except ValidationError as error:
            for message in error.messages:
                messages.error(request, message)

            # انتخاب‌های خریدار بعد از خطا حفظ می‌شوند.
            if str(address_id).isdigit() and any(a.pk == int(address_id) for a in addresses):
                selected_address_id = int(address_id)

            for seller_data in sellers_data:
                chosen = shipping_methods.get(seller_data['seller'].pk)

                if str(chosen).isdigit() and any(m.pk == int(chosen) for m in seller_data['shipping_methods']):
                    seller_data['selected_method_id'] = int(chosen)
        else:
            # سفارش ثبت شد؛ بدون صفحه‌ی میانی به درگاه پرداخت یا صفحه‌ی واریز به کارت می‌رویم.
            return _go_to_payment(request, order)

    for seller_data in sellers_data:
        seller_data['shipping_cost'] = next(
            (m.cost for m in seller_data['shipping_methods'] if m.pk == seller_data['selected_method_id']),
            0,
        )

    total_price = sum(item.total_price for item in items)
    shipping_total = sum(seller_data['shipping_cost'] for seller_data in sellers_data)

    return render(request, 'orders/checkout.html', {
        'items': items,
        'addresses': addresses,
        'selected_address_id': selected_address_id,
        'sellers_data': sellers_data,
        'products_total': sum(item.products_total for item in items),
        'gift_total': sum(item.gift_total for item in items),
        'total_price': total_price,
        'shipping_total': shipping_total,
        'payable_total': total_price + shipping_total,
        'can_submit': all(seller_data['shipping_methods'] for seller_data in sellers_data),
        'card_minutes': settings.CARD_PAYMENT_MINUTES,
    })


def _go_to_payment(request, order):
    """شروع پرداخت سفارش؛ اگر درگاه در دسترس نبود، صفحه‌ی سفارش با امکان پرداخت دوباره."""

    try:
        redirect_url = start_payment(
            order_id=order.pk,
            user=request.user,
            callback_url=request.build_absolute_uri(
                reverse('orders:payment_callback')
            ),
        )
    except ValidationError as error:
        messages.error(
            request,
            f'سفارش #{order.pk} ثبت شد اما اتصال به درگاه پرداخت انجام نشد: '
            f'{" ".join(error.messages)} از همین صفحه دوباره پرداخت کنید.',
        )
        return redirect('orders:order_detail', order_id=order.pk)

    return redirect(redirect_url)


@login_required
def checkout_success(request, order_id):
    """صفحه‌ی میانی قدیمی حذف شده؛ نشانی‌های قدیمی به صفحه‌ی سفارش می‌روند."""

    get_object_or_404(Order, pk=order_id, user=request.user)
    return redirect('orders:order_detail', order_id=order_id)


def _order_queryset(user):
    return (
        with_review_flag(Order.objects.all())
        .filter(user=user)
        .prefetch_related(
            Prefetch(
                'seller_orders',
                queryset=SellerOrder.objects.order_by('id').prefetch_related(
                    Prefetch('items', queryset=OrderItem.objects.order_by('id')),
                    Prefetch(
                        'status_history',
                        queryset=SellerOrderStatusHistory.objects.order_by('created_at', 'id'),
                    ),
                ),
            ),
        )
    )


@login_required
def order_list(request):
    orders = _order_queryset(request.user).order_by('-created_at', '-id')
    page_obj = Paginator(orders, 10).get_page(request.GET.get('page'))

    for order in page_obj:
        order.is_payable = order_is_payable(order)

    return render(request, 'orders/order_list.html', {
        'orders': page_obj,
    })


@login_required
def order_detail(request, order_id):
    order = get_object_or_404(_order_queryset(request.user), pk=order_id)

    seller_orders = list(order.seller_orders.all())

    from disputes.services import dispute_eligibility
    from reviews.models import SellerReview

    reviewed = set(
        SellerReview.objects
        .filter(seller_order__in=seller_orders)
        .values_list('seller_order_id', flat=True)
    )

    for seller_order in seller_orders:
        seller_order.can_review = seller_order.status == SellerOrder.Status.SHIPPED
        seller_order.has_review = seller_order.pk in reviewed
        seller_order.can_dispute = dispute_eligibility(seller_order, request.user)[0]
        seller_order.dispute_list = list(seller_order.disputes.all())
        seller_order.refund_list = list(seller_order.refunds.all())
        seller_order.steps = (
            build_steps(seller_order, seller_order.status_history.all())
            if order.payment_status == Order.PaymentStatus.PAID
            else None
        )

    last_payment = order.payments.order_by('-created_at', '-id').first()

    return render(request, 'orders/order_detail.html', {
        'order': order,
        'seller_orders': seller_orders,
        'is_payable': order_is_payable(order),
        'last_payment': last_payment,
        'needs_refund_statuses': Payment.NEEDS_REFUND_STATUSES,
        'waiting_receipt': (
            order.payments.select_related('receipt').filter(status=Payment.Status.REVIEW).first()
            if order.in_review else None
        ),
        'forgotten_receipt': _may_have_forgotten_receipt(order),
        **_refund_card_context(order),
    })


def _may_have_forgotten_receipt(order):
    """
    شاید خریدار پول را به کارت واریز کرده و رسیدش جا مانده باشد: مهلت گذشته، یا مدیر
    وسط کار به درگاه برگشته است. وقتی دکمه‌ی پرداخت همان صفحه را باز می‌کند، لینک جدا لازم نیست.
    """

    state = receipt_state(order)

    if state not in (OPEN, LATE) or platform_card() is None:
        return False

    if pays_by_card():
        return state == LATE

    return order.payments.filter(gateway=CARD_GATEWAY).exists()


def _refund_card_context(order):
    """فرم کارت برگشت پول، اگر سفارش بازپرداختی دارد که باید کارت‌به‌کارت شود."""

    from disputes.services import pending_card_refunds

    refunds = list(pending_card_refunds(order))

    if not refunds:
        return {}

    saved = next((refund for refund in refunds if refund.card_number), None)

    return {
        'refund_total': sum(refund.amount for refund in refunds),
        'refund_card': saved,
        'refund_form': RefundCardForm(initial={
            'card_owner': saved.card_owner if saved else order.user.get_full_name(),
        }),
    }


@login_required
@require_POST
def payment_start(request, order_id):
    try:
        redirect_url = start_payment(
            order_id=order_id,
            user=request.user,
            callback_url=request.build_absolute_uri(
                reverse('orders:payment_callback')
            ),
        )
    except Order.DoesNotExist:
        raise Http404
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
        return redirect('orders:order_detail', order_id=order_id)

    return redirect(redirect_url)


# --------------------------------------------------
# واریز به کارت
# --------------------------------------------------

@login_required
@require_http_methods(['GET', 'POST'])
def card_payment(request, order_id):
    """
    شماره کارت چارسو و فرم رسید. وقتی مهلت گذشته یا مدیر به درگاه برگشته، شماره کارت
    نشان داده نمی‌شود و فقط فرم رسید می‌ماند، برای کسی که قبلاً واریز کرده است.
    """

    order = get_object_or_404(Order, pk=order_id, user=request.user)
    detail_url = reverse('orders:order_detail', args=[order.pk])
    card = platform_card()
    state = receipt_state(order)

    # رسید در حال بررسی، سفارش پرداخت‌شده یا سفارشی که خیلی از مهلتش گذشته: وضعیت در صفحه‌ی سفارش است
    if card is None or state not in (OPEN, LATE):
        return ajax_redirect(detail_url) if wants_ajax(request) else redirect(detail_url)

    form = CardReceiptForm(request.POST or None, request.FILES or None)

    if request.method == 'POST':
        if form.is_valid():
            try:
                submit_receipt(order_id=order.pk, user=request.user, **form.cleaned_data)
            except ValidationError as exc:
                add_service_errors(form, exc)
            else:
                messages.success(
                    request,
                    'رسید شما ثبت شد. بعد از بررسی واریز، نتیجه را در همین صفحه و اعلان‌ها می‌بینید.',
                )
                return ajax_redirect(detail_url) if wants_ajax(request) else redirect(detail_url)

        if wants_ajax(request):
            return ajax_errors(form)

    rejected = (
        order.payments
        .filter(gateway=CARD_GATEWAY, status=Payment.Status.FAILED)
        .order_by('-id')
        .first()
    )

    return render(request, 'orders/card_payment.html', {
        'order': order,
        'card': card,
        'show_card': state == OPEN and card.payment_method == card.PaymentMethod.CARD,
        'expired': state == LATE,
        'order_closed': order.status != Order.Status.PENDING_PAYMENT,
        'form': form,
        'rejected': rejected,
        'over_limit': order.total_price > settings.CARD_DAILY_LIMIT,
        'daily_limit': settings.CARD_DAILY_LIMIT,
        'amount_rial': order.total_price * 10,
    }, status=400 if form.errors else 200)


@login_required
@require_GET
def receipt_image(request, payment_id):
    """تصویر رسید را فقط خود خریدار و مدیرها می‌بینند."""

    receipt = get_object_or_404(
        CardReceipt.objects.select_related('payment__order'),
        payment_id=payment_id,
    )

    if receipt.payment.order.user_id != request.user.pk and not request.user.is_staff:
        raise Http404

    try:
        handle = receipt.image.open('rb')
    except FileNotFoundError:
        raise Http404

    content_type = mimetypes.guess_type(receipt.image.name)[0] or 'application/octet-stream'
    response = FileResponse(handle, content_type=content_type)
    response['Cache-Control'] = 'private, max-age=3600'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@login_required
@require_POST
def refund_card(request, order_id):
    """کارتی که پول بازپرداخت این سفارش باید به آن واریز شود."""

    from disputes.services import set_refund_card

    order = get_object_or_404(Order, pk=order_id, user=request.user)
    form = RefundCardForm(request.POST)

    if form.is_valid():
        try:
            set_refund_card(order=order, **form.cleaned_data)
        except ValidationError as exc:
            add_service_errors(form, exc)
        else:
            messages.success(request, 'شماره کارت ثبت شد. بعد از واریز، کد پیگیری را به شما اطلاع می‌دهیم.')
            return redirect(reverse('orders:order_detail', args=[order.pk]) + '#refund-card')

    for errors in form.errors.values():
        for error in errors:
            messages.error(request, error)

    return redirect(reverse('orders:order_detail', args=[order.pk]) + '#refund-card')


@require_GET
def payment_callback(request):
    """بازگشت از درگاه؛ نام پارامترها طبق زرین‌پال: Authority و Status."""

    authority = request.GET.get('Authority', '').strip()
    status = request.GET.get('Status', '').strip()

    try:
        payment = process_callback(authority=authority, status=status)
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
        return redirect('orders:order_list')

    if payment.status == Payment.Status.SUCCESS:
        messages.success(
            request,
            f'پرداخت با موفقیت انجام شد. کد پیگیری: {payment.gateway_reference}',
        )
    elif payment.status in Payment.NEEDS_REFUND_STATUSES:
        messages.warning(
            request,
            'مبلغ پرداخت شد ولی سفارش قابل ثبت نبود (مهلت تمام شده یا سفارش قبلاً پرداخت شده). '
            'مبلغ به شما برگردانده می‌شود.',
        )
    else:
        messages.error(
            request,
            payment.failure_reason or 'پرداخت ناموفق بود.',
        )

    return redirect('orders:order_detail', order_id=payment.order_id)


@require_GET
def fake_gateway(request, authority):
    """صفحه درگاه آزمایشی؛ فقط در حالت DEBUG."""

    if not settings.DEBUG:
        raise Http404

    payment = get_object_or_404(
        Payment.objects.select_related('order'),
        gateway='fake',
        gateway_token=authority,
    )

    callback_url = reverse('orders:payment_callback')

    return render(request, 'orders/fake_gateway.html', {
        'payment': payment,
        'success_url': f'{callback_url}?Authority={authority}&Status=OK',
        'cancel_url': f'{callback_url}?Authority={authority}&Status=NOK',
    })
