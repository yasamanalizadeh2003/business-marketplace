"""
کارهای مدیر در پنل مدیریت. تاریخچه‌ی وضعیت و اعلان به فروشنده را خود مدل‌ها
هنگام ذخیره ثبت می‌کنند؛ اینجا فقط مجاز بودن تغییر و دلیل آن بررسی می‌شود.
"""

from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction

from core.models import PlatformSetting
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
