"""
قبل از حذف فیلدهای قدیمی قیمت و موجودی از Product، برای هر محصولی که
تنوع پیش‌فرض ندارد یک تنوع پیش‌فرض ساخته می‌شود تا اطلاعات قدیمی از بین نرود.

اگر همه محصولات از قبل تنوع پیش‌فرض داشته باشند، این مایگریشن کاری انجام نمی‌دهد.
"""

from django.db import migrations


def backfill_default_variants(apps, schema_editor):
    Product = apps.get_model('products', 'Product')
    ProductVariant = apps.get_model('products', 'ProductVariant')
    Inventory = apps.get_model('products', 'Inventory')
    InventoryMovement = apps.get_model('products', 'InventoryMovement')

    for product in Product.objects.all().iterator():
        variants = ProductVariant.objects.filter(product=product)

        # هر تنوع پیش‌فرضی (حتی حذف‌شده) قید یکتایی را اشغال کرده است؛ دست نمی‌زنیم.
        if variants.filter(is_default=True).exists():
            continue

        existing = variants.filter(is_deleted=False).order_by('id').first()

        if existing is not None:
            existing.is_default = True
            existing.save(update_fields=['is_default'])
            continue

        has_fixed_price = (
            product.pricing_type == 'FIXED'
            and product.price is not None
            and product.price > 0
        )

        # بدون قیمت ثابت، تنوعی بدون روش فروش ساخته می‌شود تا فروشنده
        # با ویرایش محصول اطلاعات فروش را کامل کند.
        variant = ProductVariant.objects.create(
            product=product,
            unit=product.unit or 'PIECE',
            has_stock=has_fixed_price,
            stock_price=product.price if has_fixed_price else None,
            accepts_preorders=False,
            is_default=True,
            is_active=True,
            is_deleted=False,
        )

        if not has_fixed_price:
            continue

        stock = product.stock or 0

        inventory = Inventory.objects.create(
            variant=variant,
            stock_quantity=stock,
            reserved_quantity=0,
        )

        if stock > 0:
            InventoryMovement.objects.create(
                inventory=inventory,
                movement_type='INCOMING',
                stock_delta=stock,
                reserved_delta=0,
                stock_before=0,
                stock_after=stock,
                reserved_before=0,
                reserved_after=0,
                reason='انتقال موجودی از فیلدهای قدیمی محصول',
            )


class Migration(migrations.Migration):

    dependencies = [
        ('products', '0015_alter_productioncapacity_date'),
    ]

    operations = [
        migrations.RunPython(
            backfill_default_variants,
            migrations.RunPython.noop,
        ),
    ]
