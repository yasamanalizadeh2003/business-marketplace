from django.contrib import admin
from .models import Category,Product,ProductImage

@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):

    list_display = (
        'name',
        'parent',
        'slug',
        'sort_order',
        'is_active',
        'is_deleted',
    )

    list_filter = (
        'is_active',
        'is_deleted',
        'parent',
    )

    search_fields = (
        'name',
        'slug',
    )

    readonly_fields = (
        'slug',
        'deleted_at',
    )

    list_editable = (
        'sort_order',
        'is_active',
    )

    ordering = (
        'sort_order',
        'name',
    )

    list_per_page = 25

    fieldsets = (
        ('اطلاعات دسته‌بندی', {
            'fields': (
                'name',
                'slug',
                'parent',
            )
        }),
        ('تنظیمات نمایش', {
            'fields': (
                'sort_order',
                'is_active',
            )
        }),
        ('حذف منطقی', {
            'fields': (
                'is_deleted',
                'deleted_at',
            )
        }),
    )


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 1
    fields = (
        'image',
        'alt_text',
        'is_primary',
        'sort_order',
    )
    ordering = ('sort_order',)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    inlines = [ProductImageInline]
    # ستون‌های فهرست محصولات
    list_display = (
        'title',
        'seller',
        'category',
        'pricing_type',
        'price',
        'available_stock',
        'ready',
        'status',
        'is_deleted',
    )

    # فیلترها
    list_filter = (
        'status',
        'pricing_type',
        'category',
        'made_to_order',
        'is_deleted',
    )

    # جست‌وجو
    search_fields = (
        'title',
        'slug',
        'seller__shop_name',
        'category__name',
    )

    # فیلدهای فقط خواندنی
    readonly_fields = (
        'slug',
        'reserved_quantity',
        'available_stock',
        'ready',
        'rating_avg',
        'rating_count',
        'deleted_at',
    )

    # گروه‌بندی فیلدها در فرم
    fieldsets = (

        ('اطلاعات اصلی محصول', {
            'fields': (
                'seller',
                'category',
                'title',
                'slug',
                'description',
            )
        }),

        ('قیمت‌گذاری', {
            'fields': (
                'pricing_type',
                'price',
                'unit',
            )
        }),

        ('تولید و موجودی', {
            'fields': (
                'made_to_order',
                'preparation_days',
                'daily_capacity',
                'stock',
                'reserved_quantity',
                'available_stock',
                'ready',
            )
        }),

        ('محدودیت سفارش', {
            'fields': (
                'min_order_qty',
                'max_order_qty',
            )
        }),

        ('بسته‌بندی سوغاتی', {
            'fields': (
                'supports_gift_packaging',
                'gift_packaging_fee',
            )
        }),

        ('وضعیت تأیید', {
            'fields': (
                'status',
                'rejection_reason',
            )
        }),

        ('امتیاز محصول', {
            'fields': (
                'rating_avg',
                'rating_count',
            )
        }),

        ('حذف منطقی', {
            'fields': (
                'is_deleted',
                'deleted_at',
            )
        }),
    )

    # تنظیمات نمایش
    ordering = ('-id',)
    list_per_page = 25
    list_select_related = ('seller', 'category')
