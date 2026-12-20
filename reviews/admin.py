from django.contrib import admin

from reviews.models import ProductReview, SellerReview
from reviews.services import set_visibility


class ReviewAdminMixin:
    list_filter = ('is_visible', 'rating')
    readonly_fields = ('user', 'rating', 'comment', 'created_at', 'updated_at')
    actions = ['hide_reviews', 'show_reviews']
    ordering = ('-created_at',)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        # میانگین امتیاز بعد از تغییر نمایش دوباره حساب شود
        set_visibility(type(obj).objects.filter(pk=obj.pk), obj.is_visible)

    @admin.action(description='پنهان کردن نظرهای انتخاب‌شده')
    def hide_reviews(self, request, queryset):
        count = set_visibility(queryset, False)
        self.message_user(request, f'{count} نظر پنهان شد.')

    @admin.action(description='نمایش دوباره نظرهای انتخاب‌شده')
    def show_reviews(self, request, queryset):
        count = set_visibility(queryset, True)
        self.message_user(request, f'{count} نظر نمایش داده شد.')


@admin.register(ProductReview)
class ProductReviewAdmin(ReviewAdminMixin, admin.ModelAdmin):
    list_display = ('product', 'user', 'rating', 'is_visible', 'created_at')
    search_fields = ('product__title', 'comment', 'user__phone_number')
    list_select_related = ('product', 'user')
    fields = ('product', 'order_item', 'user', 'rating', 'comment', 'is_visible', 'created_at', 'updated_at')
    readonly_fields = ReviewAdminMixin.readonly_fields + ('product', 'order_item')


@admin.register(SellerReview)
class SellerReviewAdmin(ReviewAdminMixin, admin.ModelAdmin):
    list_display = ('seller', 'user', 'rating', 'is_visible', 'created_at')
    search_fields = ('seller__shop_name', 'comment', 'user__phone_number')
    list_select_related = ('seller', 'user')
    fields = ('seller', 'seller_order', 'user', 'rating', 'comment', 'is_visible', 'created_at', 'updated_at')
    readonly_fields = ReviewAdminMixin.readonly_fields + ('seller', 'seller_order')
