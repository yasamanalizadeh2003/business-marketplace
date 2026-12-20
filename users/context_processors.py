from django.utils.functional import cached_property


class BuyerPanel:
    """شمارنده‌های کناری پنل کاربری؛ فقط وقتی صفحه‌ای از آن‌ها استفاده کند پرس‌وجو می‌شوند."""

    def __init__(self, user):
        self.user = user

    @cached_property
    def reviews_due(self):
        from users.dashboard import reviews_due

        return reviews_due(self.user).count()


def buyer_panel(request):
    user = getattr(request, 'user', None)

    if not user or not user.is_authenticated:
        return {}

    return {'buyer_panel': BuyerPanel(user)}
