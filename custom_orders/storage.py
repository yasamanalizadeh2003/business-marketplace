import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible


@deconstructible
class PrivateStorage(FileSystemStorage):
    """
    فایل‌هایی که نباید آدرس عمومی داشته باشند (مثل عکس‌های درخواست سفارش اختصاصی).
    در پوشه PRIVATE_MEDIA_ROOT ذخیره می‌شوند که هیچ آدرسی مستقیم به آن ندارد؛
    فقط از ویوی بررسی دسترسی (خریدار، فروشنده یا مدیر) نمایش داده می‌شوند.
    """

    def __init__(self):
        super().__init__()

    @property
    def base_location(self):
        return getattr(settings, 'PRIVATE_MEDIA_ROOT', os.path.join(settings.BASE_DIR, 'private_media'))

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    @property
    def base_url(self):
        return None

    def url(self, name):
        raise ValueError('فایل خصوصی آدرس عمومی ندارد.')
