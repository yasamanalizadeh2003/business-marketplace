import logging

from django.contrib import messages
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver


logger = logging.getLogger(__name__)


@receiver(user_logged_in)
def merge_guest_cart_after_login(sender, request, user, **kwargs):
    from cart.services import merge_session_cart

    if request is None or not hasattr(request, 'session'):
        return

    try:
        skipped = merge_session_cart(request, user)
    except Exception:
        # ورود کاربر نباید به خاطر خطای ادغام سبد شکست بخورد.
        logger.exception('Merging guest cart for user #%s failed', user.pk)
        messages.warning(
            request,
            'انتقال سبد خرید مهمان انجام نشد. لطفاً اقلام را دوباره اضافه کنید.',
        )
        return

    if skipped:
        messages.warning(
            request,
            f'{skipped} قلم از سبد خرید به دلیل تغییر وضعیت یا موجودی '
            'محصول منتقل نشد.',
        )
