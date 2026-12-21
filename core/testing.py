"""
ابزارهای مشترک تست‌ها: ساخت سریع کاربر، فروشنده، محصول و سفارش.
"""

from cart.models import Cart, CartItem
from core.models import PlatformSetting
from locations.models import City, Province
from orders.services import create_order
from products.models import Category, Product
from products.services import create_product
from sellers.models import SellerProfile, ShippingMethod
from users.models import CustomerAddress, CustomerProfile, User


PASSWORD = 'Test-pass-1234'


def make_national_code(number):
    """ساخت کد ملی معتبر (با رقم کنترل درست) از یک عدد."""
    prefix = f'1{number % 10 ** 8:08d}'
    total = sum(int(prefix[i]) * (10 - i) for i in range(9))
    remainder = total % 11
    check = remainder if remainder < 2 else 11 - remainder
    return f'{prefix}{check}'


def make_city(name='تهران'):
    province, _ = Province.objects.get_or_create(name=name)
    city, _ = City.objects.get_or_create(province=province, name=name)
    return city


def make_user(phone, **extra):
    extra.setdefault('first_name', 'کاربر')
    extra.setdefault('last_name', 'آزمایشی')
    return User.objects.create_user(phone, PASSWORD, **extra)


def make_seller(
    phone='09120000001',
    *,
    status=SellerProfile.Status.APPROVED,
    accepting=True,
):
    user = make_user(phone)

    return SellerProfile.objects.create(
        user=user,
        shop_name=f'فروشگاه {phone[-4:]}',
        national_code=make_national_code(int(phone[-8:])),
        city=make_city(),
        contact_phone=phone,
        status=status,
        is_accepting_orders=accepting,
    )


def make_category(name='شیرینی'):
    category, _ = Category.objects.get_or_create(name=name)
    return category


def make_product(
    seller,
    title='کیک خانگی',
    *,
    status=Product.Status.APPROVED,
    variant=None,
    stock_quantity=0,
):
    product = Product(
        seller=seller,
        category=make_category(),
        title=title,
        description='توضیح محصول',
        status=status,
    )

    return create_product(
        product=product,
        variant_data=variant or {'has_stock': True, 'stock_price': 100000},
        stock_quantity=stock_quantity,
        created_by=seller.user,
    )


def default_variant(product):
    return product.variants.get(is_default=True)


def make_address(user):
    profile, _ = CustomerProfile.objects.get_or_create(user=user)

    return CustomerAddress.objects.create(
        profile=profile,
        title='خانه',
        city=make_city(),
        address='خیابان آزادی، کوچه یک',
        postal_code='1234567890',
        is_default=not profile.addresses.filter(is_active=True).exists(),
    )


def make_platform_setting(rate=10):
    setting, _ = PlatformSetting.objects.get_or_create(
        singleton_key=1,
        defaults={'commission_rate': rate},
    )
    return setting


def make_shipping_method(seller, cost=30000):
    method, _ = ShippingMethod.objects.get_or_create(
        seller=seller,
        name='پیک',
        defaults={'cost': cost},
    )
    return method


def add_cart_item(user, variant, supply_type='STOCK', quantity=1):
    cart, _ = Cart.objects.get_or_create(user=user)

    unit_price = (
        variant.stock_price
        if supply_type == CartItem.SupplyType.STOCK
        else variant.preorder_price
    )

    return CartItem.objects.create(
        cart=cart,
        variant=variant,
        supply_type=supply_type,
        quantity=quantity,
        unit_price=unit_price,
    )


def place_order(buyer, variant, *, supply_type='STOCK', quantity=1):
    """سبد خریدار را با یک قلم پر می‌کند و سفارش ثبت می‌کند."""
    seller = variant.product.seller
    shipping = make_shipping_method(seller)
    make_platform_setting()

    add_cart_item(buyer, variant, supply_type, quantity)

    address = (
        CustomerAddress.objects
        .filter(profile__user=buyer, is_active=True)
        .first()
        or make_address(buyer)
    )

    return create_order(buyer, address.pk, {seller.pk: shipping.pk})


def pay_order(order, *, status='OK'):
    """
    پرداخت سفارش با درگاه آزمایشی (fake).
    تست‌هایی که از این تابع استفاده می‌کنند باید DEBUG=True و PAYMENT_GATEWAY='fake' داشته باشند.
    """
    from orders.payment_services import process_callback, start_payment

    start_payment(
        order_id=order.pk,
        user=order.user,
        callback_url='http://testserver/orders/payment/callback/',
    )
    payment = order.payments.latest('id')

    return process_callback(authority=payment.gateway_token, status=status)


def ship(seller_order, *, tracking_code=''):
    """فروشنده سفارش را مرحله‌به‌مرحله (بدون جا انداختن مرحله‌ای) تا «ارسال‌شده» جلو می‌برد."""

    from orders.models import SellerOrder
    from orders.workflow import SELLER, change_seller_order_status

    S = SellerOrder.Status
    steps = [S.ACCEPTED, S.PROCESSING, S.READY, S.SHIPPED]
    seller_order.refresh_from_db()

    if seller_order.status in steps:
        steps = steps[steps.index(seller_order.status) + 1:]

    for status in steps:
        change_seller_order_status(
            seller_order_id=seller_order.pk,
            to_status=status,
            actor=seller_order.seller.user,
            role=SELLER,
            tracking_code=tracking_code if status == S.SHIPPED else '',
        )

    seller_order.refresh_from_db()
    return seller_order


def make_png(name='sample.png'):
    """یک عکس PNG کوچک برای فرم‌هایی که عکس می‌خواهند."""

    from io import BytesIO

    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image

    buffer = BytesIO()
    Image.new('RGB', (4, 4), (120, 20, 40)).save(buffer, format='PNG')
    return SimpleUploadedFile(name, buffer.getvalue(), content_type='image/png')
