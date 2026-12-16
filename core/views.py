from django.shortcuts import render
from django.core.paginator import Paginator
from django.db.models import Count, F, Prefetch, Q

from locations.models import City
from products.models import Product, ProductImage, Category
from sellers.models import SellerProfile


# گزینه‌های مرتب‌سازی محصولات
SORT_ORDERS = {
    'new': ['-id'],
    'cheap': [F('price').asc(nulls_last=True), '-id'],
    'expensive': [F('price').desc(nulls_last=True), '-id'],
}

# فقط محصولات تأییدشده و حذف‌نشده از فروشنده‌های تأییدشده و دسته‌بندی‌های فعال نمایش داده می‌شوند
VISIBLE_PRODUCTS = Q(
    status=Product.Status.APPROVED,
    is_deleted=False,
    seller__status=SellerProfile.Status.APPROVED,
    seller__is_deleted=False,
    category__is_active=True,
    category__is_deleted=False,
)


def visible_sellers():
    # فروشنده‌های تأییدشده به همراه تعداد محصولات قابل نمایش‌شان
    return (
        SellerProfile.objects
        .filter(status=SellerProfile.Status.APPROVED, is_deleted=False)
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


def home(request):

    # دریافت پارامترهای جستجو و فیلتر از URL
    q = request.GET.get('q', '').strip()
    by = 'seller' if request.GET.get('by') == 'seller' else 'product'
    selected_category = request.GET.get('category', '')
    selected_city = request.GET.get('city', '')
    if not selected_city.isdigit():
        selected_city = ''
    sort = request.GET.get('sort', 'new')
    if sort not in SORT_ORDERS:
        sort = 'new'

    # دریافت محصولات قابل نمایش
    products = (
        Product.objects
        .filter(VISIBLE_PRODUCTS)
        .select_related('seller__city')
        .prefetch_related(
    Prefetch(
        'images',
        queryset=ProductImage.objects.order_by('-is_primary', 'id'),
        to_attr='all_images',
    )
)
    )

    # جستجو بر اساس محصول یا فروشنده
    matched_sellers = []
    if q:
        if by == 'seller':
            products = products.filter(seller__shop_name__icontains=q)
            matched_sellers = visible_sellers().filter(
                shop_name__icontains=q
            ).order_by('-products_count')[:6]
        else:
            products = products.filter(
                Q(title__icontains=q) | Q(description__icontains=q)
            )

    # فیلتر بر اساس دسته‌بندی (شامل زیردسته‌ها)
    selected_category_obj = None
    if selected_category:
        selected_category_obj = Category.objects.filter(slug=selected_category).first()
        products = products.filter(
            Q(category__slug=selected_category) |
            Q(category__parent__slug=selected_category)
        )

    # فیلتر بر اساس شهر فروشنده
    if selected_city:
        products = products.filter(seller__city_id=selected_city)

    products = products.order_by(*SORT_ORDERS[sort])

    # صفحه‌بندی بعد از اعمال فیلترها
    paginator = Paginator(products, 12)
    page_obj = paginator.get_page(request.GET.get('page'))

    # دسته‌بندی‌های والد فعال به همراه زیردسته‌های فعال‌شان (برای کشوی دسته‌بندی)
    active_categories = Category.objects.filter(is_active=True, is_deleted=False)
    categories = active_categories.filter(parent__isnull=True).prefetch_related(
        Prefetch('children', queryset=active_categories, to_attr='active_children')
    )

    # والدی که هنگام باز شدن کشو باید انتخاب‌شده باشد
    active_parent_id = None
    if selected_category_obj:
        active_parent_id = selected_category_obj.parent_id or selected_category_obj.id

    # شهرهایی که محصول قابل نمایش دارند
    cities = City.objects.filter(
        id__in=Product.objects.filter(VISIBLE_PRODUCTS).values('seller__city_id')
    ).order_by('name')

    # فروشنده‌های برگزیده
    featured_sellers = visible_sellers().order_by('-products_count', '-approved_at')[:3]

    # آمار نمایش داده‌شده در هیرو

    # تعداد محصولات قابل نمایش
    total_products = Product.objects.filter(VISIBLE_PRODUCTS).count()

    # تعداد فروشگاه‌های تأییدشده دارای محصول قابل نمایش
    total_sellers = SellerProfile.objects.filter(
    status=SellerProfile.Status.APPROVED,
    is_deleted=False).count()

    # پروفایل فروشندگی کاربر فعلی (برای نمایش بخش مناسب در انتهای صفحه)
    seller_profile = getattr(request.user, 'seller_profile', None)
    stores = SellerProfile.objects.filter(is_deleted=False,status='APPROVED')

    return render(request, 'home.html', {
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

    # آمار هیرو
    'total_products': total_products,
    'total_sellers': total_sellers,
})