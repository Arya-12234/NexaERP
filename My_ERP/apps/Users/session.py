"""Account-wide API session epoch.

Logout and administrator revocation share one lock: the auth user row.
Account lifecycle locks that same row first and then locks onboarding and
invitation. This module never locks those later rows, so the two orders
cannot deadlock.
"""

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import F
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.tokens import AccessToken

from apps.Users.models import UserSession

SESSION_EPOCH_CLAIM = "session_epoch"


def current_session_epoch(user_id):
    """Return the stored epoch. A missing row is generation 0."""
    epoch = (
        UserSession.objects.filter(user_id=user_id)
        .values_list("session_epoch", flat=True)
        .first()
    )
    return 0 if epoch is None else epoch


def advance_session_epoch(user):
    """Advance one account's epoch by exactly one.

    The user row is locked for the whole change. Concurrent callers queue on
    that lock, so two increments cannot overwrite each other. The first caller
    creates the row at epoch 1. Later callers add one to the stored value.
    """
    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=user.pk)
        updated = UserSession.objects.filter(user_id=locked.pk).update(
            session_epoch=F("session_epoch") + 1,
        )
        if not updated:
            try:
                with transaction.atomic():
                    UserSession.objects.create(user=locked, session_epoch=1)
            except IntegrityError:
                UserSession.objects.filter(user_id=locked.pk).update(
                    session_epoch=F("session_epoch") + 1,
                )
        return current_session_epoch(locked.pk)


def issue_access_token(user):
    """Issue one access token carrying the epoch observed under the user lock."""
    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)
        epoch = current_session_epoch(user.pk)
        token = AccessToken.for_user(user)
        token[SESSION_EPOCH_CLAIM] = epoch
        return str(token)


def administrator_can_revoke_sessions(user):
    return bool(
        getattr(user, "is_authenticated", False)
        and user.is_active
        and user.is_staff
        and user.has_perm("Users.revoke_user_sessions")
    )


class NexaJWTAuthentication(JWTAuthentication):
    """SimpleJWT authentication plus the account session epoch.

    Signature, expiry, user lookup, and the active-user check stay in
    SimpleJWT. A token with no epoch, a non-integer epoch, a negative epoch,
    or a different epoch is rejected. Django admin cookie sessions do not use
    this class.
    """

    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        raw = validated_token.get(SESSION_EPOCH_CLAIM, None)
        if type(raw) is not int or raw < 0:
            raise AuthenticationFailed("Session is not valid.", code="session_epoch")
        if raw != current_session_epoch(user.pk):
            raise AuthenticationFailed("Session is not valid.", code="session_epoch")
        return user
