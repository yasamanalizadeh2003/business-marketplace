from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.urls import path
from django.utils.html import format_html

from finance.models import LedgerEntry, Payout, SellerBankAccount
from finance.services import (
    cancel_payout,
    create_due_payouts,
    mark_payout_paid,
    reject_bank_account,
    verify_bank_account,
)


class SellerBankAccountAdminForm(forms.ModelForm):

    class Meta:
        model = SellerBankAccount
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()

        if (
            cleaned.get('status') == SellerBankAccount.Status.REJECTED
            and not (cleaned.get('rejection_reason') or '').strip()
        ):
            self.add_error('rejection_reason', 'برای رد حساب، دلیل آن را بنویسید.')

        return cleaned


@admin.register(SellerBankAccount)
class SellerBankAccountAdmin(admin.ModelAdmin):
    """
    قبل از تأیید، نام صاحب حساب را با استعلام شبا (از اینترنت‌بانک یا سامانه بانک)
    مقایسه کنید. فروشنده با هر تغییر وضعیت اعلان می‌گیرد.
    """

    form = SellerBankAccountAdminForm
    list_display = ('seller', 'owner_name', 'iban', 'bank_name', 'status', 'is_default', 'is_active', 'created_at')
    list_filter = ('status', 'is_active', 'is_default')
    search_fields = ('iban', 'owner_name', 'seller__shop_name', 'seller__user__phone_number')
    list_select_related = ('seller',)
    actions = ['verify_accounts']
    fields = ('seller', 'iban', 'owner_name', 'bank_name', 'status', 'rejection_reason', 'is_default', 'is_active', 'created_at')
    readonly_fields = ('seller', 'iban', 'owner_name', 'bank_name', 'is_default', 'is_active', 'created_at')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description='تأیید حساب‌های انتخاب‌شده')
    def verify_accounts(self, request, queryset):
        count = 0

        for account in queryset.filter(is_active=True).exclude(status=SellerBankAccount.Status.VERIFIED):
            verify_bank_account(account_id=account.pk, by=request.user)
            count += 1

        self.message_user(request, f'{count} حساب تأیید شد.', level=messages.SUCCESS)

    def save_model(self, request, obj, form, change):
        if 'status' not in form.changed_data:
            super().save_model(request, obj, form, change)
            return

        try:
            if obj.status == SellerBankAccount.Status.VERIFIED:
                verify_bank_account(account_id=obj.pk, by=request.user)
            elif obj.status == SellerBankAccount.Status.REJECTED:
                reject_bank_account(account_id=obj.pk, by=request.user, reason=obj.rejection_reason)
            else:
                super().save_model(request, obj, form, change)
        except ValidationError as exc:
            self.message_user(request, ' '.join(exc.messages), level=messages.ERROR)


@admin.register(LedgerEntry)
class LedgerEntryAdmin(admin.ModelAdmin):
    """دفتر حساب فقط خواندنی است؛ هر اصلاح با ردیف برگشتی و از طریق بازپرداخت یا تسویه ثبت می‌شود."""

    list_display = ('created_at', 'seller', 'entry_type', 'credit', 'debit', 'description', 'seller_order')
    list_filter = ('entry_type',)
    search_fields = ('description', 'seller__shop_name', 'idempotency_key')
    list_select_related = ('seller', 'seller_order')
    date_hierarchy = 'created_at'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class PayoutAdminForm(forms.ModelForm):

    class Meta:
        model = Payout
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()

        if cleaned.get('status') == Payout.Status.PAID and not (cleaned.get('reference') or '').strip():
            self.add_error('reference', 'برای ثبت «واریز شد»، کد پیگیری واریز را وارد کنید.')

        return cleaned


@admin.register(Payout)
class PayoutAdmin(admin.ModelAdmin):
    """
    مبلغ را به شبای نوشته‌شده واریز کنید (مثلاً با پایا یا ساتنا)، بعد وضعیت را
    «واریز شد» کنید و کد پیگیری را بنویسید. اگر واریز ممکن نشد، «لغو» کنید تا
    مبلغ به مانده فروشنده برگردد.
    """

    form = PayoutAdminForm
    change_list_template = 'admin/finance/payout/change_list.html'
    list_display = ('id', 'seller', 'amount', 'iban', 'owner_name', 'status', 'reference', 'created_at', 'paid_at')
    list_filter = ('status',)
    search_fields = ('reference', 'iban', 'seller__shop_name')
    list_select_related = ('seller',)
    fields = (
        'seller', 'amount', 'iban', 'owner_name', 'status', 'reference', 'note',
        'orders_list', 'created_by', 'created_at', 'paid_at',
    )
    readonly_fields = ('seller', 'amount', 'iban', 'owner_name', 'orders_list', 'created_by', 'created_at', 'paid_at')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)

        if obj and obj.status != Payout.Status.PENDING:
            return fields + ('status', 'reference')

        return fields

    @admin.display(description='سفارش‌ها')
    def orders_list(self, obj):
        orders = obj.seller_orders.all() if obj.pk else []
        return format_html(
            '{}',
            '، '.join(f'#{o.order_id}' for o in orders) or '—',
        )

    def get_urls(self):
        return [
            path(
                'create-due/',
                self.admin_site.admin_view(self.create_due_view),
                name='finance_payout_create_due',
            ),
        ] + super().get_urls()

    def create_due_view(self, request):
        if request.method != 'POST' or not self.has_change_permission(request):
            return redirect('admin:finance_payout_changelist')

        payouts = create_due_payouts(created_by=request.user)

        if payouts:
            self.message_user(request, f'{len(payouts)} تسویه ساخته شد.', level=messages.SUCCESS)
        else:
            self.message_user(request, 'فروشنده‌ای با مانده کافی و حساب تأییدشده نبود.', level=messages.INFO)

        return redirect('admin:finance_payout_changelist')

    def save_model(self, request, obj, form, change):
        try:
            if 'status' in form.changed_data and obj.status == Payout.Status.PAID:
                mark_payout_paid(payout_id=obj.pk, by=request.user, reference=obj.reference, note=obj.note)
                return

            if 'status' in form.changed_data and obj.status == Payout.Status.CANCELLED:
                cancel_payout(payout_id=obj.pk, by=request.user, note=obj.note)
                return
        except ValidationError as exc:
            self.message_user(request, ' '.join(exc.messages), level=messages.ERROR)
            return

        super().save_model(request, obj, form, change)
