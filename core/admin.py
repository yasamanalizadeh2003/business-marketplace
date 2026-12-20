
from django.contrib import admin
from .models import Notification, PlatformSetting


@admin.register(PlatformSetting)
class PlatformSettingAdmin(admin.ModelAdmin):
    list_display = ('commission_rate', 'updated_at')
    readonly_fields = ('singleton_key', 'updated_at')

    def has_add_permission(self, request):
        return not PlatformSetting.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('title', 'user', 'audience', 'is_read', 'created_at')
    list_filter = ('audience', 'is_read')
    search_fields = ('title', 'message', 'user__phone_number', 'user__first_name', 'user__last_name')
    list_select_related = ('user',)
    readonly_fields = ('created_at',)
    autocomplete_fields = ()
    raw_id_fields = ('user',)
    ordering = ('-created_at', '-id')
