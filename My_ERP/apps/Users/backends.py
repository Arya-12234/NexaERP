import logging

from django.contrib.auth.backends import BaseBackend
from django.contrib.auth.models import User
from firebase_admin import auth
from firebase_admin.auth import (
    CertificateFetchError,
    ExpiredIdTokenError,
    InvalidIdTokenError,
    RevokedIdTokenError,
)

from apps.Users.identity import (
    ACTIVE,
    EXPIRED_TOKEN,
    INVALID_TOKEN,
    REVOKED_TOKEN,
    IdentityResult,
    exchange_identity,
)

logger = logging.getLogger("django.security")


class FirebaseVerificationUnavailable(Exception):
    """Firebase could not verify a token because verification infrastructure failed."""


class FirebaseAuthBackend(BaseBackend):
    def authenticate(self, request, firebase_token=None):
        if not firebase_token:
            return None
        try:
            decoded_token = auth.verify_id_token(firebase_token, check_revoked=True)
        except RevokedIdTokenError as exc:
            _log_rejection(exc)
            return _finish(request, IdentityResult(REVOKED_TOKEN))
        except ExpiredIdTokenError as exc:
            _log_rejection(exc)
            return _finish(request, IdentityResult(EXPIRED_TOKEN))
        except (InvalidIdTokenError, ValueError) as exc:
            _log_rejection(exc)
            return _finish(request, IdentityResult(INVALID_TOKEN))
        except CertificateFetchError as exc:
            _log_unavailable(exc)
            raise FirebaseVerificationUnavailable() from None
        except Exception as exc:
            _log_unavailable(exc)
            raise FirebaseVerificationUnavailable() from None
        return _finish(request, exchange_identity(decoded_token))

    def get_user(self, user_id):
        try:
            return User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None


def _finish(request, result):
    if request is not None:
        request.nexa_identity_exchange = result
    if result.status == ACTIVE and result.user is not None and result.user.is_active:
        return result.user
    return None


def _log_rejection(exc):
    logger.warning(
        "Firebase ID token verification rejected the token. exception_class=%s",
        exc.__class__.__name__,
    )


def _log_unavailable(exc):
    logger.error(
        "Firebase token verification is unavailable. exception_class=%s",
        exc.__class__.__name__,
    )
