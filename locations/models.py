from django.db import models


class Province(models.Model):
    name = models.CharField(
        max_length=100,
        unique=True,
        verbose_name='نام استان'
    )

    slug = models.SlugField(
        max_length=120,
        unique=True,
        verbose_name='نامک',
        allow_unicode=True,
    )

    class Meta:
        verbose_name = 'استان'
        verbose_name_plural = 'استان‌ها'
        ordering = ['name']

    def __str__(self):
        return self.name


class City(models.Model):
    province = models.ForeignKey(
        Province,
        on_delete=models.PROTECT,
        related_name='cities',
        verbose_name='استان',
        
    )

    name = models.CharField(
        max_length=100,
        verbose_name='نام شهر'
    )

    slug = models.SlugField(
        max_length=120,
        verbose_name='نامک',
        allow_unicode=True,
    )

    class Meta:
        verbose_name = 'شهر'
        verbose_name_plural = 'شهرها'
        ordering = ['province', 'name']
        constraints = [
            models.UniqueConstraint(
                fields=['province', 'name'],
                name='unique_city_per_province'
            ),
            models.UniqueConstraint(
                fields=['province', 'slug'],
                name='unique_city_slug_per_province'
            ),
        ]

    def __str__(self):
        return f'{self.name} - {self.province.name}'
