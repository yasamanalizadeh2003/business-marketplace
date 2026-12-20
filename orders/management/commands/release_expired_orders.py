from django.core.management.base import BaseCommand, CommandError

from custom_orders.services import expire_pending_requests
from finance.services import auto_complete_shipped_orders, release_holdings
from orders.services import release_expired_orders


class Command(BaseCommand):
    help = (
        'انقضای سفارش‌های پرداخت‌نشده و آزادسازی رزروها، '
        'و انقضای درخواست‌های اختصاصی بی‌پاسخ'
    )

    def handle(self, *args, **options):
        result = release_expired_orders()

        self.stdout.write(
            self.style.SUCCESS(
                f'{result.released} سفارش منقضی شد و رزروهای آن آزاد شدند.'
            )
        )

        expired_requests = expire_pending_requests()

        self.stdout.write(
            self.style.SUCCESS(
                f'{expired_requests} درخواست اختصاصی بی‌پاسخ منقضی شد.'
            )
        )

        completed = auto_complete_shipped_orders()
        released = release_holdings()

        self.stdout.write(
            self.style.SUCCESS(
                f'{completed} سفارش ارسال‌شده خودکار تحویل‌شده ثبت شد؛ '
                f'{released} سفارش قابل تسویه شد.'
            )
        )

        if result.failed:
            for order_id, message in result.failed:
                self.stderr.write(f'سفارش #{order_id}: {message}')

            # کد خروج غیرصفر تا Task Scheduler خطا را نشان دهد.
            raise CommandError(
                f'انقضای {len(result.failed)} سفارش انجام نشد؛ جزئیات بالا را ببینید.'
            )
