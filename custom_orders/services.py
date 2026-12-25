"""
سفارش اختصاصی: ثبت درخواست، پاسخ فروشنده، تبدیل به سفارش، لغو و انقضا.

ترتیب قفل‌ها مثل بقیه پروژه است: اول سفارش، بعد درخواست، بعد ظرفیت.
هر جا سفارش درگیر است (پرداخت، انقضا، لغو سفارش)، سفارش اول قفل می‌شود.
"""

import datetime
import logging
from dataclasses import dataclass, field
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core.jalali import format_date
from core.models import PlatformSetting
from core.notifications import BUYER, SELLER, notify
from custom_orders.models import (
    CustomOrderImage,
    CustomOrderRequest,
    CustomOrderStatusHistory,
)
from orders.models import (
    Order,
    OrderItem,
    ProductionReservation,
    SellerOrder,
)
from products.models import Product, ProductionCapacity, ProductVariant
from sellers.models import SellerProfile, ShippingMethod
from users.models import CustomerAddress

logger = logging.getLogger(__name__)

S = CustomOrderRequest.Status

MIN_DESCRIPTION = 20
MAX_DESCRIPTION = 1000
MAX_IMAGES = 3
MAX_IMAGE_BYTES = 5 * 1024 * 1024

# دلایل آماده برای رد درخواست (طبق داکیومنت)
REJECTION_REASONS = (
    'ظرفیت تولید در تاریخ درخواستی تکمیل است.',
    'طرح یا درخواست قابل اجرا نیست.',
    'امکان تحویل در زمان درخواستی وجود ندارد.',
    'مواد اولیه لازم در دسترس نیست.',
)


def _setting(name, default):
    return getattr(settings, name, default)


# --------------------------------------------------
# امکان سفارش اختصاصی برای یک محصول
# --------------------------------------------------

@dataclass
class CustomOrderOptions:
    variant: ProductVariant
    pricing_type: str
    unit_price: int | None
    min_quantity: int
    max_quantity: int | None
    min_date: datetime.date
    max_date: datetime.date
    available: bool = True
    reason: str = ''
    capacity: dict = field(default_factory=dict)

    def date_choices(self, quantity=None):
        """روزهای قابل انتخاب؛ روزهای پرشده غیرفعال‌اند (مثل تقویم داکیومنت)."""

        need = quantity or self.min_quantity
        choices = []
        day = self.min_date

        while day <= self.max_date:
            free = self.capacity.get(day, self.variant.daily_preorder_capacity)
            choices.append({
                'value': day.isoformat(),
                'label': format_date(day, weekday=True),
                'free': free,
                'disabled': free < need,
            })
            day += timedelta(days=1)

        return choices


def default_variant(product):
    return (
        ProductVariant.objects
        .filter(product=product, is_default=True, is_active=True, is_deleted=False)
        .first()
    )


def free_capacity(variant, start, end):
    """ظرفیت آزاد هر روز بین دو تاریخ (فقط روزهایی که رزرو دارند در خروجی هستند)."""

    daily = variant.daily_preorder_capacity or 0

    return {
        row.date: max(0, daily - row.reserved_quantity)
        for row in ProductionCapacity.objects.filter(
            variant=variant,
            date__gte=start,
            date__lte=end,
        )
    }


def free_capacity_on(variant, day):
    """ظرفیت آزاد یک روز مشخص (برای پیش‌سفارش امروز یا روز تحویل درخواستی)."""

    return free_capacity(variant, day, day).get(day, variant.daily_preorder_capacity or 0)


def request_allowance(buyer, seller):
    """
    هر خریدار از هر فروشگاه حداکثر چند درخواست باز می‌تواند داشته باشد و
    چند تای دیگر می‌تواند ثبت کند.
    """

    limit = _setting('CUSTOM_ORDER_MAX_OPEN_PER_SELLER', 3)
    used = 0

    if buyer is not None and getattr(buyer, 'is_authenticated', False):
        used = CustomOrderRequest.objects.filter(
            buyer=buyer,
            seller=seller,
            status__in=CustomOrderRequest.OPEN_STATUSES,
        ).count()

    return {'limit': limit, 'used': used, 'remaining': max(0, limit - used)}


def custom_order_options(product, today=None):
    """
    آیا برای این محصول می‌شود درخواست اختصاصی داد؟
    محصول باید «سفارشی» (پیش‌سفارش) باشد. قیمت توافقی همیشه از این مسیر سفارش داده
    می‌شود؛ قیمت ثابت فقط وقتی فروشنده «پذیرش سفارش اختصاصی» را فعال کرده باشد.
    خروجی None یعنی این محصول اصلاً سفارش اختصاصی ندارد.
    """

    variant = default_variant(product)

    if variant is None or not variant.accepts_preorders:
        return None

    seller = product.seller
    pricing = variant.preorder_pricing_type

    if pricing == ProductVariant.PricingType.FIXED and not seller.accepts_custom_orders:
        return None

    today = today or timezone.localdate()
    lead = max(variant.preparation_days or 1, 1)
    min_date = today + timedelta(days=lead)
    max_date = today + timedelta(days=max(_setting('CUSTOM_ORDER_MAX_LEAD_DAYS', 60), lead))

    options = CustomOrderOptions(
        variant=variant,
        pricing_type=pricing,
        unit_price=variant.preorder_price if pricing == ProductVariant.PricingType.FIXED else None,
        min_quantity=variant.preorder_min_qty or 1,
        max_quantity=variant.preorder_max_qty,
        min_date=min_date,
        max_date=max_date,
        capacity=free_capacity(variant, min_date, max_date),
    )

    if (
        product.status != Product.Status.APPROVED
        or product.is_deleted
        or seller.status != SellerProfile.Status.APPROVED
        or seller.is_deleted
    ):
        options.available = False
        options.reason = 'این محصول در حال حاضر قابل سفارش نیست.'
    elif not seller.is_accepting_orders:
        options.available = False
        options.reason = 'فروشنده در حال حاضر سفارش نمی‌پذیرد.'
    elif not seller.shipping_methods.filter(is_active=True).exists():
        options.available = False
        options.reason = 'فروشنده هنوز روش ارسالی تعریف نکرده است.'

    return options


def guide_rules():
    """
    عددهای «راهنمای سفارش اختصاصی»؛ از همان تنظیم‌ها و ثابت‌هایی خوانده می‌شوند که
    قانون‌ها را اجرا می‌کنند تا راهنما با رفتار واقعی سایت یکی بماند.
    """

    from disputes.services import dispute_window_days
    from finance.services import holding_days

    return {
        'response_hours': _setting('CUSTOM_ORDER_SELLER_RESPONSE_HOURS', 24),
        'payment_hours': _setting('CUSTOM_ORDER_PAYMENT_HOURS', 24),
        'max_lead_days': _setting('CUSTOM_ORDER_MAX_LEAD_DAYS', 60),
        'max_open_per_seller': _setting('CUSTOM_ORDER_MAX_OPEN_PER_SELLER', 3),
        'min_description': MIN_DESCRIPTION,
        'max_description': MAX_DESCRIPTION,
        'max_images': MAX_IMAGES,
        'max_image_mb': MAX_IMAGE_BYTES // (1024 * 1024),
        'support_days': dispute_window_days(),
        'holding_days': holding_days(),
        'rejection_reasons': REJECTION_REASONS,
    }


# --------------------------------------------------
# تاریخچه و اعلان‌ها
# --------------------------------------------------

def _set_status(request_obj, to_status, actor=None, note=''):
    from_status = request_obj.status
    request_obj.status = to_status
    request_obj.save()

    CustomOrderStatusHistory.objects.create(
        request=request_obj,
        from_status=from_status,
        to_status=to_status,
        changed_by=actor,
        note=note,
    )


def _notify_buyer(request_obj, title, message=''):
    notify(
        request_obj.buyer,
        title,
        message,
        request_obj.get_absolute_url(),
        audience=BUYER,
    )


def _notify_seller(request_obj, title, message=''):
    notify(
        request_obj.seller.user,
        title,
        message,
        request_obj.get_seller_url(),
        audience=SELLER,
    )


# --------------------------------------------------
# ثبت درخواست توسط خریدار
# --------------------------------------------------

def _validate_images(images):
    if len(images) > MAX_IMAGES:
        raise ValidationError({'images': f'حداکثر {MAX_IMAGES} تصویر می‌توانید بفرستید.'})

    for image in images:
        if image.size > MAX_IMAGE_BYTES:
            raise ValidationError({'images': 'حجم هر تصویر باید کمتر از ۵ مگابایت باشد.'})


@transaction.atomic
def submit_request(
    *,
    buyer,
    product_id,
    quantity,
    requested_delivery_date,
    description,
    address_id,
    shipping_method_id,
    images=(),
):
    try:
        product = (
            Product.objects
            .select_related('seller', 'seller__user')
            .get(pk=product_id, is_deleted=False)
        )
    except Product.DoesNotExist:
        raise ValidationError('محصول پیدا نشد.')

    options = custom_order_options(product)

    if options is None:
        raise ValidationError('این محصول سفارش اختصاصی نمی‌پذیرد.')

    if not options.available:
        raise ValidationError(options.reason)

    seller = product.seller

    if seller.user_id == buyer.pk:
        raise ValidationError('نمی‌توانید از فروشگاه خودتان سفارش اختصاصی ثبت کنید.')

    if quantity < options.min_quantity:
        raise ValidationError({'quantity': f'حداقل تعداد سفارش {options.min_quantity} است.'})

    if options.max_quantity and quantity > options.max_quantity:
        raise ValidationError({'quantity': f'حداکثر تعداد سفارش {options.max_quantity} است.'})

    if not (options.min_date <= requested_delivery_date <= options.max_date):
        raise ValidationError({'requested_delivery_date': 'تاریخ تحویل در بازه مجاز نیست.'})

    # بررسی اول ظرفیت (بدون رزرو)؛ بررسی دوم با قفل هنگام پذیرش فروشنده انجام می‌شود.
    free = options.capacity.get(
        requested_delivery_date,
        options.variant.daily_preorder_capacity,
    )

    if free < quantity:
        raise ValidationError({
            'requested_delivery_date':
                'ظرفیت فروشنده برای این روز تکمیل است؛ روز دیگری انتخاب کنید.'
        })

    description = (description or '').strip()

    if not (MIN_DESCRIPTION <= len(description) <= MAX_DESCRIPTION):
        raise ValidationError({
            'description': f'توضیحات باید بین {MIN_DESCRIPTION} تا {MAX_DESCRIPTION} حرف باشد.'
        })

    images = list(images or [])
    _validate_images(images)

    allowance = request_allowance(buyer, seller)

    if not allowance['remaining']:
        raise ValidationError(
            f'از هر فروشگاه حداکثر {allowance["limit"]} درخواست باز می‌توانید داشته باشید و '
            f'الان {allowance["used"]} درخواست باز از این فروشگاه دارید. '
            'تا پاسخ فروشنده یا پایان یکی از آن‌ها، درخواست تازه ثبت نمی‌شود.'
        )

    try:
        address = (
            CustomerAddress.objects
            .select_related('city__province')
            .get(pk=address_id, profile__user=buyer, is_active=True)
        )
    except CustomerAddress.DoesNotExist:
        raise ValidationError({'address': 'آدرس انتخاب‌شده معتبر نیست.'})

    if not (address.postal_code or '').strip():
        raise ValidationError({
            'address': 'کد پستی این آدرس ثبت نشده است؛ اول آدرس را ویرایش کنید و کد پستی را بنویسید.'
        })

    try:
        shipping = ShippingMethod.objects.get(
            pk=shipping_method_id,
            seller=seller,
            is_active=True,
        )
    except ShippingMethod.DoesNotExist:
        raise ValidationError({'shipping_method': 'روش ارسال انتخاب‌شده معتبر نیست.'})

    request_obj = CustomOrderRequest.objects.create(
        buyer=buyer,
        seller=seller,
        product=product,
        variant=options.variant,
        product_title=product.title,
        quantity=quantity,
        requested_delivery_date=requested_delivery_date,
        description=description,
        pricing_type=options.pricing_type,
        unit_price=options.unit_price,
        address_title=address.title,
        province_name=address.city.province.name,
        city_name=address.city.name,
        address_text=address.address,
        postal_code=address.postal_code,
        plaque=address.plaque,
        unit=address.unit,
        shipping_method=shipping,
        shipping_method_name=shipping.name,
        shipping_cost=shipping.cost,
        seller_deadline=timezone.now() + timedelta(
            hours=_setting('CUSTOM_ORDER_SELLER_RESPONSE_HOURS', 24)
        ),
    )

    for image in images:
        CustomOrderImage.objects.create(request=request_obj, image=image)

    CustomOrderStatusHistory.objects.create(
        request=request_obj,
        from_status='',
        to_status=S.PENDING,
        changed_by=buyer,
    )

    _notify_seller(
        request_obj,
        f'درخواست سفارش اختصاصی جدید: «{product.title}»',
        f'{quantity} عدد برای {format_date(requested_delivery_date)}. '
        f'تا {format_date(request_obj.seller_deadline, with_time=True)} فرصت پاسخ دارید.',
    )

    return request_obj


# --------------------------------------------------
# پاسخ فروشنده
# --------------------------------------------------

def _lock_pending_request(request_id, seller):
    try:
        request_obj = (
            CustomOrderRequest.objects
            .select_for_update()
            .select_related('buyer', 'seller__user')
            .get(pk=request_id, seller=seller)
        )
    except CustomOrderRequest.DoesNotExist:
        raise ValidationError('درخواست پیدا نشد.')

    if request_obj.status != S.PENDING:
        raise ValidationError('این درخواست دیگر در انتظار پاسخ شما نیست.')

    if request_obj.seller_deadline <= timezone.now():
        raise ValidationError('مهلت پاسخ به این درخواست تمام شده است.')

    return request_obj


@transaction.atomic
def accept_request(
    *,
    request_id,
    seller,
    actor,
    confirmed_delivery_date,
    unit_price=None,
    seller_note='',
):
    """
    پذیرش فروشنده: ظرفیت روز تحویل با قفل دوباره بررسی و رزرو می‌شود و سفارش واقعی
    (در انتظار پرداخت، با مهلت ۲۴ ساعت) ساخته می‌شود.
    """

    request_obj = _lock_pending_request(request_id, seller)
    now = timezone.now()
    today = timezone.localdate()

    # ترتیب قفل مثل ثبت سفارش عادی: تنظیمات کمیسیون، بعد تنوع، بعد ظرفیت.
    try:
        setting = PlatformSetting.objects.select_for_update().get(singleton_key=1)
    except PlatformSetting.DoesNotExist:
        raise ValidationError('تنظیمات کمیسیون چارسو ثبت نشده است.')

    variant = (
        ProductVariant.objects
        .select_for_update()
        .select_related('product')
        .get(pk=request_obj.variant_id)
    )

    if (
        not variant.is_active
        or variant.is_deleted
        or not variant.accepts_preorders
        or variant.product.is_deleted
    ):
        raise ValidationError('این محصول دیگر برای سفارش اختصاصی فعال نیست.')

    if request_obj.pricing_type == CustomOrderRequest.PricingType.FIXED:
        price = request_obj.unit_price
    else:
        price = unit_price

        if not price or price <= 0:
            raise ValidationError({'unit_price': 'قیمت هر عدد را وارد کنید.'})

    if confirmed_delivery_date < today:
        raise ValidationError({'confirmed_delivery_date': 'تاریخ تحویل نمی‌تواند گذشته باشد.'})

    capacity, _ = ProductionCapacity.objects.get_or_create(
        variant=variant,
        date=confirmed_delivery_date,
    )
    capacity = (
        ProductionCapacity.objects
        .select_for_update()
        .select_related('variant')
        .get(pk=capacity.pk)
    )

    if (capacity.available_quantity or 0) < request_obj.quantity:
        raise ValidationError({
            'confirmed_delivery_date':
                'ظرفیت روزانه شما برای این تاریخ تکمیل است؛ تاریخ دیگری انتخاب کنید.'
        })

    from orders.services import calculate_commission

    subtotal = price * request_obj.quantity
    commission = calculate_commission(subtotal, setting.commission_rate)
    seller_total = subtotal + request_obj.shipping_cost
    expires_at = now + timedelta(hours=_setting('CUSTOM_ORDER_PAYMENT_HOURS', 24))

    order = Order.objects.create(
        user=request_obj.buyer,
        status=Order.Status.PENDING_PAYMENT,
        payment_status=Order.PaymentStatus.UNPAID,
        payment_expires_at=expires_at,
        address_title=request_obj.address_title,
        province_name=request_obj.province_name,
        city_name=request_obj.city_name,
        address_text=request_obj.address_text,
        postal_code=request_obj.postal_code,
        plaque=request_obj.plaque,
        unit=request_obj.unit,
        total_price=seller_total,
    )

    shipping = request_obj.shipping_method

    seller_order = SellerOrder.objects.create(
        order=order,
        seller=request_obj.seller,
        shipping_method=shipping,
        shipping_method_name=request_obj.shipping_method_name,
        shipping_cost=request_obj.shipping_cost,
        commission_rate=setting.commission_rate,
        commission_amount=commission,
        shop_name=request_obj.seller.shop_name,
        contact_phone=request_obj.seller.contact_phone,
        status=SellerOrder.Status.PENDING_PAYMENT,
        total_price=seller_total,
    )

    order_item = OrderItem.objects.create(
        seller_order=seller_order,
        variant=variant,
        product_title=request_obj.product_title,
        variant_title=variant.title,
        unit=variant.unit,
        supply_type=OrderItem.SupplyType.CUSTOM,
        quantity=request_obj.quantity,
        unit_price=price,
        total_price=subtotal,
    )

    capacity.reserved_quantity += request_obj.quantity
    capacity.save(update_fields=['reserved_quantity', 'updated_at'])

    ProductionReservation.objects.create(
        order_item=order_item,
        production_capacity=capacity,
        quantity=request_obj.quantity,
        expires_at=expires_at,
    )

    request_obj.unit_price = price
    request_obj.confirmed_delivery_date = confirmed_delivery_date
    request_obj.seller_note = (seller_note or '').strip()
    request_obj.buyer_deadline = expires_at
    request_obj.order = order
    request_obj.responded_at = now
    _set_status(request_obj, S.ACCEPTED, actor, 'پذیرش فروشنده و ساخت سفارش')

    _notify_buyer(
        request_obj,
        f'درخواست اختصاصی «{request_obj.product_title}» پذیرفته شد',
        f'مبلغ کل {request_obj.total_price + request_obj.shipping_cost:,} تومان، '
        f'تحویل {format_date(confirmed_delivery_date)}. '
        f'برای قطعی شدن سفارش تا {format_date(expires_at, with_time=True)} پرداخت کنید.',
    )

    return request_obj


@transaction.atomic
def reject_request(*, request_id, seller, actor, reason):
    reason = (reason or '').strip()

    if not reason:
        raise ValidationError({'reason': 'دلیل رد درخواست را بنویسید.'})

    request_obj = _lock_pending_request(request_id, seller)
    request_obj.rejection_reason = reason
    request_obj.responded_at = timezone.now()
    _set_status(request_obj, S.REJECTED, actor, reason)

    _notify_buyer(
        request_obj,
        f'درخواست اختصاصی «{request_obj.product_title}» رد شد',
        f'دلیل: {reason}',
    )

    return request_obj


# --------------------------------------------------
# لغو توسط خریدار
# --------------------------------------------------

def cancel_request(*, request_id, buyer):
    """
    خریدار پیش از پاسخ فروشنده یا پیش از پرداخت (نپذیرفتن قیمت) می‌تواند لغو کند.
    بعد از پرداخت، لغو ممکن نیست (طبق داکیومنت).
    """

    try:
        request_obj = CustomOrderRequest.objects.get(pk=request_id, buyer=buyer)
    except CustomOrderRequest.DoesNotExist:
        raise ValidationError('درخواست پیدا نشد.')

    if request_obj.status == S.ACCEPTED:
        from orders.services import cancel_unpaid_order

        # قفل سفارش اول گرفته می‌شود؛ درخواست در همان تراکنش لغو می‌شود.
        cancel_unpaid_order(
            order_id=request_obj.order_id,
            user=buyer,
            note='خریدار سفارش اختصاصی را پیش از پرداخت لغو کرد',
        )
        request_obj.refresh_from_db()
        return request_obj

    with transaction.atomic():
        request_obj = (
            CustomOrderRequest.objects
            .select_for_update()
            .select_related('seller__user')
            .get(pk=request_id, buyer=buyer)
        )

        if request_obj.status != S.PENDING:
            raise ValidationError('این درخواست دیگر قابل لغو نیست.')

        _set_status(request_obj, S.CANCELLED, buyer, 'لغو توسط خریدار')

        _notify_seller(
            request_obj,
            f'خریدار درخواست اختصاصی «{request_obj.product_title}» را لغو کرد',
        )

    return request_obj


# --------------------------------------------------
# پیوند با سفارش (از سرویس‌های سفارش صدا زده می‌شوند)
# --------------------------------------------------

def custom_request_for_order(order):
    """درخواست اختصاصیِ منتظر پرداختِ این سفارش (قفل‌شده)، یا None."""

    return (
        CustomOrderRequest.objects
        .select_for_update()
        .select_related('seller__user', 'buyer')
        .filter(order=order, status=S.ACCEPTED)
        .first()
    )


def mark_converted(request_obj, actor=None):
    _set_status(request_obj, S.CONVERTED, actor, 'پرداخت موفق')


def handle_order_closed(order, final_status, actor=None):
    """
    سفارش ساخته‌شده از درخواست، منقضی یا لغو شد (سفارش از قبل قفل است).
    خروجی True یعنی اعلان‌ها همین‌جا فرستاده شد.
    """

    request_obj = custom_request_for_order(order)

    if request_obj is None:
        return False

    if final_status == Order.Status.EXPIRED:
        from orders.services import late_deposit_hint

        _set_status(request_obj, S.EXPIRED, actor, 'مهلت پرداخت خریدار تمام شد.')
        _notify_buyer(
            request_obj,
            f'مهلت پرداخت درخواست اختصاصی «{request_obj.product_title}» تمام شد',
            'سفارش لغو شد. در صورت تمایل می‌توانید درخواست تازه‌ای ثبت کنید.' + late_deposit_hint(order),
        )
        _notify_seller(
            request_obj,
            f'درخواست اختصاصی «{request_obj.product_title}» پرداخت نشد',
            'مهلت پرداخت خریدار تمام شد و ظرفیت رزروشده آزاد شد.',
        )
    else:
        _set_status(request_obj, S.CANCELLED, actor, 'خریدار پیش از پرداخت لغو کرد.')
        _notify_seller(
            request_obj,
            f'خریدار سفارش اختصاصی «{request_obj.product_title}» را لغو کرد',
            'سفارش پیش از پرداخت لغو شد و ظرفیت رزروشده آزاد شد.',
        )

    return True


# --------------------------------------------------
# انقضای درخواست‌های بی‌پاسخ
# --------------------------------------------------

def expire_pending_requests(now=None):
    """درخواست‌هایی که فروشنده در مهلت به آن‌ها پاسخ نداده، منقضی می‌شوند."""

    now = now or timezone.now()
    ids = list(
        CustomOrderRequest.objects
        .filter(status=S.PENDING, seller_deadline__lte=now)
        .order_by('id')
        .values_list('id', flat=True)
    )

    expired = 0

    for request_id in ids:
        try:
            with transaction.atomic():
                request_obj = (
                    CustomOrderRequest.objects
                    .select_for_update()
                    .select_related('buyer', 'seller__user')
                    .filter(pk=request_id, status=S.PENDING, seller_deadline__lte=now)
                    .first()
                )

                if request_obj is None:
                    continue

                _set_status(request_obj, S.EXPIRED, None, 'فروشنده در مهلت پاسخ نداد.')
                _notify_buyer(
                    request_obj,
                    f'درخواست اختصاصی «{request_obj.product_title}» بی‌پاسخ ماند',
                    'فروشنده در مهلت تعیین‌شده پاسخ نداد و درخواست منقضی شد.',
                )
                _notify_seller(
                    request_obj,
                    f'مهلت پاسخ به درخواست «{request_obj.product_title}» تمام شد',
                    'درخواست بدون پاسخ منقضی شد.',
                )
        except Exception:  # یک درخواست خراب نباید بقیه را متوقف کند
            logger.exception('Expiring custom request #%s failed', request_id)
            continue

        expired += 1

    return expired
