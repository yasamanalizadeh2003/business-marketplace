
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import User


@admin.register(User)
class CustomUserAdmin(UserAdmin):

    model = User

    ordering = ('phone_number',)

    list_display = (
        'phone_number',
        'first_name',
        'last_name',
        'is_staff',
        'is_active',
    )

    list_display_links = ('phone_number',)

    search_fields = (
        'phone_number',
        'first_name',
        'last_name',
    )

    readonly_fields = ('last_login', 'date_joined')

    fieldsets = (
        ('اطلاعات ورود', {
            'fields': (
                'phone_number',
                'password',
            )
        }),
        ('اطلاعات شخصی', {
            'fields': (
                'first_name',
                'last_name',
            )
        }),
        ('دسترسی‌ها', {
            'fields': (
                'is_active',
                'is_staff',
                'is_superuser',
                'groups',
                'user_permissions',
            )
        }),
        ('تاریخ‌ها', {
            'fields': (
                'last_login',
                'date_joined',
            )
        }),
    )

    add_fieldsets = (
        ('ساخت حساب کاربری', {
            'classes': ('wide',),
            'fields': (
                'phone_number',
                'password1',
                'password2',
                'first_name',
                'last_name',
                'is_staff',
                'is_superuser',
                'is_active',
            ),
        }),
    )
