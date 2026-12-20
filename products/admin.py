
from django import forms
from django.contrib import admin
from django.db.models import Prefetch

from .models import (
    Category,
    Product,
    ProductStatusHistory,
    ProductImage,
    ProductAttribute,
    CategoryAttribute,
    AttributeOption,
    ProductVariant,
    Inventory,
    InventoryMovement,
    ProductAttributeValue,
    VariantAttributeValue,
    ProductionCapacity,
)


# --------------------------------------------------
# ویژگی‌های دسته‌بندی و گزینه‌ها
# --------------------------------------------------

class CategoryAttributeInline(admin.TabularInline):
    model = CategoryAttribute
    extra = 1
    fields = (
        'attribute',
        'is_variant',
        'is_required',
        'sort_order',
    )
    ordering = ('sort_order',)


class AttributeOptionInline(admin.TabularInline):
    model = AttributeOption
    extra = 1
    fields = (
        'value',
        'sort_order',
        'is_active',
    )
    ordering = ('sort_order',)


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
    inlines = [CategoryAttributeInline]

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


@admin.register(ProductAttribute)
class ProductAttributeAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'slug',
        'data_type',
        'is_active',
        'created_at',
    )
    list_filter = (
        'data_type',
        'is_active',
    )
    search_fields = (
        'name',
        'slug',
    )
    readonly_fields = (
        'slug',
        'created_at',
    )
    list_editable = ('is_active',)
    ordering = ('name',)


@admin.register(CategoryAttribute)
class CategoryAttributeAdmin(admin.ModelAdmin):
    list_display = (
        'category',
        'attribute',
        'is_variant',
        'is_required',
        'sort_order',
    )
    list_filter = (
        'category',
        'is_variant',
        'is_required',
    )
    search_fields = (
        'category__name',
        'attribute__name',
    )
    list_editable = (
        'is_variant',
        'is_required',
        'sort_order',
    )
    autocomplete_fields = (
        'category',
        'attribute',
    )
    inlines = [AttributeOptionInline]


@admin.register(AttributeOption)
class AttributeOptionAdmin(admin.ModelAdmin):
    list_display = (
        'value',
        'category_attribute',
        'sort_order',
        'is_active',
    )
    list_filter = (
        'is_active',
        'category_attribute__category',
    )
    search_fields = (
        'value',
        'category_attribute__attribute__name',
        'category_attribute__category__name',
    )
    autocomplete_fields = ('category_attribute',)


# --------------------------------------------------
# تصاویر محصول
# --------------------------------------------------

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


# --------------------------------------------------
# تنوع‌های محصول
# --------------------------------------------------

class ProductVariantInline(admin.TabularInline):
    model = ProductVariant
    extra = 1
    show_change_link = True
   
   
    fields = (
        'title',
        'sku',
        'unit',
        'has_stock',
        'stock_price',
        'accepts_preorders',
        'preorder_pricing_type',
        'preorder_price',
        'preparation_days',
        'daily_preorder_capacity',
        'is_default',
        'is_active',
        'is_deleted',
    )
   
    


# --------------------------------------------------
# ویژگی‌های توصیفی محصول
# --------------------------------------------------

class ProductAttributeValueInline(admin.TabularInline):
    model = ProductAttributeValue
    extra = 1

    fields = (
        'category_attribute',
        'value_text',
        'value_integer',
        'value_decimal',
        'value_boolean',
        'option',
    )

    autocomplete_fields = (
        'category_attribute',
        'option',
    )


# --------------------------------------------------
# مدیریت محصول
# --------------------------------------------------

class ProductAdminForm(forms.ModelForm):

    class Meta:
        model = Product
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()

        if (
            cleaned.get('status') == Product.Status.REJECTED
            and not (cleaned.get('rejection_reason') or '').strip()
        ):
            self.add_error(
                'rejection_reason',
                'برای رد محصول، دلیل آن را بنویسید تا فروشنده بتواند اصلاحش کند.',
            )

        return cleaned


class ProductStatusHistoryInline(admin.TabularInline):
    model = ProductStatusHistory
    extra = 0
    can_delete = False
    fields = ('created_at', 'from_status', 'to_status', 'changed_by', 'reason')
    readonly_fields = fields
    verbose_name_plural = 'تاریخچه وضعیت'

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    form = ProductAdminForm
    actions = ['approve_products']
    inlines = [
        ProductImageInline,
        ProductVariantInline,
        ProductAttributeValueInline,
        ProductStatusHistoryInline,
    ]

    list_display = (
        'title',
        'seller',
        'category',
        'default_price',
        'sale_methods',
        'available_quantity',
        'status',
        'is_deleted',
    )

    list_filter = (
        'status',
        'category',
        'is_deleted',
    )

    search_fields = (
        'title',
        'slug',
        'seller__shop_name',
        'category__name',
    )

    readonly_fields = (
        'slug',
        'rating_avg',
        'rating_count',
        'deleted_at',
    )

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

    ordering = ('-id',)
    list_per_page = 25
    list_select_related = ('seller', 'category')

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related(
            Prefetch(
                'variants',
                queryset=(
                    ProductVariant.objects
                    .filter(is_default=True, is_deleted=False)
                    .select_related('inventory')
                ),
                to_attr='admin_default_variants',
            )
        )

    def save_model(self, request, obj, form, change):
        # برای ثبت تغییردهنده در تاریخچه وضعیت
        obj._changed_by = request.user
        super().save_model(request, obj, form, change)

    @admin.action(description='تأیید محصولات انتخاب‌شده')
    def approve_products(self, request, queryset):
        count = 0

        # هر محصول جدا ذخیره می‌شود تا تاریخچه و اعلان ثبت شود.
        for product in queryset.select_related('seller__user').exclude(
            status=Product.Status.APPROVED,
        ):
            product.status = Product.Status.APPROVED
            product.rejection_reason = ''
            product._changed_by = request.user
            product.save(update_fields=['status', 'rejection_reason'])
            count += 1

        self.message_user(request, f'{count} محصول تأیید شد.')

    # قیمت و موجودی از تنوع پیش‌فرض خوانده می‌شود، نه از خود محصول.
    def _default_variant(self, obj):
        variants = getattr(obj, 'admin_default_variants', None)

        if variants is None:
            return (
                obj.variants
                .filter(is_default=True, is_deleted=False)
                .select_related('inventory')
                .first()
            )

        return variants[0] if variants else None

    @admin.display(description='قیمت (تومان)')
    def default_price(self, obj):
        variant = self._default_variant(obj)

        if variant is None:
            return '—'

        if variant.has_stock and variant.stock_price:
            return f'{variant.stock_price:,}'

        if variant.accepts_preorders:
            if variant.preorder_price:
                return f'{variant.preorder_price:,}'
            return 'توافقی'

        return '—'

    @admin.display(description='روش فروش')
    def sale_methods(self, obj):
        variant = self._default_variant(obj)

        if variant is None:
            return '—'

        methods = []

        if variant.has_stock:
            methods.append('آماده')

        if variant.accepts_preorders:
            methods.append('پیش‌سفارش')

        return '، '.join(methods) or '—'

    @admin.display(description='موجودی قابل فروش')
    def available_quantity(self, obj):
        variant = self._default_variant(obj)

        if variant is None or not variant.has_stock:
            return '—'

        try:
            return variant.inventory.available_quantity
        except Inventory.DoesNotExist:
            return 0


# --------------------------------------------------
# مدیریت مستقیم تنوع محصول
# --------------------------------------------------

class VariantAttributeValueInline(admin.TabularInline):
    model = VariantAttributeValue
    extra = 0

    fields = (
        'category_attribute',
        'value_text',
        'value_integer',
        'value_decimal',
        'value_boolean',
        'option',
    )

    autocomplete_fields = (
        'category_attribute',
        'option',
    )


class InventoryInline(admin.StackedInline):
    model = Inventory
    extra = 0
    can_delete = False
    max_num = 1

    fields = (
        'stock_quantity',
        'reserved_quantity',
        'available_quantity',
        'updated_at',
    )

    readonly_fields = (
        'stock_quantity',
        'reserved_quantity',
        'available_quantity',
        'updated_at',
    )

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(ProductVariant)
class ProductVariantAdmin(admin.ModelAdmin):
    list_display = (
        'title',
        'product',
        'sku',
        'unit',
        'has_stock',
        'stock_price',
        'accepts_preorders',
        'is_default',
        'is_active',
        'is_deleted',
    )

    list_filter = (
        'unit',
        'has_stock',
        'accepts_preorders',
        'is_default',
        'is_active',
        'is_deleted',
    )

    search_fields = (
        'title',
        'sku',
        'product__title',
    )

    readonly_fields = ('created_at',)

    autocomplete_fields = ('product',)

    inlines = [
        InventoryInline,
        VariantAttributeValueInline,
    ]

    ordering = ('product', 'id')
    list_per_page = 25


# --------------------------------------------------
# انبار
# --------------------------------------------------

@admin.register(Inventory)
class InventoryAdmin(admin.ModelAdmin):
    list_display = (
        'variant',
        'stock_quantity',
        'reserved_quantity',
        'available_quantity',
        'updated_at',
    )

    search_fields = (
        'variant__title',
        'variant__sku',
        'variant__product__title',
    )

    readonly_fields = (
        'variant',
        'stock_quantity',
        'reserved_quantity',
        'updated_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# --------------------------------------------------
# تاریخچه تغییرات انبار
# --------------------------------------------------

@admin.register(InventoryMovement)
class InventoryMovementAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'inventory',
        'movement_type',
        'stock_delta',
        'reserved_delta',
        'stock_before',
        'stock_after',
        'reserved_before',
        'reserved_after',
        'created_by',
        'created_at',
    )

    list_filter = (
        'movement_type',
        'created_at',
    )

    search_fields = (
        'inventory__variant__product__title',
        'inventory__variant__title',
        'reason',
    )

    readonly_fields = (
        'inventory',
        'movement_type',
        'stock_delta',
        'reserved_delta',
        'stock_before',
        'stock_after',
        'reserved_before',
        'reserved_after',
        'reason',
        'created_by',
        'created_at',
    )

    ordering = ('-created_at',)
    list_per_page = 50

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# --------------------------------------------------
# ظرفیت تولید
# --------------------------------------------------

@admin.register(ProductionCapacity)
class ProductionCapacityAdmin(admin.ModelAdmin):
    list_display = (
        'variant',
        'date',
        'reserved_quantity',
        'available_quantity',
        'created_at',
        'updated_at',
    )

    list_filter = ('date',)

    search_fields = (
        'variant__title',
        'variant__product__title',
    )

    readonly_fields = (
        'variant',
        'date',
        'reserved_quantity',
        'available_quantity',
        'created_at',
        'updated_at',
    )

    ordering = ('date', 'variant')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# --------------------------------------------------
# مقادیر ویژگی تنوع
# --------------------------------------------------

@admin.register(VariantAttributeValue)
class VariantAttributeValueAdmin(admin.ModelAdmin):
    list_display = (
        'variant',
        'category_attribute',
        'value_text',
        'value_integer',
        'value_decimal',
        'value_boolean',
        'option',
    )

    list_filter = (
        'category_attribute__category',
        'category_attribute__attribute',
    )

    search_fields = (
        'variant__product__title',
        'variant__title',
        'category_attribute__attribute__name',
    )

    autocomplete_fields = (
        'variant',
        'category_attribute',
        'option',
    )
