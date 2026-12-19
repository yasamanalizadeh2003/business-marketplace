from django.contrib import admin
from .models import (
    Order,
    Payment,
    SellerOrder,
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
    readonly_fields = ('created_at', 'updated_at', 'verified_at')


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
    list_filter = ('status', 'created_at')
    search_fields = ('shop_name', 'contact_phone', 'order__id')
    readonly_fields = ('created_at', 'updated_at')
    inlines = [OrderItemInline]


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