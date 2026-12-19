
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_POST

from .models import CustomerProfile, CustomerAddress
from .forms import RegisterForm, LoginForm, CustomerAddressForm



def register_view(request):
    if request.user.is_authenticated:
        return redirect('home')

    if request.method == 'POST':
        form = RegisterForm(request.POST)

        if form.is_valid():
            with transaction.atomic():
                user = form.save()

                CustomerProfile.objects.get_or_create(
                    user=user
                )

            login(
                request,
                user,
                backend='users.backends.PhoneNumberBackend'
            )

            messages.success(
                request,
                'ثبت‌نام شما با موفقیت انجام شد.'
            )

            return redirect('home')

    else:
        form = RegisterForm()

    return render(request, 'users/register.html', {'form': form})


def login_view(request):

    if request.user.is_authenticated:
        return redirect('home')

    if request.method == 'POST':
        form = LoginForm(request.POST)

        if form.is_valid():
            phone_number = form.cleaned_data['phone_number']
            password = form.cleaned_data['password']

            user = authenticate(
                request,
                phone_number=phone_number,
                password=password
            )

            if user is not None:
                login(request, user)
                messages.success(request, 'با موفقیت وارد حساب خود شدید.')

                next_url = request.POST.get('next')
                if next_url:
                    from django.utils.http import url_has_allowed_host_and_scheme

                    if url_has_allowed_host_and_scheme(
                        next_url,
                        allowed_hosts={request.get_host()},
                        require_https=request.is_secure()
                    ):
                        return redirect(next_url)

                return redirect('home')

            else:
                form.add_error(None, 'شماره موبایل یا رمز عبور اشتباه است.')

    else:
        form = LoginForm()

    return render(request, 'users/login.html', {
        'form': form,
        'next': request.GET.get('next', '')
    })


@login_required
def logout_view(request):

    if request.method == 'POST':
        logout(request)
        messages.success(request, 'از حساب کاربری خود خارج شدید.')
        return redirect('home')

    return redirect('home')


@login_required
def address_list_view(request):
    profile, _ = CustomerProfile.objects.get_or_create(
        user=request.user
    )

    addresses = profile.addresses.filter(
        is_active=True
    ).select_related('city', 'city__province')

    return render(request, 'users/addresses.html', {
        'addresses': addresses,
    })


@login_required
def address_create_view(request):
    profile, _ = CustomerProfile.objects.get_or_create(
        user=request.user
    )

    if request.method == 'POST':
        form = CustomerAddressForm(request.POST)

        if form.is_valid():
            with transaction.atomic():
                address = form.save(commit=False)
                address.profile = profile

                if address.is_default:
                    profile.addresses.filter(
                        is_active=True,
                        is_default=True,
                    ).update(is_default=False)

                elif not profile.addresses.filter(
                    is_active=True,
                    is_default=True,
                ).exists():
                    address.is_default = True

                address.save()

            messages.success(request, 'آدرس با موفقیت ثبت شد.')
            return redirect('users:address_list')

    else:
        form = CustomerAddressForm()

    return render(request, 'users/address_form.html', {
        'form': form,
        'page_title': 'افزودن آدرس جدید',
    })



@login_required
def address_update_view(request, pk):
    profile, _ = CustomerProfile.objects.get_or_create(
        user=request.user
    )

    address = get_object_or_404(
        CustomerAddress,
        pk=pk,
        profile=profile,
        is_active=True,
    )

    if request.method == 'POST':
        form = CustomerAddressForm(request.POST, instance=address)

        if form.is_valid():
            with transaction.atomic():
                updated_address = form.save(commit=False)

                if updated_address.is_default:
                    profile.addresses.filter(
                        is_active=True,
                        is_default=True,
                    ).exclude(pk=address.pk).update(is_default=False)

                elif address.is_default:
                    next_address = profile.addresses.filter(
                        is_active=True
                    ).exclude(pk=address.pk).order_by('-id').first()

                    if next_address:
                        next_address.is_default = True
                        next_address.save(update_fields=['is_default', 'updated_at'])
                    else:
                        updated_address.is_default = True

                updated_address.save()

            messages.success(request, 'آدرس با موفقیت ویرایش شد.')
            return redirect('users:address_list')

    else:
        form = CustomerAddressForm(instance=address)

    return render(request, 'users/address_form.html', {
        'form': form,
        'page_title': 'ویرایش آدرس',
    })


@login_required
@require_POST
def address_deactivate_view(request, pk):
    profile, _ = CustomerProfile.objects.get_or_create(
        user=request.user
    )

    with transaction.atomic():
        address = get_object_or_404(
            CustomerAddress,
            pk=pk,
            profile=profile,
            is_active=True,
        )

        was_default = address.is_default

        address.is_active = False
        address.is_default = False
        address.save(update_fields=['is_active', 'is_default', 'updated_at'])

        if was_default:
            next_address = profile.addresses.filter(
                is_active=True
            ).order_by('-id').first()

            if next_address:
                next_address.is_default = True
                next_address.save(update_fields=['is_default', 'updated_at'])

    messages.success(request, 'آدرس غیرفعال شد.')
    return redirect('users:address_list')


