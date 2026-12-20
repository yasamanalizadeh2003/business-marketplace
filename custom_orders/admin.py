from django.contrib import admin
from django.utils.html import format_html

from custom_orders.models import CustomOrderImage, CustomOrderRequest, CustomOrderStatusHistory


class CustomOrderImageInline(admin.TabularInline):
    model = CustomOrderImage
    extra = 0
    can_delete = False
    fields = ('preview', 'created_at')
    readonly_fields = fields

    @admin.display(description='تصویر')
    def preview(self, obj):
        if not obj.pk:
            return '-'
        return format_html('<a href="{}" target="_blank">مشاهده تصویر</a>', obj.get_absolute_url())

    def has_add_permission(self, request, obj=None):
        return False


class CustomOrderStatusHistoryInline(admin.TabularInline):
    model = CustomOrderStatusHistory
    extra = 0
    can_delete = False
    fields = ('created_at', 'from_status', 'to_status', 'changed_by', 'note')
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(CustomOrderRequest)
class CustomOrderRequestAdmin(admin.ModelAdmin):
    list_display = (
        'id', 'product_title', 'buyer', 'seller', 'quantity',
        'requested_delivery_date', 'status', 'created_at',
    )
    list_filter = ('status', 'pricing_type')
    search_fields = (
        'product_title', 'seller__shop_name', 'buyer__phone_number',
        'buyer__first_name', 'buyer__last_name',
    )
    list_select_related = ('buyer', 'seller')
    inlines = [CustomOrderImageInline, CustomOrderStatusHistoryInline]
    readonly_fields = (
        'buyer', 'seller', 'product', 'variant', 'order', 'product_title', 'quantity',
        'requested_delivery_date', 'description', 'pricing_type', 'unit_price',
        'confirmed_delivery_date', 'seller_note', 'rejection_reason', 'status',
        'address_title', 'province_name', 'city_name', 'address_text', 'postal_code',
        'plaque', 'unit', 'shipping_method', 'shipping_method_name', 'shipping_cost',
        'seller_deadline', 'buyer_deadline', 'responded_at', 'created_at', 'updated_at',
    )
    ordering = ('-created_at',)

    # تغییر وضعیت فقط از مسیر سرویس‌ها (پنل فروشنده، خریدار و زمان‌بندی) انجام می‌شود.
    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
