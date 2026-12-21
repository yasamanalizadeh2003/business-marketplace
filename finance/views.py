from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Sum
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from finance.forms import BankAccountForm
from finance.models import LedgerEntry, Payout, SellerBankAccount
from finance.services import (
    add_bank_account,
    deactivate_account,
    default_bank_account,
    holding_days,
    payout_min_amount,
    seller_balances,
    set_default_account,
)
from orders.models import SellerOrder
from sellers.decorators import seller_required


def _error_text(exc):
    return ' '.join(exc.messages)


def _render_finance(request, form=None, status=200):
    seller = request.seller
    entries = (
        LedgerEntry.objects
        .filter(seller=seller)
        .select_related('seller_order', 'payout', 'refund')
    )
    holding_orders = list(
        SellerOrder.objects
        .filter(seller=seller, settlement_status=SellerOrder.SettlementStatus.HOLDING)
        .annotate(credit=Sum('ledger_entries__credit'), debit=Sum('ledger_entries__debit'))
        .order_by('settlement_available_at', 'id')[:20]
    )

    for seller_order in holding_orders:
        seller_order.net_amount = (seller_order.credit or 0) - (seller_order.debit or 0)

    balances = seller_balances(seller)
    balances['debt'] = -balances['available'] if balances['available'] < 0 else 0

    # سهم فروشنده از سفارش‌هایی که در ۳۰ روز اخیر ارسال شده‌اند
    month_totals = LedgerEntry.objects.filter(
        seller=seller,
        seller_order__shipped_at__gte=timezone.now() - timedelta(days=30),
    ).aggregate(credit=Sum('credit'), debit=Sum('debit'))
    month_sales = (month_totals['credit'] or 0) - (month_totals['debit'] or 0)

    return render(request, 'finance/seller_finance.html', {
        'seller': seller,
        'balances': balances,
        'accounts': SellerBankAccount.objects.filter(seller=seller, is_active=True),
        'default_account': default_bank_account(seller),
        'payouts': Payout.objects.filter(seller=seller)[:10],
        'holding_orders': holding_orders,
        'entries': Paginator(entries, 20).get_page(request.GET.get('page')),
        'form': form or BankAccountForm(),
        'holding_days': holding_days(),
        'month_sales': month_sales,
        'payout_min_amount': payout_min_amount(),
    }, status=status)


@seller_required
def seller_finance(request):
    return _render_finance(request)


@require_POST
@seller_required
def bank_account_add(request):
    form = BankAccountForm(request.POST)

    if form.is_valid():
        try:
            add_bank_account(seller=request.seller, **form.cleaned_data)
        except ValidationError as exc:
            for field, errors in getattr(exc, 'message_dict', {'__all__': exc.messages}).items():
                form.add_error(field if field in form.fields else None, errors)
        else:
            messages.success(request, 'حساب بانکی ثبت شد و پس از بررسی تأیید می‌شود.')
            return redirect('finance:seller_finance')

    return _render_finance(request, form=form, status=400)


@require_POST
@seller_required
def bank_account_default(request, pk):
    try:
        set_default_account(seller=request.seller, account_id=pk)
    except SellerBankAccount.DoesNotExist:
        raise Http404
    except ValidationError as exc:
        messages.error(request, _error_text(exc))
    else:
        messages.success(request, 'حساب پیش‌فرض تسویه تغییر کرد.')

    return redirect('finance:seller_finance')


@require_POST
@seller_required
def bank_account_remove(request, pk):
    try:
        deactivate_account(seller=request.seller, account_id=pk)
    except SellerBankAccount.DoesNotExist:
        raise Http404
    except ValidationError as exc:
        messages.error(request, _error_text(exc))
    else:
        messages.success(request, 'حساب بانکی حذف شد.')

    return redirect('finance:seller_finance')
