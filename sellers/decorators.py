from functools import wraps
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect

from .models import SellerProfile


def seller_required(view_func):
    @wraps(view_func)
    @login_required
    def wrapper(request, *args, **kwargs):
        seller = SellerProfile.objects.filter(
            user=request.user,
            is_deleted=False
        ).first()

        if not seller:
            return redirect('seller_signup')

        if seller.status != SellerProfile.Status.APPROVED:
            return redirect('seller_status')

        request.seller = seller
        return view_func(request, *args, **kwargs)

    return wrapper