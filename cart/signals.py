
from django.contrib import messages
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from django.core.exceptions import ValidationError


@receiver(user_logged_in)
def merge_guest_cart_after_login(sender, request, user, **kwargs):
    from cart.services import merge_session_cart

    try:
        merge_session_cart(request, user)
    except (ValidationError, ValueError, KeyError, TypeError):
        messages.warning(
            request,
            'برخی اقلام سبد خرید به دلیل تغییر وضعیت محصول منتقل نشدند.',
        )
