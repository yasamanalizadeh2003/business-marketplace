from django.utils import timezone


def sync_soft_delete_timestamp(instance, save_kwargs):
    """
    deleted_at را با is_deleted هماهنگ نگه می‌دارد.

    باید درست قبل از super().save() صدا زده شود. اگر save با update_fields
    صدا زده شده باشد، deleted_at هم به فیلدهای ذخیره‌شونده اضافه می‌شود.
    """
    changed = False

    if instance.is_deleted and instance.deleted_at is None:
        instance.deleted_at = timezone.now()
        changed = True
    elif not instance.is_deleted and instance.deleted_at is not None:
        instance.deleted_at = None
        changed = True

    update_fields = save_kwargs.get('update_fields')

    if changed and update_fields is not None:
        save_kwargs['update_fields'] = {*update_fields, 'deleted_at'}
