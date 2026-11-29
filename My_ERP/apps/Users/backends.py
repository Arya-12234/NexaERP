import logging

from firebase_admin import auth
from firebase_admin.auth import CertificateFetchError, InvalidIdTokenError
from django.contrib.auth.models import User
from django.contrib.auth.backends import BaseBackend

logger = logging.getLogger("django.security")


class FirebaseVerificationUnavailable(Exception):
    """Firebase could not verify a token because verification infrastructure failed."""


class FirebaseAuthBackend(BaseBackend):
    def authenticate(self, request, firebase_token=None):
        if not firebase_token:
            return None
        try:
            decoded_token = auth.verify_id_token(firebase_token)
        except (InvalidIdTokenError, ValueError) as exc:
            logger.warning(
                "Firebase ID token verification rejected the token. exception_class=%s",
                exc.__class__.__name__,
            )
            return None
        except CertificateFetchError as exc:
            logger.error(
                "Firebase certificate fetch failed. exception_class=%s",
                exc.__class__.__name__,
            )
            raise FirebaseVerificationUnavailable() from None
        except Exception as exc:
            logger.error(
                "Firebase token verification is unavailable. exception_class=%s",
                exc.__class__.__name__,
            )
            raise FirebaseVerificationUnavailable() from None

        uid = decoded_token["uid"]
        email = decoded_token.get("email", "")
        user, _ = User.objects.get_or_create(username=uid, defaults={"email": email})
        return user

    def get_user(self, user_id):
        try:
            return User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None