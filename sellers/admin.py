from django.contrib import admin
from .models import SellerProfile


@admin.register(SellerProfile)
class SellerProfileAdmin(admin.ModelAdmin):

    # ستون‌های نمایش داده‌شده در لیست فروشندگان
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

    # فیلترهای کناری
    list_filter = (
        'status',
        'city__province',
        'is_accepting_orders',
        'accepts_custom_orders',
        'is_deleted',
    )

    # جست‌وجو
    search_fields = (
        'shop_name',
        'national_code',
        'contact_phone',
        'user__username',
        'user__first_name',
        'user__last_name',
    )

    # فیلدهایی که مدیر اجازه ویرایش مستقیم آن‌ها را ندارد
    readonly_fields = (
        'approved_at',
        'rating_avg',
        'rating_count',
    )

    # گروه‌بندی فیلدها در صفحه ویرایش
    fieldsets = (
        ('اطلاعات حساب کاربری', {
            'fields': ('user',)
        }),

        ('اطلاعات فروشگاه', {
            'fields': (
                'shop_name',
                'slug',
                'national_code',
                'description',
                'city',
                'address',
                'contact_phone',
                'sample_photo',
            )
        }),

        ('وضعیت درخواست', {
            'fields': (
                'status',
                'rejection_reason',
                'approved_at',
            )
        }),

        ('تنظیمات فروشگاه', {
            'fields': (
                'is_accepting_orders',
                'accepts_custom_orders',
            )
        }),

        ('امتیاز فروشگاه', {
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

    ordering = ('-id',)

    # تعداد فروشندگان در هر صفحه
    list_per_page = 25

