from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.shortcuts import redirect, render,get_object_or_404
from django.views.decorators.http import require_POST
from products.forms import ProductForm
from products.models import Product, ProductImage

from .decorators import seller_required
from .forms import SellerRegistrationForm
from .models import SellerProfile

MAX_IMAGES = 5

@login_required
def seller_signup(request):

    profile = SellerProfile.objects.filter(user=request.user).first()

    # پروفایل فعال دارد: فقط ردشده‌ها اجازه‌ی ارسال دوباره دارند
    if profile and not profile.is_deleted:
        if profile.status != SellerProfile.Status.REJECTED:
            messages.info(
                request,
                'شما قبلاً درخواست فروشندگی ثبت کرده‌اید.'
            )
            return redirect('seller_status')

    # پروفایل ردشده یا حذف‌شده‌ی قبلی ویرایش می‌شود، نه اینکه رکورد تازه ساخته شود
    instance = profile if profile else None

    if request.method == 'POST':
        form = SellerRegistrationForm(
            request.POST,
            request.FILES,
            instance=instance
        )

        if form.is_valid():
            seller = form.save(commit=False)

            seller.user = request.user
            seller.status = SellerProfile.Status.PENDING
            seller.is_accepting_orders = False
            seller.rejection_reason = ''
            seller.approved_at = None
            seller.is_deleted = False
            seller.deleted_at = None

            try:
                with transaction.atomic():
                    seller.save()
            except IntegrityError:
                # دو بار ارسال همزمان یا تداخل یکتایی در سطح دیتابیس
                form.add_error(
                    None,
                    'ثبت درخواست انجام نشد. اگر قبلاً درخواست داده‌اید '
                    'وضعیت آن را بررسی کنید، در غیر این صورت دوباره تلاش کنید.'
                )
            else:
                messages.success(
                    request,
                    'درخواست فروشندگی شما ثبت شد. وضعیت آن را از همین بخش دنبال کنید.'
                )
                return redirect('seller_status')

    else:
        form = SellerRegistrationForm(instance=instance)

    return render(
        request,
        'sellers/seller_signup.html',
        {'form': form}
    )



@login_required
def seller_status(request):

    seller = SellerProfile.objects.filter(
        user=request.user,
        is_deleted=False
    ).first()

    if not seller:
        return redirect('seller_signup')

    return render(
        request,
        'sellers/status.html',
        {'seller': seller}
    )


@seller_required
def seller_dashboard(request):
    seller = SellerProfile.objects.filter(
        user=request.user, is_deleted=False
    ).first()

    if not seller:
        return redirect('seller_signup')

    if seller.status != SellerProfile.Status.APPROVED:
        return redirect('seller_status')

    return render(request, 'sellers/dashboard.html', {
        'seller': seller,
        'products_count': seller.products.filter(is_deleted=False).count(),
    })

@seller_required
@require_POST
def seller_product_delete(request, pk):
    product = get_object_or_404(
        Product,
        pk=pk,
        seller__user=request.user
    )

    product.is_deleted = True
    product.save(update_fields=['is_deleted'])

    return redirect('seller_products')


@seller_required
def seller_products(request):
    seller = request.seller

    products = (
        Product.objects
        .filter(seller=seller, is_deleted=False)
        .select_related('category')
        .prefetch_related(
            Prefetch(
                'images',
                queryset=ProductImage.objects.order_by('-is_primary', 'id'),
                to_attr='all_images',
            )
        )
        .order_by('-id')
    )

    return render(request, 'sellers/products.html', {
        'seller': seller,
        'products': products,
    })


def _images_error(images):
    """متن خطای تصاویر؛ اگر مشکلی نباشد None."""
    if len(images) > MAX_IMAGES:
        return f'حداکثر {MAX_IMAGES} تصویر می‌توانید بارگذاری کنید.'

    field = forms.ImageField()
    for image in images:
        try:
            field.clean(image)
        except ValidationError:
            return f'فایل «{image.name}» تصویر معتبری نیست.'
    return None


@seller_required
def seller_product_create(request):
    form = ProductForm(request.POST or None)
    image_error = None

    if request.method == 'POST':
        images = request.FILES.getlist('images')
        image_error = _images_error(images)

        if form.is_valid() and not image_error:
            with transaction.atomic():
                product = form.save(commit=False)
                product.seller = request.seller
                product.save()

                ProductImage.objects.bulk_create([
                    ProductImage(
                        product=product,
                        image=image,
                        is_primary=(i == 0),
                        sort_order=i,
                    )
                    for i, image in enumerate(images)
                ])

            return redirect('seller_products')

    return render(request, 'sellers/add_product.html', {
        'form': form,
        'max_images': MAX_IMAGES,
        'image_error': image_error,
    })

@seller_required
def seller_product_edit(request, pk):
    product = get_object_or_404(
        Product,
        pk=pk,
        seller=request.seller,
        is_deleted=False,
    )

    # تصاویر فعلی محصول
    existing_images = product.images.all().order_by(
        '-is_primary', 'sort_order', 'id'
    )
    existing_count = existing_images.count()

    # تشخیص نوع فروش قبلی
    if product.made_to_order and product.stock > 0:
        initial_sale_mode = 'both'
    elif product.made_to_order:
        initial_sale_mode = 'custom'
    else:
        initial_sale_mode = 'ready'

    form = ProductForm(
        request.POST or None,
        instance=product,
    )

    image_error = None

    if request.method == 'POST':
        images = request.FILES.getlist('images')

        # بررسی معتبر بودن تصاویر جدید
        image_error = _images_error(images)

        # حداکثر ۵ تصویر برای مجموع تصاویر قبلی و جدید
        if existing_count + len(images) > MAX_IMAGES:
            image_error = (
                f'این محصول {existing_count} تصویر دارد. '
                f'در مجموع حداکثر {MAX_IMAGES} تصویر مجاز است.'
            )

        if form.is_valid() and not image_error:
            with transaction.atomic():
                updated_product = form.save(commit=False)
                updated_product.seller = request.seller
                updated_product.save()

                # تصاویر جدید به تصاویر قبلی اضافه می‌شوند
                ProductImage.objects.bulk_create([
                    ProductImage(
                        product=updated_product,
                        image=image,
                        is_primary=(existing_count == 0 and i == 0),
                        sort_order=existing_count + i,
                    )
                    for i, image in enumerate(images)
                ])

            messages.success(request, 'تغییرات محصول با موفقیت ذخیره شد.')
            return redirect('seller_products')

    return render(request, 'sellers/add_product.html', {
        'form': form,
        'is_edit': True,
        'product': product,
        'existing_images': existing_images,
        'initial_sale_mode': initial_sale_mode,
        'max_images': max(0, MAX_IMAGES - existing_count),
        'image_error': image_error,
    })



# ───────────── سفارش‌ها ─────────────
# @seller_required
# def seller_orders(request):
#     seller = request.seller

#     return render(request, 'sellers/orders.html', {
#         'seller': seller,
#         'orders': [],   # بعد از ساخت مدل سفارش
#     })


# ───────────── اطلاعات فروشگاه ─────────────
# @seller_required
# def seller_profile(request):
#     seller = request.seller

#     if request.method == 'POST':
#         form = SellerProfileForm(request.POST, request.FILES, instance=seller)
#         if form.is_valid():
#             form.save()
#             messages.success(request, 'اطلاعات فروشگاه ذخیره شد.')
#             return redirect('seller_profile')
#     else:
#         form = SellerProfileForm(instance=seller)

#     return render(request, 'sellers/profile.html', {
#         'seller': seller,
#         'form': form,
#     })

# ───────────────── sellers/urls.py ─────────────────
# from django.urls import path
# from . import views
#
# urlpatterns = [
#     path('panel/', views.seller_dashboard, name='seller_dashboard'),
#     # بقیه را وقتی ساختی باز کن:
#     # path('panel/products/', views.seller_products, name='seller_products'),
#     # path('panel/products/new/', views.seller_product_create, name='seller_product_create'),
#     # path('panel/orders/', views.seller_orders, name='seller_orders'),
#     # path('panel/shop/', views.seller_shop_info, name='seller_shop_info'),
# ]
