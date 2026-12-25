
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from django.urls import reverse

from cart.models import Cart, CartItem
from core.models import PlatformSetting
from core.notifications import BUYER, notify
from orders.models import (
    Order,
    Payment,
    SellerOrder,
    SellerOrderStatusHistory,
    OrderItem,
    InventoryReservation,
    ProductionReservation,
)
from orders.payment_services import pays_by_card
from products.models import (
    Product,
    ProductVariant,
    Inventory,
    InventoryMovement,
    ProductionCapacity,
)
from sellers.models import SellerProfile, ShippingMethod
from users.models import CustomerAddress


logger = logging.getLogger(__name__)

PAYMENT_TIMEOUT_MINUTES = 15

# سفارشی که کاربرش همین حالا در درگاه است، تا این مدت از شروع پرداخت منقضی نمی‌شود
# تا پرداخت در حال انجام بی‌دلیل به «پرداخت دیرهنگام» تبدیل نشود.
PAYMENT_GATEWAY_GRACE_MINUTES = 15


def calculate_commission(subtotal, rate):
    """محاسبه کمیسیون با گرد کردن نیم به بالا."""
    amount = (
        Decimal(subtotal) * rate / Decimal('100')
    )
    return int(
        amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    )


@transaction.atomic
def create_order(user, address_id, shipping_methods, customer_note=''):
    """
    ثبت سفارش عادی و رزرو موجودی یا ظرفیت پیش‌سفارش.

    shipping_methods:
        {
            seller_id: shipping_method_id,
            ...
        }
    """

    if not user.is_authenticated:
        raise ValidationError('برای ثبت سفارش ابتدا وارد حساب کاربری شوید.')

    cart = (
        Cart.objects
        .select_for_update()
        .filter(user=user)
        .first()
    )

    if not cart:
        raise ValidationError('سبد خرید شما خالی است.')

    cart_items = list(
        CartItem.objects
        .select_for_update()
        .filter(cart=cart)
        .order_by('id')
    )

    if not cart_items:
        raise ValidationError('سبد خرید شما خالی است.')

    try:
        address = (
            CustomerAddress.objects
            .select_for_update()
            .select_related('city__province')
            .get(
                pk=address_id,
                profile__user=user,
                is_active=True,
            )
        )
    except CustomerAddress.DoesNotExist:
        raise ValidationError('آدرس انتخاب‌شده معتبر نیست.')

    lines = [
        OrderLine(
            variant_id=item.variant_id,
            supply_type=item.supply_type,
            quantity=item.quantity,
            gift_packaging=item.gift_packaging,
        )
        for item in cart_items
    ]

    order = build_order(user, address, lines, shipping_methods, customer_note)

    # پاک‌کردن سبد فقط پس از ایجاد کامل سفارش
    cart.items.all().delete()

    return order


@dataclass
class OrderLine:
    """یک قلم سفارش: از سبد خرید یا از فرم ثبت سفارش در پنل مدیریت."""

    variant_id: int
    supply_type: str
    quantity: int
    gift_packaging: bool = False


def build_order(
    user,
    address,
    lines,
    shipping_methods,
    customer_note='',
    *,
    created_by=None,
    payment_minutes=None,
):
    """
    ساخت سفارش «در انتظار پرداخت» و رزرو موجودی یا ظرفیت پیش‌سفارش.
    باید داخل تراکنش صدا زده شود؛ address باید قفل‌شده و متعلق به user باشد.

    payment_minutes اگر داده نشود از روش پرداخت سایت می‌آید: رفتن به بانک و فرستادن
    رسید بیشتر از پرداخت در درگاه وقت می‌برد.
    """

    if not lines:
        raise ValidationError('سفارش هیچ قلمی ندارد.')

    if not (address.postal_code or '').strip():
        raise ValidationError(
            'کد پستی آدرس انتخاب‌شده ثبت نشده است؛ اول آدرس را ویرایش کنید و کد پستی را بنویسید.'
        )

    try:
        setting = PlatformSetting.objects.select_for_update().get(
            singleton_key=1
        )
    except PlatformSetting.DoesNotExist:
        raise ValidationError(
            'تنظیمات کمیسیون چارسو ثبت نشده است.'
        )

    commission_rate = setting.commission_rate

    if payment_minutes is None:
        payment_minutes = (
            settings.CARD_PAYMENT_MINUTES
            if setting.payment_method == PlatformSetting.PaymentMethod.CARD
            else PAYMENT_TIMEOUT_MINUTES
        )

    variant_ids = {line.variant_id for line in lines}

    variants = list(
        ProductVariant.objects
        .select_for_update()
        .select_related('product', 'product__category')
        .filter(pk__in=variant_ids)
        .order_by('pk')
    )

    variant_map = {variant.pk: variant for variant in variants}

    if len(variant_map) != len(variant_ids):
        raise ValidationError('یکی از تنوع‌های سفارش پیدا نشد.')

    seller_ids = {
        variant.product.seller_id
        for variant in variants
    }

    sellers = list(
        SellerProfile.objects
        .select_for_update()
        .filter(pk__in=seller_ids)
        .order_by('pk')
    )

    seller_map = {seller.pk: seller for seller in sellers}

    if len(seller_map) != len(seller_ids):
        raise ValidationError('اطلاعات یکی از فروشندگان پیدا نشد.')

    grouped_items = defaultdict(list)
    capacity_map = {}
    inventory_map = {}

    today = timezone.localdate()
    now = timezone.now()
    expires_at = now + timedelta(minutes=payment_minutes)

    # اعتبارسنجی محصولات و قفل موجودی یا ظرفیت
    for key, line in enumerate(lines):
        variant = variant_map[line.variant_id]
        product = variant.product
        category = product.category
        seller = seller_map[product.seller_id]

        if not variant.is_active or variant.is_deleted:
            raise ValidationError(
                f'تنوع «{product.title}» دیگر در دسترس نیست.'
            )

        if product.status != Product.Status.APPROVED or product.is_deleted:
            raise ValidationError(
                f'محصول «{product.title}» دیگر قابل خرید نیست.'
            )

        if not category.is_active or category.is_deleted:
            raise ValidationError(
                f'دسته‌بندی محصول «{product.title}» غیرفعال است.'
            )

        if (
            seller.status != SellerProfile.Status.APPROVED
            or seller.is_deleted
            or not seller.is_accepting_orders
        ):
            raise ValidationError(
                f'فروشگاه «{seller.shop_name}» در حال حاضر سفارش نمی‌پذیرد.'
            )

        quantity = line.quantity

        if quantity < 1:
            raise ValidationError('تعداد یکی از اقلام سفارش نامعتبر است.')

        if line.supply_type == CartItem.SupplyType.STOCK:
            if not variant.has_stock:
                raise ValidationError(
                    f'محصول «{product.title}» موجودی آماده ندارد.'
                )

            try:
                inventory = (
                    Inventory.objects
                    .select_for_update()
                    .get(variant=variant)
                )
            except Inventory.DoesNotExist:
                raise ValidationError(
                    f'موجودی محصول «{product.title}» ثبت نشده است.'
                )

            if inventory.available_quantity < quantity:
                raise ValidationError(
                    f'موجودی محصول «{product.title}» کافی نیست.'
                )

            unit_price = variant.stock_price
            inventory_map[key] = inventory

        elif line.supply_type == CartItem.SupplyType.PREORDER:
            if not variant.accepts_preorders:
                raise ValidationError(
                    f'محصول «{product.title}» پیش‌سفارش نمی‌پذیرد.'
                )

            if (
                variant.preorder_pricing_type
                != ProductVariant.PricingType.FIXED
                or not variant.preorder_price
            ):
                raise ValidationError(
                    f'قیمت پیش‌سفارش محصول «{product.title}» معتبر نیست.'
                )

            if (
                variant.preorder_min_qty
                and quantity < variant.preorder_min_qty
            ):
                raise ValidationError(
                    f'تعداد پیش‌سفارش «{product.title}» کمتر از حداقل مجاز است.'
                )

            if (
                variant.preorder_max_qty
                and quantity > variant.preorder_max_qty
            ):
                raise ValidationError(
                    f'تعداد پیش‌سفارش «{product.title}» بیشتر از حداکثر مجاز است.'
                )

            capacity, _ = ProductionCapacity.objects.get_or_create(
                variant=variant,
                date=today,
            )

            capacity = (
                ProductionCapacity.objects
                .select_for_update()
                .select_related('variant')
                .get(pk=capacity.pk)
            )

            if capacity.available_quantity < quantity:
                raise ValidationError(
                    f'ظرفیت پیش‌سفارش امروز برای «{product.title}» کافی نیست.'
                )

            unit_price = variant.preorder_price
            capacity_map[key] = capacity

        else:
            raise ValidationError('نوع عرضه یکی از اقلام نامعتبر است.')

        if not unit_price or unit_price <= 0:
            raise ValidationError(
                f'قیمت محصول «{product.title}» معتبر نیست.'
            )

        # بسته‌بندی هدیه فقط وقتی حساب می‌شود که محصول هنوز آن را ارائه کند؛
        # همان قاعده‌ای که سبد خرید برای نمایش مبلغ استفاده می‌کند.
        gift_packaging = bool(
            line.gift_packaging and product.supports_gift_packaging
        )
        gift_fee = product.gift_packaging_fee if gift_packaging else 0

        grouped_items[seller.pk].append({
            'key': key,
            'variant': variant,
            'seller': seller,
            'supply_type': line.supply_type,
            'quantity': quantity,
            'unit_price': unit_price,
            'total_price': unit_price * quantity,
            'gift_packaging': gift_packaging,
            'gift_packaging_fee': gift_fee,
            'gift_packaging_total': gift_fee * quantity,
        })

    # بررسی روش ارسال هر فروشنده و محاسبه مبالغ
    seller_data = []
    order_total = 0

    for seller_id, items in grouped_items.items():
        seller = seller_map[seller_id]

        method_id = (
            shipping_methods.get(seller_id)
            or shipping_methods.get(str(seller_id))
        )

        if not method_id:
            raise ValidationError(
                f'روش ارسال فروشگاه «{seller.shop_name}» انتخاب نشده است.'
            )

        try:
            shipping_method = (
                ShippingMethod.objects
                .select_for_update()
                .get(
                    pk=method_id,
                    seller=seller,
                    is_active=True,
                )
            )
        except ShippingMethod.DoesNotExist:
            raise ValidationError(
                f'روش ارسال انتخاب‌شده برای فروشگاه «{seller.shop_name}» معتبر نیست.'
            )

        # کمیسیون فقط از مبلغ کالاها گرفته می‌شود؛ هزینه ارسال و بسته‌بندی هدیه
        # کامل به فروشنده می‌رسد.
        subtotal = sum(item['total_price'] for item in items)
        gift_total = sum(item['gift_packaging_total'] for item in items)
        shipping_cost = shipping_method.cost
        commission_amount = calculate_commission(
            subtotal,
            commission_rate,
        )

        seller_total = subtotal + gift_total + shipping_cost
        order_total += seller_total

        seller_data.append({
            'seller': seller,
            'items': items,
            'shipping_method': shipping_method,
            'subtotal': subtotal,
            'shipping_cost': shipping_cost,
            'commission_amount': commission_amount,
            'seller_total': seller_total,
        })

    # ایجاد سفارش اصلی
    order = Order.objects.create(
        user=user,
        status=Order.Status.PENDING_PAYMENT,
        payment_status=Order.PaymentStatus.UNPAID,
        payment_expires_at=expires_at,
        address_title=address.title,
        province_name=address.city.province.name,
        city_name=address.city.name,
        address_text=address.address,
        postal_code=address.postal_code,
        plaque=address.plaque,
        unit=address.unit,
        total_price=order_total,
        customer_note=customer_note,
    )

    # ایجاد سفارش فروشندگان، اقلام و رزروها
    for data in seller_data:
        seller = data['seller']
        shipping_method = data['shipping_method']

        seller_order = SellerOrder.objects.create(
            order=order,
            seller=seller,
            shipping_method=shipping_method,
            shipping_method_name=shipping_method.name,
            shipping_cost=data['shipping_cost'],
            commission_rate=commission_rate,
            commission_amount=data['commission_amount'],
            shop_name=seller.shop_name,
            contact_phone=seller.contact_phone,
            status=SellerOrder.Status.PENDING_PAYMENT,
            total_price=data['seller_total'],
        )

        for item_data in data['items']:
            key = item_data['key']
            variant = item_data['variant']
            quantity = item_data['quantity']

            order_item = OrderItem.objects.create(
                seller_order=seller_order,
                variant=variant,
                product_title=variant.product.title,
                variant_title=variant.title,
                unit=variant.unit,
                supply_type=item_data['supply_type'],
                quantity=quantity,
                unit_price=item_data['unit_price'],
                total_price=item_data['total_price'],
                gift_packaging=item_data['gift_packaging'],
                gift_packaging_fee=item_data['gift_packaging_fee'],
                gift_packaging_total=item_data['gift_packaging_total'],
                preparation_days=(
                    variant.preparation_days
                    if item_data['supply_type'] == CartItem.SupplyType.PREORDER
                    else None
                ),
            )

            if item_data['supply_type'] == CartItem.SupplyType.STOCK:
                inventory = inventory_map[key]

                stock_before = inventory.stock_quantity
                reserved_before = inventory.reserved_quantity
                reserved_after = reserved_before + quantity

                inventory.reserved_quantity = reserved_after
                inventory.save(update_fields=[
                    'reserved_quantity',
                    'updated_at',
                ])

                InventoryReservation.objects.create(
                    order_item=order_item,
                    inventory=inventory,
                    quantity=quantity,
                    expires_at=expires_at,
                )

                InventoryMovement.objects.create(
                    inventory=inventory,
                    movement_type=InventoryMovement.MovementType.RESERVE,
                    stock_delta=0,
                    reserved_delta=quantity,
                    stock_before=stock_before,
                    stock_after=stock_before,
                    reserved_before=reserved_before,
                    reserved_after=reserved_after,
                    reason=f'رزرو برای سفارش #{order.pk}',
                    created_by=created_by or user,
                )

            else:
                capacity = capacity_map[key]
                capacity.reserved_quantity += quantity
                capacity.save(update_fields=[
                    'reserved_quantity',
                    'updated_at',
                ])

                ProductionReservation.objects.create(
                    order_item=order_item,
                    production_capacity=capacity,
                    quantity=quantity,
                    expires_at=expires_at,
                )

    return order

@dataclass
class ExpiryResult:
    released: int = 0
    failed: list = field(default_factory=list)  # [(order_id, message), ...]


def _error_text(exc):
    if isinstance(exc, ValidationError):
        return ' '.join(exc.messages)
    return str(exc)


def _expirable_orders(now):
    # رسید واریزِ بررسی‌نشده زمان نمی‌شناسد: شاید پول رسیده باشد، پس تا تصمیم مدیر
    # سفارش و کالایش نگه داشته می‌شود.
    busy_payment = Payment.objects.filter(order=OuterRef('pk')).filter(
        Q(status=Payment.Status.REVIEW)
        | Q(
            status=Payment.Status.PENDING,
            created_at__gt=now - timedelta(minutes=PAYMENT_GATEWAY_GRACE_MINUTES),
        )
    )

    return Order.objects.filter(
        status=Order.Status.PENDING_PAYMENT,
        payment_status=Order.PaymentStatus.UNPAID,
        payment_expires_at__lte=now,
    ).exclude(Exists(busy_payment))


def extend_payment_deadline(order, until):
    """
    مهلت پرداخت سفارشِ پرداخت‌نشده را عقب می‌برد (هیچ‌وقت کوتاه‌تر نمی‌کند).
    سفارش باید از قبل قفل شده باشد.
    """

    from custom_orders.models import CustomOrderRequest

    if order.payment_expires_at and order.payment_expires_at >= until:
        return

    order.payment_expires_at = until
    order.save(update_fields=['payment_expires_at', 'updated_at'])

    active = {'order_item__seller_order__order': order, 'status': 'ACTIVE'}
    InventoryReservation.objects.filter(**active).update(expires_at=until)
    ProductionReservation.objects.filter(**active).update(expires_at=until)

    CustomOrderRequest.objects.filter(
        order=order,
        status=CustomOrderRequest.Status.ACCEPTED,
    ).update(buyer_deadline=until)


def _close_unpaid_order(order, now, *, final_status, note, reason, actor=None):
    """
    بستن سفارش پرداخت‌نشده (انقضا یا لغو توسط خریدار) و آزادسازی رزروهای فعال آن.
    سفارش باید از قبل قفل شده باشد. اگر سفارش از درخواست اختصاصی ساخته شده باشد،
    وضعیت درخواست هم به‌روز می‌شود. خروجی: آیا اعلان مخصوص فرستاده شد.
    """

    inventory_reservations = list(
        InventoryReservation.objects
        .select_for_update()
        .filter(
            order_item__seller_order__order=order,
            status=InventoryReservation.Status.ACTIVE,
        )
        .order_by('inventory_id', 'id')
    )

    production_reservations = list(
        ProductionReservation.objects
        .select_for_update()
        .filter(
            order_item__seller_order__order=order,
            status=ProductionReservation.Status.ACTIVE,
        )
        .order_by('production_capacity_id', 'id')
    )

    for reservation in inventory_reservations:
        inventory = (
            Inventory.objects
            .select_for_update()
            .get(pk=reservation.inventory_id)
        )

        if inventory.reserved_quantity < reservation.quantity:
            raise ValidationError(
                f'رزرو موجودی سفارش #{order.pk} با موجودی رزروشده مغایرت دارد.'
            )

        before = inventory.reserved_quantity
        after = before - reservation.quantity

        inventory.reserved_quantity = after
        inventory.save(update_fields=['reserved_quantity', 'updated_at'])

        InventoryMovement.objects.create(
            inventory=inventory,
            movement_type=InventoryMovement.MovementType.RELEASE,
            stock_delta=0,
            reserved_delta=-reservation.quantity,
            stock_before=inventory.stock_quantity,
            stock_after=inventory.stock_quantity,
            reserved_before=before,
            reserved_after=after,
            reason=f'آزادسازی رزرو سفارش #{order.pk} ({note})',
            created_by=actor,
        )

        reservation.status = InventoryReservation.Status.RELEASED
        reservation.released_at = now
        reservation.save(update_fields=['status', 'released_at'])

    for reservation in production_reservations:
        capacity = (
            ProductionCapacity.objects
            .select_for_update()
            .get(pk=reservation.production_capacity_id)
        )

        if capacity.reserved_quantity < reservation.quantity:
            raise ValidationError(
                f'رزرو ظرفیت سفارش #{order.pk} با ظرفیت رزروشده مغایرت دارد.'
            )

        capacity.reserved_quantity -= reservation.quantity
        capacity.save(update_fields=['reserved_quantity', 'updated_at'])

        reservation.status = ProductionReservation.Status.RELEASED
        reservation.released_at = now
        reservation.save(update_fields=['status', 'released_at'])

    order.status = final_status
    order.save(update_fields=['status', 'updated_at'])

    seller_orders = list(
        order.seller_orders
        .select_for_update()
        .filter(status=SellerOrder.Status.PENDING_PAYMENT)
    )

    for seller_order in seller_orders:
        seller_order.status = SellerOrder.Status.CANCELLED
        seller_order.save(update_fields=['status', 'updated_at'])

        SellerOrderStatusHistory.objects.create(
            seller_order=seller_order,
            from_status=SellerOrder.Status.PENDING_PAYMENT,
            to_status=SellerOrder.Status.CANCELLED,
            changed_by=actor,
            note=note,
        )

    order.payments.filter(
        status__in=[Payment.Status.CREATED, Payment.Status.PENDING],
    ).update(
        status=Payment.Status.FAILED,
        failure_reason=reason,
        updated_at=now,
    )

    from custom_orders.services import handle_order_closed

    return handle_order_closed(order, final_status, actor=actor)


def late_deposit_hint(order):
    """با واریز به کارت شاید پول رفته و فقط رسیدش جا مانده باشد؛ خریدار باید راهش را بداند."""

    if not pays_by_card():
        return ''

    return f' اگر پول را به کارت چارسو واریز کرده‌اید، رسیدش را از صفحه‌ی سفارش #{order.pk} بفرستید.'


def _expire_order(order_id, now):
    """
    انقضای یک سفارش و آزادسازی رزروهای فعال آن.
    باید داخل یک تراکنش صدا زده شود. اگر سفارش در این فاصله پرداخت یا
    پردازش شده باشد، کاری انجام نمی‌دهد و False برمی‌گرداند.
    """

    order = (
        _expirable_orders(now)
        .select_for_update()
        .filter(pk=order_id)
        .first()
    )

    if order is None:
        return False

    notified = _close_unpaid_order(
        order,
        now,
        final_status=Order.Status.EXPIRED,
        note='مهلت پرداخت تمام شد',
        reason='مهلت پرداخت سفارش تمام شد.',
    )

    if not notified:
        notify(
            order.user,
            f'مهلت پرداخت سفارش #{order.pk} تمام شد',
            'این سفارش لغو شد و کالاهای آن آزاد شدند. در صورت تمایل دوباره سفارش دهید.'
            + late_deposit_hint(order),
            reverse('orders:order_detail', args=[order.pk]),
            audience=BUYER,
        )

    return True


@transaction.atomic
def cancel_unpaid_order(*, order_id, user, note='لغو توسط خریدار'):
    """
    لغو سفارش پرداخت‌نشده توسط خود خریدار (مثلاً نپذیرفتن قیمت سفارش اختصاصی).
    وقتی خریدار همین حالا در درگاه است، لغو انجام نمی‌شود تا پرداخت او بی‌جواب نماند.
    """

    now = timezone.now()

    try:
        order = (
            Order.objects
            .select_for_update()
            .get(pk=order_id, user=user)
        )
    except Order.DoesNotExist:
        raise ValidationError('سفارش پیدا نشد.')

    if (
        order.status != Order.Status.PENDING_PAYMENT
        or order.payment_status != Order.PaymentStatus.UNPAID
    ):
        raise ValidationError('فقط سفارش پرداخت‌نشده قابل لغو است.')

    if order.payments.filter(status=Payment.Status.REVIEW).exists():
        raise ValidationError(
            'رسید واریز این سفارش در حال بررسی است و تا اعلام نتیجه لغو نمی‌شود.'
        )

    in_flight = order.payments.filter(
        status=Payment.Status.PENDING,
        created_at__gt=now - timedelta(minutes=PAYMENT_GATEWAY_GRACE_MINUTES),
    ).exists()

    if in_flight:
        raise ValidationError(
            'پرداخت این سفارش در حال انجام است. چند دقیقه بعد دوباره تلاش کنید.'
        )

    _close_unpaid_order(
        order,
        now,
        final_status=Order.Status.CANCELLED,
        note=note,
        reason='سفارش توسط خریدار لغو شد.',
        actor=user,
    )

    return order


def release_expired_orders(now=None):
    """
    انقضای سفارش‌های پرداخت‌نشده و آزادسازی رزروهای فعال.

    هر سفارش در تراکنش جداگانه پردازش می‌شود تا ناسازگاری یک سفارش
    جلوی انقضای بقیه را نگیرد. سفارش‌های ناموفق در نتیجه برگردانده
    و در لاگ ثبت می‌شوند.
    """

    now = now or timezone.now()

    order_ids = list(
        _expirable_orders(now)
        .order_by('id')
        .values_list('id', flat=True)
    )

    result = ExpiryResult()

    for order_id in order_ids:
        try:
            with transaction.atomic():
                expired = _expire_order(order_id, now)
        except Exception as exc:  # یک سفارش خراب نباید کل اجرا را متوقف کند
            logger.exception('Expiring order #%s failed', order_id)
            result.failed.append((order_id, _error_text(exc)))
            continue

        if expired:
            result.released += 1

    return result
