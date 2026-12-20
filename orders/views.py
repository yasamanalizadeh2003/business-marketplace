
from collections import defaultdict

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from cart.models import Cart
from orders.models import (
    Order,
    OrderItem,
    Payment,
    SellerOrder,
    SellerOrderStatusHistory,
)
from orders.payment_services import order_is_payable, process_callback, start_payment
from orders.stages import build_steps
from orders.services import create_order
from orders.workflow import (
    ACTION_LABELS,
    BUYER,
    allowed_transitions,
    change_seller_order_status,
)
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
            # سفارش ثبت شد؛ بدون صفحه‌ی میانی مستقیم به درگاه پرداخت می‌رویم.
            return _go_to_gateway(request, order)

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
    })


def _go_to_gateway(request, order):
    """شروع پرداخت سفارش و رفتن به درگاه؛ اگر درگاه در دسترس نبود، صفحه‌ی سفارش با امکان پرداخت دوباره."""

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
        Order.objects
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
        seller_order.buyer_actions = [
            (status, ACTION_LABELS[status])
            for status in allowed_transitions(seller_order, BUYER)
        ]
        seller_order.can_review = seller_order.status == SellerOrder.Status.COMPLETED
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
    })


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
            'مبلغ به حساب شما برگردانده می‌شود.',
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


@login_required
@require_POST
def confirm_delivery(request, seller_order_id):
    try:
        seller_order = change_seller_order_status(
            seller_order_id=seller_order_id,
            to_status=SellerOrder.Status.COMPLETED,
            actor=request.user,
            role=BUYER,
        )
    except SellerOrder.DoesNotExist:
        raise Http404
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
        order_id = (
            SellerOrder.objects
            .filter(pk=seller_order_id, order__user=request.user)
            .values_list('order_id', flat=True)
            .first()
        )
        if order_id is None:
            raise Http404
        return redirect('orders:order_detail', order_id=order_id)

    messages.success(request, 'دریافت سفارش ثبت شد. ممنون از خرید شما.')
    return redirect('orders:order_detail', order_id=seller_order.order_id)
