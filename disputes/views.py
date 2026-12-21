"""
صفحه‌های پشتیبانی: درخواست خریدار (درباره‌ی یک سفارش یا موضوعی کلی)، درخواست
فروشنده، گفتگو و بستن درخواست. مدیر درخواست‌ها را در پنل مدیریت می‌بیند.
"""

import mimetypes

from django import forms
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from disputes.models import Dispute, DisputeMessage
from disputes.services import (
    BUYER_TOPICS,
    NOT_SHIPPED_STATUSES,
    ORDER_REASONS,
    SELLER_TOPICS,
    add_message,
    open_request,
    order_support_eligibility,
    reason_choices,
    refundable_amount,
    resolve_dispute,
    user_role,
    withdraw_dispute,
)
from orders.models import Order, SellerOrder
from sellers.decorators import seller_required
from sellers.models import SellerProfile

DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


class RequestForm(forms.Form):
    reason = forms.ChoiceField(
        label='موضوع',
        error_messages={'required': 'موضوع درخواست را انتخاب کنید.'},
    )
    subject = forms.CharField(
        label='عنوان کوتاه',
        max_length=150,
        error_messages={'required': 'یک عنوان کوتاه برای درخواست بنویسید.'},
    )
    description = forms.CharField(
        label='توضیح',
        min_length=10,
        max_length=2000,
        widget=forms.Textarea(attrs={'rows': 5}),
        error_messages={
            'required': 'مشکل یا سؤال خود را بنویسید.',
            'min_length': 'مشکل یا سؤال خود را کامل‌تر بنویسید (حداقل ۱۰ حرف).',
        },
    )
    image = forms.ImageField(label='تصویر (اختیاری)', required=False)

    def __init__(self, *args, reasons, with_subject=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['reason'].choices = reason_choices(reasons)

        if not with_subject:
            del self.fields['subject']


class MessageForm(forms.Form):
    message = forms.CharField(
        label='پیام',
        required=False,
        max_length=2000,
        widget=forms.Textarea(attrs={'rows': 3}),
    )
    image = forms.ImageField(label='تصویر (اختیاری)', required=False)


class CloseForm(forms.Form):
    resolution = forms.CharField(
        label='پاسخ پایانی',
        widget=forms.Textarea(attrs={'rows': 3}),
        error_messages={'required': 'پاسخ پایانی را بنویسید.'},
    )
    refund_amount = forms.CharField(label='مبلغ بازپرداخت (تومان)', required=False)
    cancel_order = forms.BooleanField(label='لغو سفارش (اگر هنوز ارسال نشده)', required=False)

    def clean_refund_amount(self):
        raw = (self.cleaned_data.get('refund_amount') or '').strip()
        raw = raw.replace(',', '').replace('٬', '').translate(DIGITS)

        if not raw:
            return 0

        try:
            value = int(raw)
        except ValueError:
            raise forms.ValidationError('مبلغ را به‌صورت عدد وارد کنید.')

        if value < 0:
            raise forms.ValidationError('مبلغ نمی‌تواند منفی باشد.')

        return value


def _attach_errors(form, exc):
    if hasattr(exc, 'error_dict'):
        for field_name, errors in exc.message_dict.items():
            for message in errors:
                form.add_error(field_name if field_name in form.fields else None, message)
    else:
        for message in exc.messages:
            form.add_error(None, message)


def _create_from_form(request, form, **extra):
    """فرم معتبر را به درخواست پشتیبانی تبدیل می‌کند؛ خطای سرویس روی فرم می‌نشیند."""

    try:
        return open_request(
            user=request.user,
            reason=form.cleaned_data['reason'],
            subject=form.cleaned_data.get('subject', ''),
            description=form.cleaned_data['description'],
            image=form.cleaned_data.get('image'),
            **extra,
        )
    except ValidationError as exc:
        _attach_errors(form, exc)
        return None


# --------------------------------------------------
# خریدار
# --------------------------------------------------

@login_required
def my_disputes(request):
    requests = (
        Dispute.objects
        .filter(user=request.user, from_seller=False)
        .select_related('seller_order')
    )

    return render(request, 'disputes/list.html', {
        'disputes': Paginator(requests, 20).get_page(request.GET.get('page')),
    })


def _orders_for_support(user):
    """سفارش‌های اخیر خریدار برای انتخاب در «مشکل در یک سفارش»."""

    seller_orders = list(
        SellerOrder.objects
        .filter(order__user=user)
        .exclude(order__payment_status=Order.PaymentStatus.UNPAID)
        .select_related('order')
        .order_by('-id')[:12]
    )

    for seller_order in seller_orders:
        seller_order.support_allowed, seller_order.support_why = order_support_eligibility(seller_order, user)
        seller_order.open_request = (
            seller_order.disputes.filter(status=Dispute.Status.OPEN).first()
        )

    return seller_orders


@login_required
def request_new(request):
    form = RequestForm(request.POST or None, request.FILES or None, reasons=BUYER_TOPICS)

    if request.method == 'POST' and form.is_valid():
        dispute = _create_from_form(request, form)

        if dispute:
            messages.success(request, 'درخواست شما ثبت شد. پشتیبانی چارسو پاسخ را همین‌جا می‌نویسد.')
            return redirect(dispute.get_absolute_url())

    return render(request, 'disputes/new.html', {
        'form': form,
        'orders': _orders_for_support(request.user),
    })


@login_required
def dispute_create(request, seller_order_id):
    """درخواست پشتیبانی خریدار درباره‌ی یکی از سفارش‌هایش."""

    seller_order = get_object_or_404(
        SellerOrder.objects.select_related('order'),
        pk=seller_order_id,
        order__user=request.user,
    )

    existing = seller_order.disputes.filter(status=Dispute.Status.OPEN).first()

    if existing:
        messages.info(request, 'برای این سفارش یک درخواست پشتیبانی باز دارید؛ در همین گفتگو بنویسید.')
        return redirect(existing.get_absolute_url())

    allowed, why = order_support_eligibility(seller_order, request.user)

    if not allowed:
        messages.error(request, why)
        return redirect('orders:order_detail', order_id=seller_order.order_id)

    form = RequestForm(
        request.POST or None,
        request.FILES or None,
        reasons=ORDER_REASONS,
        with_subject=False,
    )

    if request.method == 'POST' and form.is_valid():
        dispute = _create_from_form(request, form, seller_order_id=seller_order.pk)

        if dispute:
            messages.success(request, 'درخواست شما ثبت شد. پشتیبانی چارسو و فروشنده باخبر شدند.')
            return redirect(dispute.get_absolute_url())

    return render(request, 'disputes/open.html', {
        'seller_order': seller_order,
        'form': form,
        'not_shipped': seller_order.status in NOT_SHIPPED_STATUSES,
    })


# --------------------------------------------------
# فروشنده
# --------------------------------------------------

@seller_required
def seller_disputes(request):
    about_orders = (
        Dispute.objects
        .filter(seller_order__seller=request.seller)
        .select_related('seller_order', 'user')
    )
    mine = (
        Dispute.objects
        .filter(user=request.user, from_seller=True)
    )

    return render(request, 'disputes/seller_list.html', {
        'seller': request.seller,
        'mine': Paginator(mine, 20).get_page(request.GET.get('page')),
        'about_orders': about_orders[:30],
        'open_about_orders': about_orders.filter(status=Dispute.Status.OPEN).count(),
    })


@seller_required
def seller_request_new(request):
    form = RequestForm(request.POST or None, request.FILES or None, reasons=SELLER_TOPICS)

    if request.method == 'POST' and form.is_valid():
        dispute = _create_from_form(request, form, from_seller=True)

        if dispute:
            messages.success(request, 'درخواست شما ثبت شد. پشتیبانی چارسو پاسخ را همین‌جا می‌نویسد.')
            return redirect(dispute.get_absolute_url())

    return render(request, 'disputes/seller_new.html', {
        'seller': request.seller,
        'form': form,
    })


# --------------------------------------------------
# صفحه‌ی مشترک: خریدار، فروشنده و پشتیبانی
# --------------------------------------------------

def _get_dispute_for(request, pk):
    dispute = get_object_or_404(
        Dispute.objects.select_related(
            'user', 'seller_order__seller__user', 'seller_order__order', 'resolved_by',
        ),
        pk=pk,
    )

    role = user_role(dispute, request.user)

    if role is None:
        raise Http404

    return dispute, role


@login_required
def dispute_detail(request, pk, message_form=None, close_form=None):
    dispute, role = _get_dispute_for(request, pk)
    seller_order = dispute.seller_order
    can_cancel_order = bool(seller_order and seller_order.status in NOT_SHIPPED_STATUSES)

    if close_form is None and role == 'staff':
        close_form = CloseForm(initial={'cancel_order': False})

    # هر نقش صفحه را در پنل خودش می‌بیند؛ بدنه‌ی صفحه برای همه یکی است
    template = {
        'staff': 'staff_panel/dispute_detail.html',
        'buyer': 'disputes/buyer_detail.html',
    }.get(role, 'disputes/detail.html')

    context = {
        'dispute': dispute,
        'role': role,
        'seller_order': seller_order,
        'thread': dispute.messages.select_related('sender'),
        'refunds': dispute.refunds.all(),
        'message_form': message_form or MessageForm(),
        'close_form': close_form,
        'can_cancel_order': can_cancel_order,
        'refundable': refundable_amount(seller_order) if seller_order else 0,
        'can_close': role in ('buyer', 'seller_owner'),
    }

    if role in ('seller', 'seller_owner'):
        context['seller'] = SellerProfile.objects.filter(user=request.user, is_deleted=False).first()

    return render(request, template, context)


@login_required
@require_POST
def dispute_message(request, pk):
    _get_dispute_for(request, pk)
    form = MessageForm(request.POST, request.FILES)

    if form.is_valid():
        try:
            add_message(
                dispute_id=pk,
                sender=request.user,
                message=form.cleaned_data['message'],
                image=form.cleaned_data.get('image'),
            )
        except ValidationError as exc:
            _attach_errors(form, exc)
        else:
            return redirect('disputes:detail', pk=pk)

    return dispute_detail(request, pk, message_form=form)


@login_required
@require_POST
def dispute_withdraw(request, pk):
    dispute, role = _get_dispute_for(request, pk)

    if role not in ('buyer', 'seller_owner'):
        raise Http404

    try:
        withdraw_dispute(dispute_id=pk, user=request.user)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    else:
        messages.success(request, 'درخواست بسته شد.')

    return redirect('disputes:detail', pk=pk)


@staff_member_required
@require_POST
def dispute_resolve(request, pk):
    form = CloseForm(request.POST)

    if form.is_valid():
        try:
            resolve_dispute(
                dispute_id=pk,
                staff=request.user,
                resolution=form.cleaned_data['resolution'],
                refund_amount=form.cleaned_data['refund_amount'],
                cancel_order=form.cleaned_data['cancel_order'],
            )
        except ValidationError as exc:
            _attach_errors(form, exc)
        else:
            messages.success(request, 'درخواست بسته شد و پاسخ پایانی برای کاربر فرستاده شد.')
            return redirect('disputes:detail', pk=pk)

    return dispute_detail(request, pk, close_form=form)


@login_required
def dispute_image(request, pk):
    entry = get_object_or_404(
        DisputeMessage.objects.select_related('dispute__seller_order__seller'),
        pk=pk,
    )

    if not entry.image or user_role(entry.dispute, request.user) is None:
        raise Http404

    try:
        handle = entry.image.open('rb')
    except FileNotFoundError:
        raise Http404

    content_type = mimetypes.guess_type(entry.image.name)[0] or 'application/octet-stream'
    response = FileResponse(handle, content_type=content_type)
    response['Cache-Control'] = 'private, max-age=3600'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@staff_member_required
def manage_disputes(request):
    # فهرست مدیریتی درخواست‌ها در پنل مدیریت است
    return redirect('staff:disputes')
