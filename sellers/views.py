from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, F, OuterRef, Prefetch, Sum
from django.http import Http404
from django.shortcuts import redirect, render, get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_POST
from core.views import SORT_ORDERS, prepare_product_cards, purchasable_variants, visible_products
from core.ajax_forms import ajax_errors, ajax_redirect, wants_ajax
from products.search import search_products
from sellers.agreement import accept_agreement, agreement_terms, has_current_agreement
from orders import stages as order_stages
from orders.models import (
    OPEN_SELLER_ORDER_STATUSES,
    Order,
    OrderItem,
    SellerOrder,
    SellerOrderStatusHistory,
)
from orders.workflow import (
    ACTION_LABELS,
    SELLER,
    allowed_transitions,
    change_seller_order_status,
)
from products.forms import (
    ProductForm,
    ProductVariantForm,
    ProductAttributeForm,
)
from products.models import Product, ProductImage, ProductVariant
from products.services import create_product, set_product_active, update_product
from .decorators import seller_required
from .forms import SellerRegistrationForm, SellerShopForm, ShippingMethodForm
from .models import SellerProfile, ShippingMethod

MAX_IMAGES = 5


def _attach_service_error(exc, main_form, *other_forms):
    """
    خطای اعتبارسنجی سرویس‌ها را به فیلد درست در فرم مربوط وصل می‌کند.

    خطاهای بدون فیلد، یا فیلدی که در هیچ فرمی نیست، به‌صورت خطای کلی
    فرم اصلی نمایش داده می‌شوند تا هیچ خطایی بی‌صدا گم نشود.
    """
    if hasattr(exc, 'error_dict'):
        items = exc.error_dict.items()
    else:
        items = [(NON_FIELD_ERRORS, exc.error_list)]

    for field, errors in items:
        target = None

        if field != NON_FIELD_ERRORS:
            for candidate in (main_form, *other_forms):
                if field in candidate.fields:
                    target = candidate
                    break

        if target is None:
            main_form.add_error(None, errors)
        else:
            target.add_error(field, errors)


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
            accept_agreement(seller, save=False)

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

                if wants_ajax(request):
                    return ajax_redirect(reverse('seller_status'))

                return redirect('seller_status')

        # فرستادن بدون بارگذاری دوباره: عکس انتخاب‌شده با خطای فرم از بین نمی‌رود.
        if wants_ajax(request):
            return ajax_errors(form)

    else:
        form = SellerRegistrationForm(instance=instance)

    return render(
        request,
        'sellers/seller_signup.html',
        {'form': form, 'terms': agreement_terms()}
    )


def seller_agreement(request):
    """
    متن قرارداد همکاری فروشندگان (برای همه قابل دیدن). فروشنده‌ای که نسخه‌ی فعلی را
    نپذیرفته، از همین صفحه آن را می‌پذیرد.
    """

    seller = None

    if request.user.is_authenticated:
        seller = SellerProfile.objects.filter(user=request.user, is_deleted=False).first()

    if request.method == 'POST':
        if seller is None:
            return redirect('seller_signup')

        if request.POST.get('accept') == '1':
            accept_agreement(seller)
            messages.success(request, 'قرارداد همکاری فروشندگان را پذیرفتید. ممنون از همراهی‌تان.')
            return redirect('seller_dashboard' if seller.status == SellerProfile.Status.APPROVED else 'seller_status')

        messages.error(request, 'برای پذیرش، گزینه‌ی «قرارداد را خوانده‌ام و می‌پذیرم» را بزنید.')
        return redirect('seller_agreement')

    return render(request, 'sellers/agreement.html', {
        'terms': agreement_terms(),
        'seller_profile': seller,
        'needs_acceptance': seller is not None and not has_current_agreement(seller),
    })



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

    paid_orders = _paid_seller_orders(seller)

    total_sales = (
        paid_orders
        .exclude(status__in=[SellerOrder.Status.REJECTED, SellerOrder.Status.CANCELLED])
        .aggregate(total=Sum(F('total_price') - F('shipping_cost')))['total']
    )

    approved_products = seller.products.filter(
        is_deleted=False,
        status=Product.Status.APPROVED,
    )
    has_shipping = seller.shipping_methods.filter(is_active=True).exists()

    from finance.models import SellerBankAccount

    # قدم‌های شروع کار؛ تا همه انجام نشده، بالای داشبورد نمایش داده می‌شود.
    getting_started = [
        {
            'done': not seller.needs_agreement,
            'label': 'قرارداد همکاری را بخوانید و بپذیرید',
            'url': reverse('seller_agreement'),
            'action': 'خواندن قرارداد',
        },
        {
            'done': has_shipping,
            'label': 'روش ارسال تعریف کنید (مثلاً پیک یا پست) و هزینه‌اش را بنویسید',
            'url': reverse('seller_profile') + '#shipping',
            'action': 'افزودن روش ارسال',
        },
        {
            'done': seller.products.filter(is_deleted=False).exists(),
            'label': 'اولین محصولتان را اضافه کنید',
            'url': reverse('seller_product_create'),
            'action': 'افزودن محصول',
        },
        {
            'done': SellerBankAccount.objects.filter(seller=seller, is_active=True).exists(),
            'label': 'شماره شبای حسابتان را برای دریافت پول ثبت کنید',
            'url': reverse('finance:seller_finance'),
            'action': 'ثبت حساب بانکی',
        },
        {
            'done': seller.is_accepting_orders,
            'label': '«پذیرش سفارش» را روشن کنید تا مشتری‌ها بتوانند خرید کنند',
            'url': reverse('seller_profile'),
            'action': 'روشن کردن',
        },
    ]

    return render(request, 'sellers/dashboard.html', {
        'seller': seller,
        'products_count': seller.products.filter(is_deleted=False).count(),
        'new_orders_count': paid_orders.filter(status=SellerOrder.Status.PENDING).count(),
        'total_sales': total_sales or 0,
        # چرا ممکن است محصولات فروشگاه در فهرست سایت دیده نشوند
        'getting_started': getting_started,
        'getting_started_done': sum(step['done'] for step in getting_started),
        'visibility': {
            'not_accepting': not seller.is_accepting_orders,
            'no_shipping': not has_shipping,
            'out_of_stock': (
                approved_products
                .exclude(Exists(purchasable_variants().filter(product=OuterRef('pk'))))
                .count()
            ),
        },
    })

@seller_required
@require_POST
def seller_product_delete(request, pk):
    with transaction.atomic():
        # قفل محصول تا ثبت سفارش هم‌زمان با حذف تداخل نکند.
        product = get_object_or_404(
            Product.objects.select_for_update(),
            pk=pk,
            seller=request.seller,
            is_deleted=False,
        )

        has_open_orders = OrderItem.objects.filter(
            variant__product=product,
            seller_order__status__in=OPEN_SELLER_ORDER_STATUSES,
        ).exists()

        if has_open_orders:
            messages.error(
                request,
                f'محصول «{product.title}» سفارش باز دارد و تا تکمیل یا لغو '
                'آن سفارش‌ها قابل حذف نیست.'
            )
            return redirect('seller_products')

        # حذف منطقی؛ زمان حذف در save مدل ثبت می‌شود.
        product.is_deleted = True
        product.save(update_fields=['is_deleted'])

    messages.success(request, f'محصول «{product.title}» حذف شد.')
    return redirect('seller_products')


@seller_required
@require_POST
def seller_product_toggle(request, pk):
    active = request.POST.get('active') == '1'

    try:
        product = set_product_active(
            product_id=pk,
            seller=request.seller,
            active=active,
            actor=request.user,
        )
    except Product.DoesNotExist:
        raise Http404
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    else:
        messages.success(
            request,
            f'محصول «{product.title}» '
            + ('فعال شد و دوباره به خریداران نمایش داده می‌شود.' if active
               else 'غیرفعال شد و به خریداران نمایش داده نمی‌شود.'),
        )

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
            ),
            # قیمت از تنوع پیش‌فرض خوانده می‌شود.
            Prefetch(
                'variants',
                queryset=ProductVariant.objects.filter(
                    is_default=True,
                    is_deleted=False,
                ),
                to_attr='default_variants',
            ),
        )
        .order_by('-id')
    )

    products = list(products)

    # محصولی که مدیر غیرفعال کرده، از پنل فروشنده دوباره فعال نمی‌شود.
    for product in products:
        product.locked_by_admin = (
            product.status == Product.Status.INACTIVE
            and product.deactivated_by_admin()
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


def product_create_flow(request, seller, *, approved_by=None):
    """
    فرم‌های افزودن محصول (همان جادوی ۳ قدمی) برای فروشنده و پنل مدیریت.

    خروجی: (محصول ساخته‌شده یا None، context صفحه). seller می‌تواند None باشد
    (مدیر هنوز فروشگاه را انتخاب نکرده)؛ آن‌وقت فقط فرم‌ها بررسی می‌شوند.
    با approved_by، محصول از همان ابتدا تأییدشده ثبت می‌شود (ثبت مدیر).
    """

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

        if seller is not None:
            product.seller = seller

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
        seller is not None
        and product_valid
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

        if approved_by is not None:
            product.status = Product.Status.APPROVED
            product._changed_by = approved_by

        try:
            with transaction.atomic():
                product = create_product(
                    product=product,
                    variant_data=variant_data,
                    stock_quantity=stock_quantity,
                    attribute_values=attribute_form.get_values(),
                    created_by=approved_by or request.user,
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
            _attach_service_error(exc, form, variant_form, attribute_form)
        except IntegrityError:
            form.add_error(
                None,
                'ثبت محصول انجام نشد. لطفاً اطلاعات را بررسی و دوباره تلاش کنید.'
            )
        else:
            return product, None

    return None, {
        'form': form,
        'variant_form': variant_form,
        'attribute_form': attribute_form,
        'max_images': MAX_IMAGES,
        'image_error': image_error,
    }


@seller_required
def seller_product_create(request):
    product, context = product_create_flow(request, request.seller)

    if product is not None:
        messages.success(
            request,
            'محصول با موفقیت ثبت شد.'
        )
        return redirect('seller_products')

    context.update({
        'cancel_url': reverse('seller_products'),
        'attributes_url': reverse('seller_category_attributes'),
    })
    return render(request, 'sellers/add_product.html', context)


@seller_required
def seller_product_edit(request, pk):
    product = get_object_or_404(
        Product,
        pk=pk,
        seller=request.seller,
        is_deleted=False,
    )
    status_before = product.status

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
                    has_new_images=bool(images),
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
            _attach_service_error(exc, form, variant_form, attribute_form)
        except IntegrityError:
            form.add_error(
                None,
                'ذخیره تغییرات انجام نشد. لطفاً دوباره تلاش کنید.'
            )
        else:
            if (
                product.status == Product.Status.PENDING
                and status_before != Product.Status.PENDING
            ):
                messages.info(
                    request,
                    'تغییرات ذخیره شد و محصول برای بررسی دوباره به مدیر چارسو '
                    'فرستاده شد. تا تأیید دوباره، محصول به خریداران نمایش داده نمی‌شود.'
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
        'cancel_url': reverse('seller_products'),
        'attributes_url': reverse('seller_category_attributes'),
    })


# --------------------------------------------------
# صفحه عمومی فروشگاه
# --------------------------------------------------

def shop_detail(request, pk):
    """صفحه عمومی هر فروشگاه: معرفی، روش‌های ارسال و محصولات قابل نمایش."""

    seller = get_object_or_404(
        SellerProfile.objects.select_related('city', 'city__province'),
        pk=pk,
        status=SellerProfile.Status.APPROVED,
        is_deleted=False,
    )

    q = request.GET.get('q', '').strip()
    sort = request.GET.get('sort', 'new')

    if sort not in SORT_ORDERS:
        sort = 'new'

    shop_products = visible_products().filter(seller=seller)
    total_products = shop_products.count()

    if q:
        shop_products = search_products(shop_products, q)

    page_obj = Paginator(
        shop_products.order_by(*SORT_ORDERS[sort]),
        12,
    ).get_page(request.GET.get('page'))

    prepare_product_cards(request, page_obj)

    return render(request, 'sellers/shop_detail.html', {
        'seller': seller,
        'products': page_obj,
        'total_products': total_products,
        'shipping_methods': seller.shipping_methods.filter(is_active=True).order_by('cost', 'id'),
        'shop_reviews': (
            seller.reviews
            .filter(is_visible=True)
            .exclude(comment='')
            .select_related('user')[:6]
        ),
        'q': q,
        'sort': sort,
    })


# --------------------------------------------------
# سفارش‌های فروشنده
# --------------------------------------------------

def _paid_seller_orders(seller):
    """فروشنده فقط سفارش‌های پرداخت‌شده را می‌بیند (طبق داکیومنت)."""
    return SellerOrder.objects.filter(
        seller=seller,
        order__payment_status=Order.PaymentStatus.PAID,
    )


@seller_required
def seller_orders(request):
    current = request.GET.get('status', '')

    orders = (
        _paid_seller_orders(request.seller)
        .select_related('order', 'order__user')
        .annotate(items_count=Count('items'))
        .order_by('-order__paid_at', '-id')
    )

    statuses = order_stages.filter_statuses(current)

    if statuses:
        orders = orders.filter(status__in=statuses)
    else:
        current = ''

    page_obj = Paginator(orders, 15).get_page(request.GET.get('page'))

    for seller_order in page_obj:
        seller_order.stage_bars = order_stages.progress_bars(seller_order.status)

    counts = {
        row['status']: row['total']
        for row in (
            _paid_seller_orders(request.seller)
            .order_by()
            .values('status')
            .annotate(total=Count('id'))
        )
    }

    return render(request, 'sellers/orders.html', {
        'seller': request.seller,
        'orders': page_obj,
        'stage_tabs': order_stages.stage_tabs(counts, current),
        'all_count': sum(counts.values()),
        'all_active': not current,
        'status_key': current,
        'new_orders_count': counts.get(SellerOrder.Status.PENDING, 0),
    })


@seller_required
def seller_order_detail(request, pk):
    seller_order = get_object_or_404(
        _paid_seller_orders(request.seller)
        .select_related('order', 'order__user', 'shipping_method')
        .prefetch_related(
            Prefetch('items', queryset=OrderItem.objects.order_by('id')),
            Prefetch(
                'status_history',
                queryset=(
                    SellerOrderStatusHistory.objects
                    .select_related('changed_by')
                    .order_by('created_at', 'id')
                ),
            ),
        ),
        pk=pk,
    )

    actions = [
        (status, ACTION_LABELS[status])
        for status in allowed_transitions(seller_order, SELLER)
    ]

    return render(request, 'sellers/order_detail.html', {
        'seller': request.seller,
        'seller_order': seller_order,
        'order': seller_order.order,
        'actions': actions,
        'steps': order_stages.build_steps(seller_order, seller_order.status_history.all()),
        'items_total': seller_order.items_subtotal,
        'disputes': seller_order.disputes.all(),
        'refunds': seller_order.refunds.all(),
    })


@seller_required
@require_POST
def seller_order_transition(request, pk):
    to_status = request.POST.get('to_status', '')

    try:
        change_seller_order_status(
            seller_order_id=pk,
            to_status=to_status,
            actor=request.user,
            role=SELLER,
            note=request.POST.get('note', ''),
            tracking_code=request.POST.get('tracking_code', ''),
        )
    except SellerOrder.DoesNotExist:
        raise Http404
    except ValidationError as error:
        messages.error(request, ' '.join(error.messages))
    else:
        label = SellerOrder.Status(to_status).label
        messages.success(request, f'وضعیت سفارش به «{label}» تغییر کرد.')

    return redirect('seller_order_detail', pk=pk)


# --------------------------------------------------
# اطلاعات فروشگاه، پذیرش سفارش و روش‌های ارسال
# --------------------------------------------------

def _render_profile(request, form=None, shop_form=None):
    seller = request.seller

    return render(request, 'sellers/profile.html', {
        'seller': seller,
        'methods': seller.shipping_methods.order_by('-is_active', 'id'),
        'has_active_method': seller.shipping_methods.filter(is_active=True).exists(),
        'form': form or ShippingMethodForm(seller=seller),
        'shop_form': shop_form or SellerShopForm(instance=seller),
        'open_orders_count': _paid_seller_orders(seller).filter(
            status__in=OPEN_SELLER_ORDER_STATUSES,
        ).count(),
    })


@seller_required
def seller_profile(request):
    return _render_profile(request)


@seller_required
@require_POST
def seller_shop_update(request):
    form = SellerShopForm(request.POST, instance=request.seller)

    if not form.is_valid():
        return _render_profile(request, shop_form=form)

    form.save()
    messages.success(request, 'اطلاعات فروشگاه ذخیره شد.')
    return redirect('seller_profile')


@seller_required
@require_POST
def seller_deactivate(request):
    """
    غیرفعال کردن حساب فروشندگی توسط خود فروشنده (طبق داکیومنت دسترسی پنل قطع
    می‌شود). تا وقتی سفارش باز دارد امکان‌پذیر نیست؛ فعال‌سازی دوباره با مدیر است.
    """

    if request.POST.get('confirm') != request.seller.shop_name:
        messages.error(
            request,
            'برای غیرفعال کردن حساب، نام فروشگاه را دقیقاً وارد کنید.',
        )
        return redirect('seller_profile')

    with transaction.atomic():
        seller = SellerProfile.objects.select_for_update().get(pk=request.seller.pk)

        has_open_orders = SellerOrder.objects.filter(
            seller=seller,
            status__in=OPEN_SELLER_ORDER_STATUSES,
        ).exists()

        if has_open_orders:
            messages.error(
                request,
                'تا وقتی سفارش باز (پرداخت‌نشده یا در حال انجام) دارید، '
                'نمی‌توانید حساب فروشندگی را غیرفعال کنید.',
            )
            return redirect('seller_profile')

        seller.status = SellerProfile.Status.DEACTIVATED
        seller.is_accepting_orders = False
        seller._changed_by = request.user
        seller.save(update_fields=['status', 'is_accepting_orders'])

    messages.success(
        request,
        'حساب فروشندگی شما غیرفعال شد. برای فعال‌سازی دوباره با پشتیبانی چارسو تماس بگیرید.',
    )
    return redirect('seller_status')


@seller_required
@require_POST
def seller_toggle_accepting(request):
    seller = request.seller
    turn_on = request.POST.get('accepting') == '1'

    if turn_on and not seller.shipping_methods.filter(is_active=True).exists():
        messages.error(
            request,
            'برای پذیرش سفارش، اول حداقل یک روش ارسال فعال تعریف کنید.',
        )
        return redirect('seller_profile')

    seller.is_accepting_orders = turn_on
    seller.save(update_fields=['is_accepting_orders'])

    messages.success(
        request,
        'فروشگاه شما سفارش می‌پذیرد.' if turn_on else 'پذیرش سفارش متوقف شد.',
    )
    return redirect('seller_profile')


@seller_required
@require_POST
def seller_shipping_create(request):
    form = ShippingMethodForm(request.POST, seller=request.seller)

    if not form.is_valid():
        return _render_profile(request, form=form)

    method = form.save(commit=False)
    method.seller = request.seller
    method.save()

    messages.success(request, f'روش ارسال «{method.name}» اضافه شد.')
    return redirect('seller_profile')


@seller_required
@require_POST
def seller_shipping_update(request, pk):
    method = get_object_or_404(ShippingMethod, pk=pk, seller=request.seller)
    form = ShippingMethodForm(request.POST, instance=method, seller=request.seller)

    if form.is_valid():
        form.save()
        messages.success(request, f'روش ارسال «{method.name}» ویرایش شد.')
    else:
        errors = ' '.join(
            str(error) for field_errors in form.errors.values() for error in field_errors
        )
        messages.error(request, errors)

    return redirect('seller_profile')


@seller_required
@require_POST
def seller_shipping_toggle(request, pk):
    seller = request.seller
    method = get_object_or_404(ShippingMethod, pk=pk, seller=seller)

    method.is_active = not method.is_active
    method.save(update_fields=['is_active', 'updated_at'])

    if method.is_active:
        messages.success(request, f'روش ارسال «{method.name}» فعال شد.')
        return redirect('seller_profile')

    messages.success(request, f'روش ارسال «{method.name}» غیرفعال شد.')

    # بدون روش ارسال فعال، مشتری نمی‌تواند سفارش ثبت کند.
    if (
        seller.is_accepting_orders
        and not seller.shipping_methods.filter(is_active=True).exists()
    ):
        seller.is_accepting_orders = False
        seller.save(update_fields=['is_accepting_orders'])
        messages.warning(
            request,
            'چون روش ارسال فعالی نمانده، پذیرش سفارش خاموش شد.',
        )

    return redirect('seller_profile')
