from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.shortcuts import redirect, render,get_object_or_404
from django.views.decorators.http import require_POST
from products.forms import (
    ProductForm,
    ProductVariantForm,
    ProductAttributeForm,
)
from products.models import Product, ProductImage, ProductVariant
from products.services import create_product, update_product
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
            seller.contact_phone = request.user.phone_number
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
def seller_category_attributes(request):
    category_id = request.GET.get('category_id')

    category = get_object_or_404(
        Product._meta.get_field('category').remote_field.model,
        pk=category_id,
        is_active=True,
        is_deleted=False,
    )

    attribute_form = ProductAttributeForm(
        category=category,
    )

    return render(
        request,
        'sellers/partials/product_attributes.html',
        {
            'attribute_form': attribute_form,
        },
    )


@seller_required
def seller_product_create(request):
    form = ProductForm(request.POST or None)
    variant_form = ProductVariantForm(request.POST or None)
    image_error = None

    if request.method == 'POST':
        images = request.FILES.getlist('images')
        image_error = _images_error(images)
    else:
        images = []

    product_valid = form.is_valid()

    category = form.cleaned_data.get('category') if product_valid else None

    if product_valid:
        product = form.save(commit=False)
        product.seller = request.seller
        variant_form.instance.product = product
        variant_valid = variant_form.is_valid()
    else:
        product = None
        variant_valid = False

    attribute_form = ProductAttributeForm(
        request.POST or None,
        category=category,
    )

    attribute_valid = (
        attribute_form.is_valid()
        if product_valid
        else False
    )

    if (
        product_valid
        and variant_valid
        and attribute_valid
        and not image_error
    ):
        variant_data = {
            field: variant_form.cleaned_data[field]
            for field in ProductVariantForm.Meta.fields
        }

        stock_quantity = (
            variant_form.cleaned_data.get('stock_quantity') or 0
        )

        try:
            with transaction.atomic():
                product = create_product(
                    product=product,
                    variant_data=variant_data,
                    stock_quantity=stock_quantity,
                    attribute_values=attribute_form.get_values(),
                    created_by=request.user,
                )

                ProductImage.objects.bulk_create([
                    ProductImage(
                        product=product,
                        image=image,
                        is_primary=(i == 0),
                        sort_order=i,
                    )
                    for i, image in enumerate(images)
                ])

        except ValidationError as exc:
            attribute_form.add_error(None, exc)
        except IntegrityError:
            form.add_error(
                None,
                'ثبت محصول انجام نشد. لطفاً اطلاعات را بررسی و دوباره تلاش کنید.'
            )
        else:
            messages.success(
                request,
                'محصول با موفقیت ثبت شد.'
            )
            return redirect('seller_products')

    return render(request, 'sellers/add_product.html', {
        'form': form,
        'variant_form': variant_form,
        'attribute_form': attribute_form,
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

    variant = get_object_or_404(
        ProductVariant,
        product=product,
        is_default=True,
        is_deleted=False,
    )

    existing_images = product.images.all().order_by(
        '-is_primary', 'sort_order', 'id'
    )
    existing_count = existing_images.count()

    form = ProductForm(
        request.POST or None,
        instance=product,
    )

    variant_form = ProductVariantForm(
        request.POST or None,
        instance=variant,
    )

    image_error = None

    if request.method == 'POST':
        images = request.FILES.getlist('images')
        image_error = _images_error(images)

        if existing_count + len(images) > MAX_IMAGES:
            image_error = (
                f'این محصول {existing_count} تصویر دارد. '
                f'در مجموع حداکثر {MAX_IMAGES} تصویر مجاز است.'
            )
    else:
        images = []

    product_valid = form.is_valid()

    category = (
        form.cleaned_data.get('category')
        if product_valid
        else product.category
    )

    if product_valid:
        for field, value in form.cleaned_data.items():
            setattr(product, field, value)

        variant_form.instance.product = product
        variant_valid = variant_form.is_valid()
    else:
        variant_valid = False

    attribute_form = ProductAttributeForm(
        request.POST or None,
        category=category,
        product=product,
    )

    attribute_valid = attribute_form.is_valid()

    if (
        product_valid
        and variant_valid
        and attribute_valid
        and not image_error
    ):
        product_data = {
            field: form.cleaned_data[field]
            for field in ProductForm.Meta.fields
        }

        variant_data = {
            field: variant_form.cleaned_data[field]
            for field in ProductVariantForm.Meta.fields
        }

        stock_quantity = (
            variant_form.cleaned_data.get('stock_quantity') or 0
        )

        try:
            with transaction.atomic():
                update_product(
                    product=product,
                    product_data=product_data,
                    variant_data=variant_data,
                    stock_quantity=stock_quantity,
                    attribute_values=attribute_form.get_values(),
                    created_by=request.user,
                )

                ProductImage.objects.bulk_create([
                    ProductImage(
                        product=product,
                        image=image,
                        is_primary=(
                            existing_count == 0 and i == 0
                        ),
                        sort_order=existing_count + i,
                    )
                    for i, image in enumerate(images)
                ])

        except ValidationError as exc:
            attribute_form.add_error(None, exc)
        except IntegrityError:
            form.add_error(
                None,
                'ذخیره تغییرات انجام نشد. لطفاً دوباره تلاش کنید.'
            )
        else:
            messages.success(
                request,
                'تغییرات محصول با موفقیت ذخیره شد.'
            )
            return redirect('seller_products')

    return render(request, 'sellers/add_product.html', {
        'form': form,
        'variant_form': variant_form,
        'attribute_form': attribute_form,
        'is_edit': True,
        'product': product,
        'existing_images': existing_images,
        'max_images': max(0, MAX_IMAGES - existing_count),
        'image_error': image_error,
    })
