from django.utils.functional import cached_property


class CartBadge:
    """تعداد کالاهای سبد؛ فقط وقتی قالب از آن استفاده کند خوانده می‌شود."""

    def __init__(self, request):
        self.request = request

    @cached_property
    def count(self):
        from cart.services import cart_item_count

        try:
            return cart_item_count(self.request)
        except Exception:
            return 0


def cart_badge(request):
    return {'cart_badge': CartBadge(request)}
