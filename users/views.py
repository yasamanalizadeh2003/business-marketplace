
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib import messages
from django.contrib.auth.decorators import login_required

from .forms import RegisterForm, LoginForm


def register_view(request):

    if request.user.is_authenticated:
        return redirect('home')

    if request.method == 'POST':
        form = RegisterForm(request.POST)

        if form.is_valid():
            user = form.save()
            login(request, user,backend='django.contrib.auth.backends.ModelBackend')
            messages.success(request, 'ثبت‌نام شما با موفقیت انجام شد.')
            return redirect('home')

    else:
        form = RegisterForm()

    return render(request, 'users/register.html', {
        'form': form
    })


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
