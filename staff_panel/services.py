"""
کارهای مدیر در پنل مدیریت. تاریخچه‌ی وضعیت و اعلان به فروشنده را خود مدل‌ها
هنگام ذخیره ثبت می‌کنند؛ اینجا فقط مجاز بودن تغییر و دلیل آن بررسی می‌شود.
"""

from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction

from core.banking import mask_card, normalize_card, normalize_iban, validate_card, validate_iban
from core.models import PlatformSetting
from core.notifications import notify_staff
from products.models import Product
from sellers.models import SellerProfile
from users.models import User

S = SellerProfile.Status
P = Product.Status

SELLER_ACTIONS = {
    'approve': ((S.PENDING, S.REJECTED), S.APPROVED),
    'reject': ((S.PENDING,), S.REJECTED),
    'deactivate': ((S.APPROVED,), S.DEACTIVATED),
    'reactivate': ((S.DEACTIVATED,), S.APPROVED),
}

PRODUCT_ACTIONS = {
    'approve': ((P.PENDING, P.REJECTED), P.APPROVED),
    'reject': ((P.PENDING,), P.REJECTED),
    'deactivate': ((P.APPROVED,), P.INACTIVE),
    'reactivate': ((P.INACTIVE,), P.APPROVED),
}


def _required_reason(reason, message):
    reason = (reason or '').strip()

    if not reason:
        raise ValidationError(message)

    return reason[:500]


def _check(action, actions, current, label):
    if action not in actions:
        raise ValidationError('این کار تعریف نشده است.')

    sources, target = actions[action]

    if current not in sources:
        raise ValidationError(f'این کار برای وضعیت «{label}» ممکن نیست.')

    return target


@transaction.atomic
def change_seller_status(*, seller_id, by, action, reason=''):
    seller = (
        SellerProfile.objects
        .select_for_update()
        .select_related('user')
        .get(pk=seller_id, is_deleted=False)
    )
    target = _check(action, SELLER_ACTIONS, seller.status, seller.get_status_display())

    if action == 'reject':
        seller.rejection_reason = _required_reason(reason, 'دلیل رد درخواست را بنویسید تا فروشنده بداند چه چیزی را اصلاح کند.')
    elif action == 'deactivate':
        seller._status_reason = _required_reason(reason, 'دلیل غیرفعال کردن را بنویسید؛ برای فروشنده فرستاده می‌شود.')
    else:
        seller.rejection_reason = ''

    seller.status = target
    seller._changed_by = by
    seller.save()
    return seller


@transaction.atomic
def change_product_status(*, product_id, by, action, reason=''):
    product = (
        Product.objects
        .select_for_update()
        .select_related('seller__user')
        .get(pk=product_id, is_deleted=False)
    )
    target = _check(action, PRODUCT_ACTIONS, product.status, product.get_status_display())

    if action == 'reactivate' and not product.deactivated_by_admin():
        raise ValidationError('این محصول را خود فروشنده غیرفعال کرده است؛ فعال کردنش با خود اوست.')

    if action == 'reject':
        product.rejection_reason = _required_reason(reason, 'دلیل رد محصول را بنویسید تا فروشنده بتواند اصلاحش کند.')
    elif action == 'deactivate':
        product._status_reason = _required_reason(reason, 'دلیل غیرفعال کردن را بنویسید؛ برای فروشنده فرستاده می‌شود.')
    else:
        product.rejection_reason = ''

    product.status = target
    product._changed_by = by
    product.save()
    return product


@transaction.atomic
def set_user_active(*, user_id, by, active):
    user = User.objects.select_for_update().get(pk=user_id)

    if user.pk == by.pk:
        raise ValidationError('حساب خودتان را نمی‌توانید از اینجا غیرفعال کنید.')

    if user.is_superuser and not by.is_superuser:
        raise ValidationError('فقط مدیر ارشد می‌تواند حساب مدیر ارشد را تغییر دهد.')

    user.is_active = bool(active)
    user.save(update_fields=['is_active'])
    return user


@transaction.atomic
def set_commission_rate(*, rate, by):
    text = str(rate or '').strip().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٫', '0123456789.'))

    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValidationError('درصد کمیسیون را به‌صورت عدد بنویسید؛ مثلاً 10 یا 7.5') from None

    if not Decimal('0') <= value <= Decimal('100'):
        raise ValidationError('درصد کمیسیون باید بین ۰ و ۱۰۰ باشد.')

    if value != value.quantize(Decimal('0.01')):
        raise ValidationError('درصد کمیسیون حداکثر دو رقم اعشار دارد.')

    setting, _ = PlatformSetting.objects.select_for_update().get_or_create(
        singleton_key=1, defaults={'commission_rate': value},
    )
    setting.commission_rate = value
    setting.save()
    return setting


def _clean_card(card_number, card_owner, card_bank, card_iban):
    """مشخصات کارتی که خریداران به آن واریز می‌کنند، یا ValidationError برای هر فیلد."""

    number = normalize_card(card_number)
    iban = normalize_iban(card_iban)
    owner = ' '.join((card_owner or '').split())
    errors = {}

    if number:
        try:
            validate_card(number)
        except ValidationError as exc:
            errors['card_number'] = exc.messages
    else:
        errors['card_number'] = ['شماره کارتی را که خریداران به آن واریز کنند بنویسید.']

    if not owner:
        errors['card_owner'] = ['نام صاحب کارت را بنویسید؛ خریدار آن را در برنامه‌ی بانک می‌بیند.']

    if iban:
        try:
            validate_iban(iban)
        except ValidationError as exc:
            errors['card_iban'] = exc.messages

    if errors:
        raise ValidationError(errors)

    return {
        'card_number': number,
        'card_owner': owner[:100],
        'card_bank': ' '.join((card_bank or '').split())[:50],
        'card_iban': iban,
    }


@transaction.atomic
def set_payment_method(*, by, method, card_number='', card_owner='', card_bank='', card_iban=''):
    """
    خریداران با درگاه آنلاین پرداخت کنند یا با واریز به کارت چارسو. با برگشتن به درگاه،
    مشخصات کارت دست نمی‌خورد تا روشن کردن دوباره‌اش ساده باشد.
    """

    from django.urls import reverse

    from orders.gateways import gateway_ready

    M = PlatformSetting.PaymentMethod

    if method not in M.values:
        raise ValidationError({'payment_method': ['روش پرداخت را انتخاب کنید.']})

    if method == M.GATEWAY and not gateway_ready():
        raise ValidationError({'payment_method': [
            'سایت هنوز درگاه پرداخت ندارد؛ اول آن را در فایل .env تنظیم کنید (راهنما: DEPLOY.md، بخش پرداخت).'
        ]})

    card = _clean_card(card_number, card_owner, card_bank, card_iban) if method == M.CARD else {}
    setting = PlatformSetting.objects.select_for_update().filter(singleton_key=1).first()

    if setting is None:
        raise ValidationError('اول درصد کمیسیون را ذخیره کنید.')

    destination = (setting.card_number, setting.card_iban)
    setting.payment_method = method

    for field, value in card.items():
        setattr(setting, field, value)

    setting.save()

    # پول خریداران به این شماره می‌رود؛ اگر کسی پنهانی عوضش کند، بقیه‌ی مدیرها باید ببینند
    if (setting.card_number, setting.card_iban) != destination:
        notify_staff(
            'شماره کارت یا شبای واریز خریداران عوض شد',
            f'توسط {by.get_full_name() or by.phone_number}. کارت تازه: {mask_card(setting.card_number)} '
            f'به نام {setting.card_owner}. اگر از این تغییر خبر ندارید، همین حالا بررسی کنید.',
            reverse('staff:settings'),
        )

    return setting


# --------------------------------------------------
# ثبت فروشنده و سفارش توسط مدیر
# --------------------------------------------------

def _account_for(data):
    """کاربر موجود (از فرم) یا ساخت حساب تازه با شماره و رمزی که مدیر داده است."""

    user = data.get('existing_user')

    if user is not None:
        return user

    return User.objects.create_user(
        data['phone_number'],
        password=data['password'],
        first_name=data['first_name'].strip(),
        last_name=data['last_name'].strip(),
    )


@transaction.atomic
def create_seller_by_staff(*, by, data):
    """
    فروشگاه تازه با وضعیت «تأییدشده». قرارداد همکاری را خود فروشنده باید با اولین
    ورود بپذیرد؛ مدیر به جای او نمی‌پذیرد.
    """

    from sellers.models import ShippingMethod

    user = _account_for(data)

    seller = SellerProfile(
        user=user,
        shop_name=data['shop_name'],
        national_code=data['national_code'],
        description=(data.get('description') or '').strip(),
        city=data['city'],
        address=(data.get('address') or '').strip(),
        contact_phone=user.phone_number,
        accepts_custom_orders=bool(data.get('accepts_custom_orders')),
        status=SellerProfile.Status.APPROVED,
        is_accepting_orders=False,
    )

    if data.get('sample_photo'):
        seller.sample_photo = data['sample_photo']

    seller._changed_by = by
    seller.full_clean(exclude=['slug', 'sample_photo'])
    seller.save()

    shipping_name = (data.get('shipping_name') or '').strip()

    if shipping_name:
        ShippingMethod.objects.create(
            seller=seller,
            name=shipping_name,
            cost=data.get('shipping_cost') or 0,
        )

        if data.get('is_accepting_orders'):
            seller.is_accepting_orders = True
            seller.save(update_fields=['is_accepting_orders'])

    return seller


STAFF_ORDER_PAYMENT_HOURS = 48
OFFLINE_GATEWAY = 'offline'


def _default_shipping(seller_ids):
    """ارزان‌ترین روش ارسال فعال هر فروشگاه؛ همان پیش‌فرض صفحه‌ی تکمیل خرید."""

    from sellers.models import ShippingMethod

    methods = {}

    for method in ShippingMethod.objects.filter(seller_id__in=seller_ids, is_active=True).order_by('cost', 'id'):
        methods.setdefault(method.seller_id, method.pk)

    return methods


@transaction.atomic
def create_order_for_customer(*, by, data, items):
    """
    سفارشی که مدیر برای مشتری ثبت می‌کند (مثلاً سفارش تلفنی).

    items: [(variant، نوع عرضه، تعداد)]. با پرداخت «بیرون از سایت» سفارش همان لحظه
    پرداخت‌شده ثبت و برای فروشنده فرستاده می‌شود؛ وگرنه مشتری تا ۴۸ ساعت از
    صفحه‌ی سفارش در سایت پرداخت می‌کند.
    """

    from django.urls import reverse
    from django.utils import timezone

    from core.notifications import BUYER, notify
    from orders.models import Order, Payment
    from orders.payment_services import _finalize_paid_order
    from orders.services import PAYMENT_TIMEOUT_MINUTES, OrderLine, build_order
    from users.models import CustomerAddress, CustomerProfile

    if not items:
        raise ValidationError('دست‌کم یک محصول برای سفارش انتخاب کنید.')

    customer = _account_for(data)
    profile, _ = CustomerProfile.objects.get_or_create(user=customer)

    address = CustomerAddress(
        profile=profile,
        city=data['city'],
        address=data['address'].strip(),
        postal_code=data['postal_code'],
        plaque=(data.get('plaque') or '').strip(),
        unit=(data.get('unit') or '').strip(),
        is_default=not profile.addresses.filter(is_active=True).exists(),
    )
    address.title = CustomerAddress.make_title(address.address, address.city)
    address.save()

    merged = {}

    for variant, supply_type, quantity in items:
        key = (variant.pk, supply_type)
        merged[key] = merged.get(key, 0) + quantity

    lines = [
        OrderLine(variant_id=variant_id, supply_type=supply_type, quantity=quantity)
        for (variant_id, supply_type), quantity in merged.items()
    ]

    seller_ids = {variant.product.seller_id for variant, _, _ in items}
    shipping = _default_shipping(seller_ids)

    for variant, _, _ in items:
        if variant.product.seller_id not in shipping:
            raise ValidationError(f'فروشگاه «{variant.product.seller.shop_name}» روش ارسال فعال ندارد.')

    paid = data.get('payment') == 'paid'

    order = build_order(
        customer,
        address,
        lines,
        shipping,
        (data.get('customer_note') or '').strip(),
        created_by=by,
        payment_minutes=PAYMENT_TIMEOUT_MINUTES if paid else STAFF_ORDER_PAYMENT_HOURS * 60,
    )

    order.created_by_staff = by
    order.save(update_fields=['created_by_staff', 'updated_at'])

    if paid:
        now = timezone.now()
        order = Order.objects.select_for_update().get(pk=order.pk)
        payment = Payment.objects.create(
            order=order,
            amount=order.total_price,
            status=Payment.Status.SUCCESS,
            gateway=OFFLINE_GATEWAY,
            gateway_reference=data['payment_reference'].strip()[:255],
            verified_at=now,
        )
        _finalize_paid_order(order, payment, now)
    else:
        notify(
            customer,
            f'سفارش #{order.pk} برای شما ثبت شد',
            f'پشتیبانی چارسو این سفارش را برایتان ثبت کرد. برای قطعی شدن، تا {STAFF_ORDER_PAYMENT_HOURS} ساعت '
            'از صفحه‌ی سفارش پرداخت کنید.',
            reverse('orders:order_detail', args=[order.pk]),
            audience=BUYER,
        )

    return order
