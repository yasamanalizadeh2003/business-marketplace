
from collections import defaultdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from cart.models import Cart
from orders.models import Order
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

        shipping_methods = ShippingMethod.objects.filter(
            seller=seller,
            is_active=True,
        )

        sellers_data.append({
            'seller': seller,
            'items': seller_items,
            'shipping_methods': shipping_methods,
            'subtotal': sum(item.total_price for item in seller_items),
        })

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

            messages.success(
                request,
                f'سفارش شما با شماره {order.pk} ثبت شد.'
            )

            return redirect(
                'orders:checkout_success',
                order_id=order.pk,
            )

        except ValidationError as error:
            for message in error.messages:
                messages.error(request, message)

    total_price = sum(item.total_price for item in items)

    return render(request, 'orders/checkout.html', {
        'items': items,
        'addresses': addresses,
        'sellers_data': sellers_data,
        'total_price': total_price,
    })


@login_required
def checkout_success(request, order_id):
    order = get_object_or_404(
        Order.objects.prefetch_related('seller_orders__items'),
        pk=order_id,
        user=request.user,
    )

    return render(request, 'orders/checkout_success.html', {
        'order': order,
    })
