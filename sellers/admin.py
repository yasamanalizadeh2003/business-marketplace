from django.contrib import admin
from .models import SellerProfile, ShippingMethod


@admin.register(SellerProfile)
class SellerProfileAdmin(admin.ModelAdmin):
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