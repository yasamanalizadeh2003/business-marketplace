from django.core.management.base import BaseCommand

from orders.services import release_expired_orders


class Command(BaseCommand):
    help = 'انقضای سفارش‌های پرداخت‌نشده و آزادسازی رزروها'

    def handle(self, *args, **options):
        count = release_expired_orders()

        self.stdout.write(
            self.style.SUCCESS(
                f'{count} سفارش منقضی شد و رزروهای آن آزاد شدند.'
            )
        )