
from django.core.exceptions import ValidationError
from django.db import transaction

from cart.models import Cart, CartItem
from products.models import ProductVariant, Inventory, Product


SESSION_CART_KEY = 'cart'


def get_variant(variant_id):
    try:
        return (
            ProductVariant.objects
            .select_related(
                'product',
                'product__seller',
                'product__category',
                'inventory',
            )
            .get(pk=variant_id)
        )
    except ProductVariant.DoesNotExist:
        raise ValidationError('تنوع محصول پیدا نشد.')


def validate_variant(variant, supply_type, quantity):
    product = variant.product
    seller = product.seller
    category = product.category

    if not variant.is_active or variant.is_deleted:
        raise ValidationError('این تنوع محصول در دسترس نیست.')

    if (
        product.status != Product.Status.APPROVED
        or product.is_deleted
    ):
        raise ValidationError('این محصول در دسترس نیست.')

    if (
        seller.status != seller.Status.APPROVED
        or seller.is_deleted
        or not seller.is_accepting_orders
    ):
        raise ValidationError('فروشنده در حال حاضر سفارش نمی‌پذیرد.')

    if not category.is_active or category.is_deleted:
        raise ValidationError('دسته‌بندی این محصول فعال نیست.')

    if quantity < 1:
        raise ValidationError('تعداد باید حداقل یک باشد.')


    if supply_type == CartItem.SupplyType.STOCK:
        if not variant.has_stock:
            raise ValidationError('این تنوع موجودی آماده ندارد.')

        try:
            inventory = variant.inventory
        except Inventory.DoesNotExist:
            raise ValidationError('اطلاعات موجودی این محصول ثبت نشده است.')

        if inventory.available_quantity < quantity:
            raise ValidationError('موجودی کافی نیست.')

        return variant.stock_price

    if supply_type == CartItem.SupplyType.PREORDER:
        if not variant.accepts_preorders:
            raise ValidationError('این تنوع پیش‌سفارش نمی‌پذیرد.')

        if (
            variant.preorder_pricing_type
            != ProductVariant.PricingType.FIXED
        ):
            raise ValidationError(
                'قیمت این محصول توافقی است و امکان افزودن مستقیم به سبد را ندارد.'
            )

        if (
            variant.preorder_min_qty
            and quantity < variant.preorder_min_qty
        ):
            raise ValidationError(
                'تعداد کمتر از حداقل مقدار پیش‌سفارش است.'
            )

        if (
            variant.preorder_max_qty
            and quantity > variant.preorder_max_qty
        ):
            raise ValidationError(
                'تعداد بیشتر از حداکثر مقدار پیش‌سفارش است.'
            )

        return variant.preorder_price

    raise ValidationError('نوع عرضه نامعتبر است.')


def get_session_cart(request):
    return request.session.get(SESSION_CART_KEY, {})


def save_session_cart(request, cart_data):
    request.session[SESSION_CART_KEY] = cart_data
    request.session.modified = True


def add_item(request, variant_id, supply_type, quantity=1):
    if quantity < 1:
        raise ValidationError('تعداد باید حداقل یک باشد.')

    variant = get_variant(variant_id)

    if request.user.is_authenticated:
        return add_database_item(
            request.user,
            variant,
            supply_type,
            quantity,
        )

    cart_data = get_session_cart(request)
    key = f'{variant_id}:{supply_type}'

    old_item = cart_data.get(key, {})
    new_quantity = old_item.get('quantity', 0) + quantity

    unit_price = validate_variant(
        variant,
        supply_type,
        new_quantity,
    )

    cart_data[key] = {
        'variant_id': variant.id,
        'supply_type': supply_type,
        'quantity': new_quantity,
        'unit_price': unit_price,
    }

    save_session_cart(request, cart_data)

    return cart_data[key]


@transaction.atomic
def add_database_item(user, variant, supply_type, quantity=1):
    cart, _ = Cart.objects.get_or_create(user=user)

    item = (
        CartItem.objects
        .select_for_update()
        .filter(
            cart=cart,
            variant=variant,
            supply_type=supply_type,
        )
        .first()
    )

    current_quantity = item.quantity if item else 0
    new_quantity = current_quantity + quantity

    unit_price = validate_variant(
        variant,
        supply_type,
        new_quantity,
    )

    if item:
        item.quantity = new_quantity
        item.unit_price = unit_price
        item.save(update_fields=['quantity', 'unit_price', 'updated_at'])
    else:
        CartItem.objects.create(
            cart=cart,
            variant=variant,
            supply_type=supply_type,
            quantity=new_quantity,
            unit_price=unit_price,
        )

    return cart



@transaction.atomic
def merge_session_cart(request, user):
    """
    انتقال سبد مهمان به سبد کاربر بعد از ورود.

    سبد Session در هر حال پاک می‌شود تا ادغام دوباره در همین Session
    تعداد اقلام را دو برابر نکند. تعداد اقلامی که منتقل نشدند برگردانده می‌شود.
    """
    session_cart = get_session_cart(request)

    if not session_cart:
        return 0

    cart, _ = Cart.objects.get_or_create(user=user)

    invalid_items = []

    for key, data in session_cart.items():
        try:
            variant = get_variant(data['variant_id'])
            supply_type = data['supply_type']
            quantity = int(data['quantity'])

            if quantity < 1:
                raise ValidationError('تعداد نامعتبر است.')

            item = (
                CartItem.objects
                .select_for_update()
                .filter(
                    cart=cart,
                    variant=variant,
                    supply_type=supply_type,
                )
                .first()
            )

            current_quantity = item.quantity if item else 0
            new_quantity = current_quantity + quantity

            unit_price = validate_variant(
                variant,
                supply_type,
                new_quantity,
            )

            if item:
                item.quantity = new_quantity
                item.unit_price = unit_price
                item.save(update_fields=[
                    'quantity',
                    'unit_price',
                    'updated_at',
                ])
            else:
                CartItem.objects.create(
                    cart=cart,
                    variant=variant,
                    supply_type=supply_type,
                    quantity=new_quantity,
                    unit_price=unit_price,
                )

        except (
            ValidationError,
            ValueError,
            KeyError,
            TypeError,
            ProductVariant.DoesNotExist,
        ):
            invalid_items.append(key)

    request.session.pop(SESSION_CART_KEY, None)
    request.session.modified = True

    return len(invalid_items)
