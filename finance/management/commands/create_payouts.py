from django.core.management.base import BaseCommand

from finance.services import create_due_payouts


class Command(BaseCommand):
    help = 'ساخت تسویه برای فروشندگانی که مانده قابل تسویه کافی و حساب بانکی تأییدشده دارند'

    def handle(self, *args, **options):
        payouts = create_due_payouts()

        for payout in payouts:
            self.stdout.write(f'تسویه #{payout.pk}: فروشگاه «{payout.seller.shop_name}» {payout.amount:,} تومان')

        self.stdout.write(self.style.SUCCESS(f'{len(payouts)} تسویه ساخته شد.'))
