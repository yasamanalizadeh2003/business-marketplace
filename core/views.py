
from django.shortcuts import render
from django.core.paginator import Paginator
from django.db.models import (
    Count,
    Exists,
    F,
    Prefetch,
    Q,
    OuterRef,
    Subquery,
)
from django.db.models.functions import Coalesce

from locations.models import City
from products.models import Product, ProductImage, ProductVariant, Category
from products.search import search_products
from sellers.models import SellerProfile, ShippingMethod
from cart.models import Cart, CartItem

# قیمت قابل استفاده برای مرتب‌سازی:
# ابتدا قیمت محصول آماده و در صورت نبود آن، قیمت ثابت پیش‌سفارش
VARIANT_PRICE = (
    ProductVariant.objects
    .filter(
        product=OuterRef('pk'),
        is_default=True,
        is_active=True,
        is_deleted=False,
    )
    .annotate(
        effective_price=Coalesce('stock_price', 'preorder_price')
    )
    .values('effective_price')[:1]
)


SORT_ORDERS = {
    'new': ['-id'],
    'cheap': [F('effective_price').asc(nulls_last=True), '-id'],
    'expensive': [F('effective_price').desc(nulls_last=True), '-id'],
}


# فقط محصولات تأییدشده و حذف‌نشده از فروشنده‌های تأییدشده
# و دسته‌بندی‌های فعال نمایش داده می‌شوند.
VISIBLE_PRODUCTS = Q(
    status=Product.Status.APPROVED,
    is_deleted=False,
    seller__status=SellerProfile.Status.APPROVED,
    seller__is_deleted=False,
    category__is_active=True,
    category__is_deleted=False,
)


def purchasable_variants():
    """تنوع‌هایی که الان می‌شود سفارششان داد: موجودی آماده دارند یا سفارشی ساخته می‌شوند."""

    return ProductVariant.objects.filter(
        Q(has_stock=True, inventory__stock_quantity__gt=F('inventory__reserved_quantity'))
        | Q(accepts_preorders=True),
        is_active=True,
        is_deleted=False,
    )


def only_available(products):
    """
    محصولاتی که خریدار واقعاً می‌تواند سفارش دهد: فروشنده سفارش می‌پذیرد، روش ارسال
    فعال دارد و دست‌کم یکی از تنوع‌ها موجود یا سفارشی است.
    """

    return products.filter(
        Exists(purchasable_variants().filter(product=OuterRef('pk'))),
        Exists(ShippingMethod.objects.filter(seller=OuterRef('seller'), is_active=True)),
        seller__is_accepting_orders=True,
    )


def visible_sellers():
    return (
        SellerProfile.objects
        .filter(
            status=SellerProfile.Status.APPROVED,
            is_deleted=False,
        )
        .select_related('city')
        .annotate(
            products_count=Count(
                'products',
                filter=Q(
                    products__status=Product.Status.APPROVED,
                    products__is_deleted=False,
                    products__category__is_active=True,
                    products__category__is_deleted=False,
                ),
            )
        )
        .filter(products_count__gt=0)
    )


def visible_products():
    """
    محصولات قابل نمایش و قابل سفارش همراه با قیمت مؤثر، تصاویر و تنوع‌ها (برای کارت محصول).
    محصول ناموجود یا محصول فروشنده‌ای که سفارش نمی‌پذیرد در فهرست‌ها نمی‌آید.
    """

    return (
        only_available(Product.objects.filter(VISIBLE_PRODUCTS))
        .annotate(
            effective_price=Subquery(VARIANT_PRICE)
        )
        .select_related(
            'seller',
            'seller__city',
            'category',
        )
        .prefetch_related(
            Prefetch(
                'images',
                queryset=ProductImage.objects.order_by(
                    '-is_primary',
                    'sort_order',
                    'id',
                ),
                to_attr='all_images',
            ),
            Prefetch(
                'variants',
                queryset=(
                    ProductVariant.objects
                    .filter(
                        is_active=True,
                        is_deleted=False,
                    )
                    .select_related('inventory')
                    .order_by('-is_default', 'id')
                ),
                to_attr='card_variants',
            ),
        )
    )


def _can_order(variant):
    if variant.accepts_preorders:
        return True

    inventory = getattr(variant, 'inventory', None) if variant.has_stock else None
    return bool(inventory and inventory.available_quantity > 0)


def prepare_product_cards(request, products):
    """
    تنوعی که کارت نشان می‌دهد: تنوع پیش‌فرض اگر قابل سفارش باشد، وگرنه اولین تنوع
    قابل سفارش. تعداد همان تنوع در سبد هم برای دکمه‌های + و − پیوست می‌شود.
    """

    for product in products:
        variants = getattr(product, 'card_variants', None)

        if variants is None:
            variants = list(product.variants.filter(is_active=True, is_deleted=False).order_by('-is_default', 'id'))

        product.card_variant = next(
            (variant for variant in variants if _can_order(variant)),
            variants[0] if variants else None,
        )

    attach_cart_quantities(request, products)


def attach_cart_quantities(request, products):
    """تعداد هر تنوع در سبد خرید فعلی، برای دکمه‌های + و − روی کارت محصول."""

    cart_quantities = {}

    if request.user.is_authenticated:
        cart_quantities = dict(
            CartItem.objects.filter(
                cart__user=request.user,
                supply_type=CartItem.SupplyType.STOCK,
            ).values_list(
                'variant_id',
                'quantity',
            )
        )
    else:
        session_cart = request.session.get('cart', {})

        for key, item in session_cart.items():
            if key.endswith(':STOCK'):
                try:
                    variant_id = int(item['variant_id'])
                    cart_quantities[variant_id] = int(item['quantity'])
                except (KeyError, ValueError, TypeError):
                    continue

    for product in products:
        variant = getattr(product, 'card_variant', None)

        if variant is not None:
            variant.cart_quantity = cart_quantities.get(variant.id, 0)


def home(request):

    # پارامترهای جستجو و فیلتر
    q = request.GET.get('q', '').strip()
    by = 'seller' if request.GET.get('by') == 'seller' else 'product'
    selected_category = request.GET.get('category', '')
    selected_city = request.GET.get('city', '')

    if not selected_city.isdigit():
        selected_city = ''

    sort = request.GET.get('sort', 'new')

    if sort not in SORT_ORDERS:
        sort = 'new'

    # محصولات قابل نمایش همراه با اطلاعات تنوع پیش‌فرض و موجودی
    products = visible_products()

    # جستجو
    matched_sellers = []

    if q:
        if by == 'seller':
            products = products.filter(
                seller__shop_name__icontains=q
            )

            matched_sellers = (
                visible_sellers()
                .filter(shop_name__icontains=q)
                .order_by('-products_count')[:6]
            )
        else:
            products = search_products(products, q)

    # فیلتر دسته‌بندی و زیردسته‌ها
    selected_category_obj = None

    if selected_category:
        selected_category_obj = Category.objects.filter(
            slug=selected_category,
            is_active=True,
            is_deleted=False,
        ).first()

        products = products.filter(
            Q(category__slug=selected_category)
            | Q(category__parent__slug=selected_category)
        )

    # فیلتر شهر
    if selected_city:
        products = products.filter(
            seller__city_id=selected_city
        )

    # مرتب‌سازی
    products = products.order_by(*SORT_ORDERS[sort])

    # صفحه‌بندی
    paginator = Paginator(products, 12)
    page_obj = paginator.get_page(request.GET.get('page'))

    # تنوع نمایشی هر کارت و تعداد آن در سبد خرید
    prepare_product_cards(request, page_obj)

    # دسته‌بندی‌های فعال
    active_categories = Category.objects.filter(
        is_active=True,
        is_deleted=False,
    )

    categories = (
        active_categories
        .filter(parent__isnull=True)
        .prefetch_related(
            Prefetch(
                'children',
                queryset=active_categories,
                to_attr='active_children',
            )
        )
    )

    # شناسه دسته‌بندی والد انتخاب‌شده
    active_parent_id = None

    if selected_category_obj:
        active_parent_id = (
            selected_category_obj.parent_id
            or selected_category_obj.id
        )

    # شهرهای دارای محصول قابل سفارش
    cities = (
        City.objects
        .filter(
            id__in=only_available(Product.objects.filter(VISIBLE_PRODUCTS))
            .values('seller__city_id')
        )
        .order_by('name')
    )

    # فروشنده‌های برگزیده
    featured_sellers = (
        visible_sellers()
        .order_by('-products_count', '-approved_at')[:3]
    )

    # آمار صفحه اصلی
    total_products = only_available(
        Product.objects.filter(VISIBLE_PRODUCTS)
    ).count()

    total_sellers = SellerProfile.objects.filter(
        status=SellerProfile.Status.APPROVED,
        is_deleted=False,
    ).count()

    # پروفایل فروشندگی کاربر فعلی
    seller_profile = None

    if request.user.is_authenticated:
        seller_profile = getattr(
            request.user,
            'seller_profile',
            None,
        )

    stores = SellerProfile.objects.filter(
        is_deleted=False,
        status=SellerProfile.Status.APPROVED,
    )

    return render(
        request,
        'home.html',
        {
            'products': page_obj,
            'categories': categories,
            'cities': cities,
            'featured_sellers': featured_sellers,
            'matched_sellers': matched_sellers,
            'seller_profile': seller_profile,

            'q': q,
            'by': by,
            'selected_category': selected_category,
            'selected_category_obj': selected_category_obj,
            'active_parent_id': active_parent_id,
            'selected_city': selected_city,
            'sort': sort,

            'stores': stores,

            'total_products': total_products,
            'total_sellers': total_sellers,
        },
    )


def about(request):
    """صفحه‌ی «درباره ما»؛ مهلت پشتیبانی از همان تنظیمی خوانده می‌شود که قانون را اجرا می‌کند."""

    from disputes.services import dispute_window_days

    return render(request, 'core/about.html', {
        'support_days': dispute_window_days(),
    })
