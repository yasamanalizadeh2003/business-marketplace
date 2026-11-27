from django.utils.text import slugify
from django.utils.crypto import get_random_string


def generate_unique_slug(model, value, instance=None):
    base_slug = slugify(value, allow_unicode=True) or 'item'
    slug = base_slug

    queryset = model.objects.all()

    if instance and instance.pk:
        queryset = queryset.exclude(pk=instance.pk)

    while queryset.filter(slug=slug).exists():
        slug = f'{base_slug}-{get_random_string(5).lower()}'

    return slug