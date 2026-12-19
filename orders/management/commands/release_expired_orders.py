from django.core.management.base import BaseCommand, CommandError

from orders.services import release_expired_orders


class Command(BaseCommand):
    help = 'انقضای سفارش‌های پرداخت‌نشده و آزادسازی رزروها'

    def handle(self, *args, **options):
        result = release_expired_orders()

        self.stdout.write(
            self.style.SUCCESS(
                f'{result.released} سفارش منقضی شد و رزروهای آن آزاد شدند.'
            )
        )

        if result.failed:
            for order_id, message in result.failed:
                self.stderr.write(f'سفارش #{order_id}: {message}')

            # کد خروج غیرصفر تا Task Scheduler خطا را نشان دهد.
            raise CommandError(
                f'انقضای {len(result.failed)} سفارش انجام نشد؛ جزئیات بالا را ببینید.'
            )
