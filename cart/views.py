
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from cart.models import Cart, CartItem
from cart.services import (
    add_item,
    get_session_cart,
    get_variant,
    save_session_cart,
    validate_variant,
)


PERSIAN_DIGITS = str.maketrans(
    '۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩',
    '01234567890123456789',
)


def error_text(error):
    """متن خوانای خطا برای کاربر؛ بدون قالب ['...'] لیست پایتون."""
    if isinstance(error, ValidationError):
        return ' '.join(error.messages)
    return 'درخواست نامعتبر است.'


def parse_quantity(raw_value, *, allow_zero=False):
    try:
        quantity = int(str(raw_value).strip().translate(PERSIAN_DIGITS))
    except (TypeError, ValueError):
        raise ValidationError('تعداد واردشده معتبر نیست.')

    if allow_zero and quantity < 0:
        raise ValidationError('تعداد نمی‌تواند منفی باشد.')

    if not allow_zero and quantity < 1:
        raise ValidationError('تعداد باید حداقل یک باشد.')

    return quantity


def safe_next_url(request, fallback='cart:detail'):
    """فقط آدرس‌های داخل همین سایت برای بازگشت پذیرفته می‌شوند."""
    next_url = request.POST.get('next')

    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url

    return fallback


def cart_detail(request):
    if request.user.is_authenticated:
        cart, _ = Cart.objects.get_or_create(user=request.user)

        items = (
            cart.items
            .select_related(
                'variant',
                'variant__product',
                'variant__product__seller',
            )
            .all()
        )
        total_items = sum(item.quantity for item in items)
        total_price = sum(item.total_price for item in items)

    else:
        cart = None
        items = []

        for key, data in get_session_cart(request).items():
            try:
                variant = get_variant(data['variant_id'])
            except (ValidationError, KeyError, ValueError, TypeError):
                continue

            items.append({
                'variant': variant,
                'supply_type': data['supply_type'],
                'quantity': data['quantity'],
                'unit_price': data['unit_price'],
                'total_price': data['unit_price'] * data['quantity'],
            })

        total_items = sum(item['quantity'] for item in items)
        total_price = sum(item['total_price'] for item in items)

    return render(request, 'cart/cart_detail.html', {
        'cart': cart,
        'items': items,
        'total_items': total_items,
        'total_price': total_price,
    })


def wants_json(request):
    return 'application/json' in request.headers.get('Accept', '')


def current_quantity(request, variant_id, supply_type):
    if request.user.is_authenticated:
        return CartItem.objects.filter(
            cart__user=request.user,
            variant_id=variant_id,
            supply_type=supply_type,
        ).values_list('quantity', flat=True).first() or 0

    key = f'{variant_id}:{supply_type}'
    item = get_session_cart(request).get(key, {})
    return item.get('quantity', 0)



def cart_json_response(request, variant, supply_type, message=''):
    quantity = current_quantity(
        request,
        variant.id,
        supply_type,
    )

    if request.user.is_authenticated:
        items = CartItem.objects.filter(
            cart__user=request.user
        )

        total_items = sum(item.quantity for item in items)
        total_price = sum(
            item.quantity * item.unit_price
            for item in items
        )

        current_item = items.filter(
            variant=variant,
            supply_type=supply_type,
        ).first()

        item_total = (
            current_item.quantity * current_item.unit_price
            if current_item else 0
        )

    else:
        cart_data = get_session_cart(request)

        total_items = sum(
            int(item.get('quantity', 0))
            for item in cart_data.values()
        )

        total_price = sum(
            int(item.get('quantity', 0))
            * int(item.get('unit_price', 0))
            for item in cart_data.values()
        )

        key = f'{variant.id}:{supply_type}'
        current_item = cart_data.get(key)

        item_total = (
            int(current_item['quantity'])
            * int(current_item['unit_price'])
            if current_item else 0
        )

    max_quantity = None

    if supply_type == CartItem.SupplyType.STOCK:
        try:
            max_quantity = variant.inventory.available_quantity
        except Exception:
            max_quantity = 0

    elif supply_type == CartItem.SupplyType.PREORDER:
        max_quantity = variant.preorder_max_qty

    return JsonResponse({
        'success': True,
        'quantity': quantity,
        'item_total': item_total,
        'total_items': total_items,
        'total_price': total_price,
        'max_quantity': max_quantity,
        'message': message,
    })


@require_POST
def add_to_cart(request, variant_id):
    supply_type = request.POST.get('supply_type')
    is_ajax = wants_json(request)

    try:
        quantity = parse_quantity(request.POST.get('quantity', 1))

        add_item(
            request,
            variant_id,
            supply_type,
            quantity,
        )

        variant = get_variant(variant_id)
        message = 'محصول به سبد خرید اضافه شد.'

        if is_ajax:
            return cart_json_response(
                request,
                variant,
                supply_type,
                message,
            )

        messages.success(request, message)

    except (ValidationError, ValueError, TypeError) as error:
        if is_ajax:
            return JsonResponse({
                'success': False,
                'message': error_text(error),
                'quantity': current_quantity(
                    request,
                    variant_id,
                    supply_type,
                ),
            }, status=400)

        messages.error(request, error_text(error))

    return redirect(safe_next_url(request))


@require_POST
def update_cart_item(request, variant_id, supply_type):
    is_ajax = wants_json(request)

    try:
        quantity = parse_quantity(
            request.POST.get('quantity', 1),
            allow_zero=True,
        )

        variant = get_variant(variant_id)

        if request.user.is_authenticated:
            cart = get_object_or_404(Cart, user=request.user)

            item = get_object_or_404(
                CartItem,
                cart=cart,
                variant=variant,
                supply_type=supply_type,
            )

            if quantity == 0:
                item.delete()
            else:
                unit_price = validate_variant(
                    variant,
                    supply_type,
                    quantity,
                )

                item.quantity = quantity
                item.unit_price = unit_price
                item.save(update_fields=[
                    'quantity',
                    'unit_price',
                    'updated_at',
                ])

        else:
            cart_data = get_session_cart(request)
            key = f'{variant_id}:{supply_type}'

            if key not in cart_data:
                raise ValidationError('این محصول در سبد خرید نیست.')

            if quantity == 0:
                del cart_data[key]
                save_session_cart(request, cart_data)
            else:
                unit_price = validate_variant(
                    variant,
                    supply_type,
                    quantity,
                )

                cart_data[key]['quantity'] = quantity
                cart_data[key]['unit_price'] = unit_price
                save_session_cart(request, cart_data)

        message = (
            'محصول از سبد خرید حذف شد.'
            if quantity == 0
            else 'تعداد محصول به‌روزرسانی شد.'
        )

        if is_ajax:
            return cart_json_response(
                request,
                variant,
                supply_type,
                message,
            )

        messages.success(request, message)

    except (ValidationError, ValueError, TypeError) as error:
        if is_ajax:
            return JsonResponse({
                'success': False,
                'message': error_text(error),
                'quantity': current_quantity(
                    request,
                    variant_id,
                    supply_type,
                ),
            }, status=400)

        messages.error(request, error_text(error))

    return redirect('cart:detail')


@require_POST
def remove_cart_item(request, variant_id, supply_type):
    if request.user.is_authenticated:
        CartItem.objects.filter(
            cart__user=request.user,
            variant_id=variant_id,
            supply_type=supply_type,
        ).delete()

    else:
        cart_data = get_session_cart(request)
        key = f'{variant_id}:{supply_type}'

        if key in cart_data:
            del cart_data[key]
            save_session_cart(request, cart_data)

    if wants_json(request):
        return JsonResponse({
            'success': True,
            'quantity': 0,
            'message': 'محصول از سبد خرید حذف شد.',
        })

    messages.success(request, 'محصول از سبد خرید حذف شد.')
    return redirect('cart:detail')
