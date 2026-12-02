"""Token authentication that enforces the current account state."""

from apps.core.models import User
from rest_framework.authentication import TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import AuthenticationFailed


class ActiveTokenAuthentication(TokenAuthentication):
    """Reject tokens issued before an account was subsequently blocked."""

    def authenticate_credentials(self, key: str) -> tuple[User, Token]:
        """Resolve the token with the current account and active status."""
        translated_errors = "Токен недействителен или доступ заблокирован."
        try:
            user, token = super().authenticate_credentials(key)
        except AuthenticationFailed as error:
            raise AuthenticationFailed(translated_errors) from error
        if user.is_blocked:
            raise AuthenticationFailed(translated_errors)
        return user, token
