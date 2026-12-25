from django.contrib import admin
from .models import (
    Order,
    Payment,
    PaymentGatewayLog,
    SellerOrder,
    SellerOrderStatusHistory,
    OrderItem,
    InventoryReservation,
    ProductionReservation,
)


class SellerOrderInline(admin.TabularInline):
    model = SellerOrder
    extra = 0
    show_change_link = True
    fields = (
        'seller',
        'status',
        'total_price',
        'shipping_cost',
        'commission_amount',
    )
    readonly_fields = (
        'seller',
        'total_price',
        'shipping_cost',
        'commission_amount',
    )
    classes = ('collapse',)


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    show_change_link = True


class PaymentGatewayLogInline(admin.TabularInline):
    model = PaymentGatewayLog
    extra = 0
    can_delete = False
    fields = ('created_at', 'action', 'is_success', 'error', 'duration_ms')
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


class SellerOrderStatusHistoryInline(admin.TabularInline):
    model = SellerOrderStatusHistory
    extra = 0
    can_delete = False
    fields = ('created_at', 'from_status', 'to_status', 'changed_by', 'note')
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


class NeedsRefundFilter(admin.SimpleListFilter):
    """سفارش‌های فروشنده‌ای که پرداخت شده‌اند ولی رد شده‌اند و مبلغشان باید برگردد."""

    title = 'بازپرداخت'
    parameter_name = 'needs_refund'

    def lookups(self, request, model_admin):
        return [('yes', 'نیازمند بازپرداخت')]

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.filter(
                status=SellerOrder.Status.REJECTED,
                order__payment_status=Order.PaymentStatus.PAID,
            )
        return queryset


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'user',
        'status',
        'payment_status',
        'total_price',
        'payment_expires_at',
        'created_at',
    )
    list_filter = ('status', 'payment_status', 'created_at')
    search_fields = ('id', 'user__phone_number')
    readonly_fields = ('created_at', 'updated_at', 'paid_at')
    inlines = [SellerOrderInline]


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'order',
        'amount',
        'status',
        'gateway',
        'created_at',
        'verified_at',
    )
    list_filter = ('status', 'gateway', 'created_at')
    search_fields = ('gateway_token', 'gateway_reference', 'order__id')
    readonly_fields = ('created_at', 'updated_at', 'verified_at', 'card_pan')
    inlines = [PaymentGatewayLogInline]

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)

        # تأیید یا رد رسید سفارش و موجودی را هم تغییر می‌دهد؛ فقط از پنل مدیریت (مالی و تسویه)
        if obj is not None and obj.gateway == Payment.CARD_GATEWAY:
            return (*fields, 'status')

        return fields


@admin.register(SellerOrder)
class SellerOrderAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'order',
        'seller',
        'status',
        'total_price',
        'shipping_cost',
        'commission_amount',
        'created_at',
    )
    list_filter = ('status', NeedsRefundFilter, 'created_at')
    search_fields = ('shop_name', 'contact_phone', 'order__id')
    readonly_fields = ('created_at', 'updated_at', 'shipped_at')
    inlines = [OrderItemInline, SellerOrderStatusHistoryInline]


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'product_title',
        'variant_title',
        'seller_order',
        'supply_type',
        'quantity',
        'unit_price',
        'total_price',
    )
    list_filter = ('supply_type',)
    search_fields = ('product_title', 'variant_title')


@admin.register(InventoryReservation)
class InventoryReservationAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'order_item',
        'inventory',
        'quantity',
        'status',
        'expires_at',
        'created_at',
    )
    list_filter = ('status',)
    readonly_fields = ('created_at', 'consumed_at', 'released_at')


@admin.register(ProductionReservation)
class ProductionReservationAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'order_item',
        'production_capacity',
        'quantity',
        'status',
        'expires_at',
        'created_at',
    )
    list_filter = ('status',)
    readonly_fields = ('created_at', 'consumed_at', 'released_at')

@admin.register(PaymentGatewayLog)
class PaymentGatewayLogAdmin(admin.ModelAdmin):
    list_display = ('id', 'payment', 'action', 'is_success', 'duration_ms', 'created_at')
    list_filter = ('action', 'is_success', 'created_at')
    search_fields = ('payment__id', 'payment__gateway_token', 'error')
    readonly_fields = (
        'payment', 'action', 'endpoint', 'request_data', 'response_data',
        'is_success', 'error', 'duration_ms', 'created_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
