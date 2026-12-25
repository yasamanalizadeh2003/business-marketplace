import mimetypes

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.ajax_forms import ajax_errors, ajax_redirect, wants_ajax
from custom_orders.forms import AcceptRequestForm, CustomOrderRequestForm, RejectRequestForm
from custom_orders.models import CustomOrderImage, CustomOrderRequest
from custom_orders.services import (
    MAX_DESCRIPTION,
    MAX_IMAGES,
    MIN_DESCRIPTION,
    accept_request,
    cancel_request,
    custom_order_options,
    guide_rules,
    request_allowance,
    reject_request,
    submit_request,
)
from orders.payment_services import order_is_payable, with_review_flag
from products.models import Product
from sellers.decorators import seller_required

S = CustomOrderRequest.Status


# نمونه‌ی هر وضعیت برای نشان‌دادن همان برچسب‌های رنگی فهرست درخواست‌ها در راهنما
STATUS_SAMPLES = {code: {'status': code} for code in S.values}


def guide(request):
    """راهنمای سفارش اختصاصی برای همه (بدون نیاز به ورود)."""

    return render(request, 'custom_orders/guide.html', {
        'rules': guide_rules(),
        'badge': STATUS_SAMPLES,
    })


def _apply_service_error(form, exc):
    """خطای سرویس را به فیلد مربوط یا خطای کلی فرم وصل می‌کند."""

    if hasattr(exc, 'error_dict'):
        for field_name, errors in exc.message_dict.items():
            target = field_name if field_name in form.fields else None

            for message in errors:
                form.add_error(target, message)
    else:
        for message in exc.messages:
            form.add_error(None, message)


# --------------------------------------------------
# خریدار
# --------------------------------------------------

@login_required
def request_create(request, product_id):
    product = get_object_or_404(
        Product.objects.select_related('seller', 'category'),
        pk=product_id,
        is_deleted=False,
        status=Product.Status.APPROVED,
    )

    options = custom_order_options(product)

    if options is None:
        raise Http404

    form = None

    if options.available:
        form = CustomOrderRequestForm(
            request.POST or None,
            request.FILES or None,
            buyer=request.user,
            options=options,
            seller=product.seller,
        )

        if request.method == 'POST' and form.is_valid():
            try:
                request_obj = submit_request(
                    buyer=request.user,
                    product_id=product.pk,
                    quantity=form.cleaned_data['quantity'],
                    requested_delivery_date=form.cleaned_data['requested_delivery_date'],
                    description=form.cleaned_data['description'],
                    address_id=form.cleaned_data['address'].pk,
                    shipping_method_id=form.cleaned_data['shipping_method'].pk,
                    images=form.cleaned_data['images'],
                )
            except ValidationError as exc:
                _apply_service_error(form, exc)
            else:
                messages.success(
                    request,
                    'درخواست شما برای فروشنده فرستاده شد. نتیجه را از همین صفحه و اعلان‌ها دنبال کنید.',
                )

                if wants_ajax(request):
                    return ajax_redirect(request_obj.get_absolute_url())

                return redirect(request_obj.get_absolute_url())

        # فرستادن بدون بارگذاری دوباره: عکس‌های انتخاب‌شده با خطای فرم از بین نمی‌روند.
        if request.method == 'POST' and wants_ajax(request):
            return ajax_errors(form)

    selected_date = form['requested_delivery_date'].value() if form else None

    return render(request, 'custom_orders/request_form.html', {
        'product': product,
        'options': options,
        'allowance': request_allowance(request.user, product.seller),
        'form': form,
        'date_choices': options.date_choices(),
        'selected_date': selected_date,
        'min_description': MIN_DESCRIPTION,
        'max_description': MAX_DESCRIPTION,
        'max_images': MAX_IMAGES,
    })


@login_required
def my_requests(request):
    requests_qs = (
        with_review_flag(CustomOrderRequest.objects.all(), 'order_id')
        .filter(buyer=request.user)
        .select_related('seller')
    )

    page_obj = Paginator(requests_qs, 20).get_page(request.GET.get('page'))

    return render(request, 'custom_orders/my_requests.html', {
        'requests': page_obj,
    })


@login_required
def request_detail(request, pk):
    request_obj = get_object_or_404(
        with_review_flag(CustomOrderRequest.objects.all(), 'order_id').select_related('seller', 'order', 'product'),
        pk=pk,
        buyer=request.user,
    )

    return render(request, 'custom_orders/request_detail.html', {
        'req': request_obj,
        'images': request_obj.images.all(),
        'history': request_obj.status_history.select_related('changed_by'),
        'is_payable': bool(request_obj.order and order_is_payable(request_obj.order)),
        'can_cancel': request_obj.status in CustomOrderRequest.OPEN_STATUSES and not request_obj.in_review,
    })


@login_required
@require_POST
def request_cancel(request, pk):
    try:
        cancel_request(request_id=pk, buyer=request.user)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    else:
        messages.success(request, 'درخواست لغو شد.')

    return redirect('custom_orders:detail', pk=pk)


# --------------------------------------------------
# فروشنده
# --------------------------------------------------

SELLER_FILTERS = {
    'pending': ('در انتظار پاسخ', (S.PENDING,)),
    'accepted': ('منتظر پرداخت خریدار', (S.ACCEPTED,)),
    'converted': ('تبدیل‌شده به سفارش', (S.CONVERTED,)),
    'closed': ('بسته‌شده', (S.REJECTED, S.CANCELLED, S.EXPIRED)),
}


@seller_required
def seller_requests(request):
    current = request.GET.get('filter', 'pending')

    if current not in SELLER_FILTERS:
        current = 'pending'

    base = CustomOrderRequest.objects.filter(seller=request.seller)
    counts = {
        key: base.filter(status__in=statuses).count()
        for key, (_, statuses) in SELLER_FILTERS.items()
    }

    page_obj = Paginator(
        with_review_flag(base, 'order_id').filter(status__in=SELLER_FILTERS[current][1]).select_related('buyer', 'order'),
        20,
    ).get_page(request.GET.get('page'))

    return render(request, 'custom_orders/seller_requests.html', {
        'seller': request.seller,
        'requests': page_obj,
        'filters': [
            {'key': key, 'label': label, 'count': counts[key]}
            for key, (label, _) in SELLER_FILTERS.items()
        ],
        'current': current,
    })


def _seller_request(request, pk):
    return get_object_or_404(
        with_review_flag(CustomOrderRequest.objects.all(), 'order_id').select_related('buyer', 'order', 'product', 'variant'),
        pk=pk,
        seller=request.seller,
    )


def _render_seller_detail(request, request_obj, accept_form=None, reject_form=None):
    can_respond = (
        request_obj.status == S.PENDING
        and request_obj.seller_deadline > timezone.now()
    )

    seller_order = None

    if request_obj.order_id:
        seller_order = request_obj.order.seller_orders.filter(seller=request.seller).first()

    return render(request, 'custom_orders/seller_request_detail.html', {
        'seller': request.seller,
        'req': request_obj,
        'images': request_obj.images.all(),
        'history': request_obj.status_history.select_related('changed_by'),
        'can_respond': can_respond,
        'accept_form': accept_form or AcceptRequestForm(request_obj=request_obj),
        'reject_form': reject_form or RejectRequestForm(),
        'seller_order': seller_order,
    })


@seller_required
def seller_request_detail(request, pk):
    return _render_seller_detail(request, _seller_request(request, pk))


@seller_required
@require_POST
def seller_request_accept(request, pk):
    request_obj = _seller_request(request, pk)
    form = AcceptRequestForm(request.POST, request_obj=request_obj)

    if form.is_valid():
        try:
            accept_request(
                request_id=request_obj.pk,
                seller=request.seller,
                actor=request.user,
                confirmed_delivery_date=form.cleaned_data['confirmed_delivery_date'],
                unit_price=form.cleaned_data['unit_price'],
                seller_note=form.cleaned_data['seller_note'],
            )
        except ValidationError as exc:
            _apply_service_error(form, exc)
        else:
            messages.success(
                request,
                'درخواست پذیرفته شد و سفارش برای پرداخت خریدار ساخته شد. '
                'بعد از پرداخت، سفارش در بخش «سفارش‌ها» نمایش داده می‌شود.',
            )
            return redirect('custom_orders:seller_detail', pk=pk)

    request_obj.refresh_from_db()
    return _render_seller_detail(request, request_obj, accept_form=form)


@seller_required
@require_POST
def seller_request_reject(request, pk):
    request_obj = _seller_request(request, pk)
    form = RejectRequestForm(request.POST)

    if form.is_valid():
        try:
            reject_request(
                request_id=request_obj.pk,
                seller=request.seller,
                actor=request.user,
                reason=form.cleaned_data['reason'],
            )
        except ValidationError as exc:
            _apply_service_error(form, exc)
        else:
            messages.success(request, 'درخواست رد شد و به خریدار اطلاع داده شد.')
            return redirect('custom_orders:seller_detail', pk=pk)

    request_obj.refresh_from_db()
    return _render_seller_detail(request, request_obj, reject_form=form)


# --------------------------------------------------
# تصاویر خصوصی
# --------------------------------------------------

@login_required
def request_image(request, pk):
    """فقط خریدار، فروشنده همان درخواست یا مدیر تصویر را می‌بینند."""

    image = get_object_or_404(
        CustomOrderImage.objects.select_related('request__seller'),
        pk=pk,
    )
    request_obj = image.request
    user = request.user

    if not (
        user.is_staff
        or request_obj.buyer_id == user.pk
        or request_obj.seller.user_id == user.pk
    ):
        raise Http404

    try:
        handle = image.image.open('rb')
    except FileNotFoundError:
        raise Http404

    content_type = mimetypes.guess_type(image.image.name)[0] or 'application/octet-stream'
    response = FileResponse(handle, content_type=content_type)
    response['Cache-Control'] = 'private, max-age=3600'
    response['X-Content-Type-Options'] = 'nosniff'
    return response
