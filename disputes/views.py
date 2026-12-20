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
    IN_PROGRESS_STATUSES,
    add_message,
    dispute_eligibility,
    open_dispute,
    refundable_amount,
    resolve_dispute,
    user_role,
    withdraw_dispute,
)
from orders.models import SellerOrder
from sellers.decorators import seller_required

DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


class OpenDisputeForm(forms.Form):
    reason = forms.ChoiceField(
        label='دلیل اعتراض',
        choices=Dispute.Reason.choices,
        error_messages={'required': 'دلیل اعتراض را انتخاب کنید.'},
    )
    description = forms.CharField(
        label='شرح اعتراض',
        min_length=10,
        max_length=2000,
        widget=forms.Textarea(attrs={'rows': 5}),
        error_messages={
            'required': 'شرح اعتراض را بنویسید.',
            'min_length': 'شرح اعتراض را کامل‌تر بنویسید (حداقل ۱۰ حرف).',
        },
    )
    image = forms.ImageField(label='تصویر مدرک (اختیاری)', required=False)


class MessageForm(forms.Form):
    message = forms.CharField(
        label='پیام',
        required=False,
        max_length=2000,
        widget=forms.Textarea(attrs={'rows': 3}),
    )
    image = forms.ImageField(label='تصویر (اختیاری)', required=False)


class ResolveForm(forms.Form):
    outcome = forms.ChoiceField(
        label='نتیجه',
        choices=[('buyer', 'به نفع خریدار'), ('seller', 'به نفع فروشنده')],
        error_messages={'required': 'نتیجه را انتخاب کنید.'},
    )
    resolution = forms.CharField(
        label='توضیح تصمیم',
        widget=forms.Textarea(attrs={'rows': 3}),
        error_messages={'required': 'نتیجه رسیدگی را بنویسید.'},
    )
    refund_amount = forms.CharField(label='مبلغ بازپرداخت (تومان)', required=False)
    cancel_order = forms.BooleanField(label='لغو سفارش (اگر هنوز تحویل نشده)', required=False)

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

    def clean(self):
        cleaned = super().clean()

        if cleaned.get('outcome') == 'seller' and cleaned.get('refund_amount'):
            self.add_error('refund_amount', 'در تصمیم به نفع فروشنده بازپرداخت ثبت نمی‌شود.')

        return cleaned


def _attach_errors(form, exc):
    if hasattr(exc, 'error_dict'):
        for field_name, errors in exc.message_dict.items():
            for message in errors:
                form.add_error(field_name if field_name in form.fields else None, message)
    else:
        for message in exc.messages:
            form.add_error(None, message)


# --------------------------------------------------
# خریدار
# --------------------------------------------------

@login_required
def my_disputes(request):
    disputes = (
        Dispute.objects
        .filter(user=request.user)
        .select_related('seller_order')
    )

    return render(request, 'disputes/list.html', {
        'disputes': Paginator(disputes, 20).get_page(request.GET.get('page')),
        'title': 'اعتراض‌های من',
        'subtitle': 'پیگیری اعتراض‌هایی که برای سفارش‌هایتان ثبت کرده‌اید',
    })


@login_required
def dispute_create(request, seller_order_id):
    seller_order = get_object_or_404(
        SellerOrder.objects.select_related('order'),
        pk=seller_order_id,
        order__user=request.user,
    )

    allowed, why = dispute_eligibility(seller_order, request.user)

    if not allowed:
        messages.error(request, why)
        return redirect('orders:order_detail', order_id=seller_order.order_id)

    form = OpenDisputeForm(request.POST or None, request.FILES or None)

    if request.method == 'POST' and form.is_valid():
        try:
            dispute = open_dispute(
                user=request.user,
                seller_order_id=seller_order.pk,
                reason=form.cleaned_data['reason'],
                description=form.cleaned_data['description'],
                image=form.cleaned_data.get('image'),
            )
        except ValidationError as exc:
            _attach_errors(form, exc)
        else:
            messages.success(request, 'اعتراض شما ثبت شد. فروشنده و پشتیبانی چارسو باخبر شدند.')
            return redirect(dispute.get_absolute_url())

    return render(request, 'disputes/open.html', {
        'seller_order': seller_order,
        'form': form,
        'not_delivered': seller_order.status in IN_PROGRESS_STATUSES,
    })


# --------------------------------------------------
# صفحه مشترک خریدار، فروشنده و مدیر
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
def dispute_detail(request, pk, message_form=None, resolve_form=None):
    dispute, role = _get_dispute_for(request, pk)
    seller_order = dispute.seller_order

    if resolve_form is None and role == 'staff':
        resolve_form = ResolveForm(initial={
            'refund_amount': refundable_amount(seller_order),
            'cancel_order': seller_order.status in IN_PROGRESS_STATUSES,
        })

    return render(request, 'disputes/detail.html', {
        'dispute': dispute,
        'role': role,
        'seller_order': seller_order,
        'thread': dispute.messages.select_related('sender'),
        'refunds': dispute.refunds.all(),
        'message_form': message_form or MessageForm(),
        'resolve_form': resolve_form,
        'can_cancel_order': seller_order.status in IN_PROGRESS_STATUSES,
        'refundable': refundable_amount(seller_order),
    })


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

    if role != 'buyer':
        raise Http404

    try:
        withdraw_dispute(dispute_id=pk, user=request.user)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    else:
        messages.success(request, 'اعتراض بسته شد.')

    return redirect('disputes:detail', pk=pk)


@staff_member_required
@require_POST
def dispute_resolve(request, pk):
    form = ResolveForm(request.POST)

    if form.is_valid():
        try:
            resolve_dispute(
                dispute_id=pk,
                staff=request.user,
                outcome=form.cleaned_data['outcome'],
                resolution=form.cleaned_data['resolution'],
                refund_amount=form.cleaned_data['refund_amount'],
                cancel_order=form.cleaned_data['cancel_order'],
            )
        except ValidationError as exc:
            _attach_errors(form, exc)
        else:
            messages.success(request, 'نتیجه رسیدگی ثبت و به خریدار و فروشنده اطلاع داده شد.')
            return redirect('disputes:detail', pk=pk)

    return dispute_detail(request, pk, resolve_form=form)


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


# --------------------------------------------------
# فهرست فروشنده و مدیر
# --------------------------------------------------

@seller_required
def seller_disputes(request):
    disputes = (
        Dispute.objects
        .filter(seller_order__seller=request.seller)
        .select_related('seller_order', 'user')
    )

    return render(request, 'disputes/seller_list.html', {
        'seller': request.seller,
        'disputes': Paginator(disputes, 20).get_page(request.GET.get('page')),
    })


@staff_member_required
def manage_disputes(request):
    status = request.GET.get('status', 'OPEN')
    disputes = Dispute.objects.select_related('seller_order', 'user')

    if status in Dispute.Status.values:
        disputes = disputes.filter(status=status)

    return render(request, 'disputes/list.html', {
        'disputes': Paginator(disputes, 30).get_page(request.GET.get('page')),
        'title': 'رسیدگی به اعتراض‌ها',
        'subtitle': 'اعتراض‌های خریداران؛ گفت‌وگو کنید و نتیجه را ثبت کنید',
        'staff_view': True,
        'status': status,
        'statuses': Dispute.Status.choices,
    })
