from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.utils.html import format_html

from disputes.models import Dispute, DisputeMessage, Refund
from disputes.services import cancel_refund, complete_refund


class DisputeMessageInline(admin.TabularInline):
    model = DisputeMessage
    extra = 0
    can_delete = False
    fields = ('created_at', 'sender', 'message')
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Dispute)
class DisputeAdmin(admin.ModelAdmin):
    """فقط مشاهده؛ پاسخ و بستن درخواست از صفحه‌ی پشتیبانی (لینک «باز کردن صفحه») انجام می‌شود."""

    list_display = ('id', 'subject', 'seller_order', 'user', 'from_seller', 'reason', 'status', 'answered', 'updated_at', 'open_page')
    list_filter = ('status', 'answered', 'from_seller', 'reason')
    search_fields = ('subject', 'description', 'user__phone_number', 'seller_order__shop_name')
    list_select_related = ('seller_order', 'user')
    inlines = [DisputeMessageInline]
    readonly_fields = (
        'user', 'from_seller', 'seller_order', 'subject', 'reason', 'description', 'status', 'answered', 'resolution',
        'resolved_by', 'resolved_at', 'created_at', 'updated_at', 'open_page',
    )

    @admin.display(description='صفحه')
    def open_page(self, obj):
        return format_html('<a href="{}">باز کردن صفحه</a>', obj.get_absolute_url())

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class RefundAdminForm(forms.ModelForm):

    class Meta:
        model = Refund
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()

        if cleaned.get('status') == Refund.Status.DONE and not (cleaned.get('reference') or '').strip():
            self.add_error('reference', 'برای ثبت «انجام شد»، کد پیگیری واریز را وارد کنید.')

        return cleaned


@admin.register(Refund)
class RefundAdmin(admin.ModelAdmin):
    """
    بازپرداخت را از پنل درگاه یا بانک انجام دهید، بعد اینجا وضعیت را «انجام شد»
    کنید و کد پیگیری را بنویسید تا به خریدار اطلاع داده شود.
    """

    form = RefundAdminForm
    list_display = ('id', 'amount', 'reason', 'status', 'payment', 'seller_order', 'created_at')
    list_filter = ('status', 'reason')
    search_fields = ('reference', 'payment__order__user__phone_number')
    list_select_related = ('payment', 'seller_order')
    fields = (
        'payment', 'seller_order', 'dispute', 'amount', 'reason', 'status',
        'reference', 'description', 'requested_by', 'completed_by', 'completed_at', 'created_at',
    )
    readonly_fields = (
        'payment', 'seller_order', 'dispute', 'amount', 'reason',
        'requested_by', 'completed_by', 'completed_at', 'created_at',
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)

        if obj and obj.status != Refund.Status.PENDING:
            return fields + ('status', 'reference', 'description')

        return fields

    def save_model(self, request, obj, form, change):
        try:
            if 'status' in form.changed_data and obj.status == Refund.Status.DONE:
                complete_refund(
                    refund_id=obj.pk,
                    by=request.user,
                    reference=obj.reference,
                    description=obj.description,
                )
                return

            if 'status' in form.changed_data and obj.status == Refund.Status.CANCELLED:
                cancel_refund(refund_id=obj.pk, by=request.user, description=obj.description)
                return
        except ValidationError as exc:
            self.message_user(request, ' '.join(exc.messages), level=messages.ERROR)
            return

        super().save_model(request, obj, form, change)
