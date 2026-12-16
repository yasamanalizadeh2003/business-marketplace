from django.contrib.auth.backends import ModelBackend
from django.contrib.auth import get_user_model


class PhoneNumberBackend(ModelBackend):

    def authenticate(self, request, username=None, password=None, **kwargs):

        phone_number = kwargs.get('phone_number') or username

        if not phone_number or not password:
            return None

        User = get_user_model()

        try:
            user = User.objects.get(phone_number=phone_number)
        except User.DoesNotExist:
            return None

        if user.check_password(password) and self.user_can_authenticate(user):
            return user

        return None