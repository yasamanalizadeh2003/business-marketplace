from django import forms
from django.contrib import admin
from .models import SellerProfile, SellerStatusHistory, ShippingMethod


class SellerProfileAdminForm(forms.ModelForm):

    class Meta:
        model = SellerProfile
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()

        status = cleaned.get('status')
        reason = (cleaned.get('rejection_reason') or '').strip()

        # طبق داکیومنت، رد درخواست فروشندگی بدون ذکر دلیل مجاز نیست.
        if status == SellerProfile.Status.REJECTED and not reason:
            self.add_error(
                'rejection_reason',
                'برای رد درخواست، دلیل آن را بنویسید.',
            )

        return cleaned


class SellerStatusHistoryInline(admin.TabularInline):
    model = SellerStatusHistory
    extra = 0
    can_delete = False
    fields = ('created_at', 'from_status', 'to_status', 'changed_by', 'reason')
    readonly_fields = fields
    verbose_name_plural = 'تاریخچه وضعیت'

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(SellerProfile)
class SellerProfileAdmin(admin.ModelAdmin):
    form = SellerProfileAdminForm
    inlines = [SellerStatusHistoryInline]
    actions = ['approve_sellers']

    list_display = (
        'shop_name',
        'user',
        'national_code',
        'contact_phone',
        'city',
        'status',
        'is_accepting_orders',
        'approved_at',
    )

    list_filter = (
        'status',
        'city__province',
        'is_accepting_orders',
        'accepts_custom_orders',
        'is_deleted',
    )

    search_fields = (
        'shop_name',
        'national_code',
        'contact_phone',
        'user__username',
        'user__first_name',
        'user__last_name',
    )

    readonly_fields = (
        'approved_at',
        'rating_avg',
        'rating_count',
    )

    fieldsets = (
        ('اطلاعات حساب کاربری', {
            'fields': ('user',)
        }),
        ('اطلاعات فروشگاه', {
            'fields': (
                'shop_name', 'slug', 'national_code',
                'description', 'city', 'address',
                'contact_phone', 'sample_photo',
            )
        }),
        ('وضعیت درخواست', {
            'fields': (
                'status', 'rejection_reason', 'approved_at',
            )
        }),
        ('تنظیمات فروشگاه', {
            'fields': (
                'is_accepting_orders', 'accepts_custom_orders',
            )
        }),
        ('امتیاز فروشگاه', {
            'fields': ('rating_avg', 'rating_count')
        }),
        ('حذف منطقی', {
            'fields': ('is_deleted', 'deleted_at')
        }),
    )

    ordering = ('-id',)
    list_per_page = 25

    def save_model(self, request, obj, form, change):
        # برای ثبت تغییردهنده در تاریخچه وضعیت
        obj._changed_by = request.user
        super().save_model(request, obj, form, change)

    @admin.action(description='تأیید فروشندگان انتخاب‌شده')
    def approve_sellers(self, request, queryset):
        count = 0

        # هر فروشنده جدا ذخیره می‌شود تا تاریخچه و اعلان ثبت شود.
        for seller in queryset.exclude(status=SellerProfile.Status.APPROVED):
            seller.status = SellerProfile.Status.APPROVED
            seller.rejection_reason = ''
            seller._changed_by = request.user
            seller.save()
            count += 1

        self.message_user(request, f'{count} فروشنده تأیید شد.')


@admin.register(SellerStatusHistory)
class SellerStatusHistoryAdmin(admin.ModelAdmin):
    list_display = ('seller', 'from_status', 'to_status', 'changed_by', 'created_at')
    list_filter = ('to_status',)
    search_fields = ('seller__shop_name',)
    list_select_related = ('seller', 'changed_by')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ShippingMethod)
class ShippingMethodAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'seller',
        'cost',
        'is_active',
        'created_at',
    )

    list_filter = ('is_active',)
    search_fields = ('name', 'seller__shop_name')
    list_select_related = ('seller',)
    ordering = ('seller', 'name')