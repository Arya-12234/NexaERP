"""Firebase identity exchange for open registration with administrator approval.

Django's ``User.is_active`` is the only value that permits a JWT. The
onboarding state explains why an account is inactive. An invitation never
grants groups, staff, or business permissions.

The authentication view turns these statuses into the response contract:

- ``active`` — existing active account, or a verified account whose matching
  approved invitation was consumed in this exchange.
- ``pending_email_verification`` — Firebase email is not verified.
- ``pending_approval`` — email is verified and no usable invitation matches.
- ``inactive`` — the account is deactivated. A new invitation does not clear it.
- ``invalid_token`` — the token or its uid/email claims cannot be used.
- ``expired_token`` — Firebase reported the ID token expired.
- ``revoked_token`` — Firebase reported the ID token revoked.
- ``identity_conflict`` — the uid and email do not belong to the same account.

Pending, inactive, and conflict results never include an access or refresh token.
This module does not log tokens, passwords, or claim values.
"""

from django.contrib.auth.models import User
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.Users.models import AccountInvitation, UserOnboarding, normalize_account_email

ACTIVE = "active"
PENDING_EMAIL = "pending_email_verification"
PENDING_APPROVAL = "pending_approval"
INACTIVE = "inactive"
INVALID_TOKEN = "invalid_token"
EXPIRED_TOKEN = "expired_token"
REVOKED_TOKEN = "revoked_token"
IDENTITY_CONFLICT = "identity_conflict"

DETAILS = {
    PENDING_EMAIL: "Email verification is required before this account can be activated.",
    PENDING_APPROVAL: "Administrator approval is required before this account can be used.",
    INACTIVE: "This account is deactivated.",
    INVALID_TOKEN: "Invalid Firebase token",
    EXPIRED_TOKEN: "Firebase token has expired.",
    REVOKED_TOKEN: "Firebase token has been revoked.",
    IDENTITY_CONFLICT: "This sign-in does not match an existing account.",
}


class IdentityResult:
    def __init__(self, status, user=None):
        self.status = status
        self.user = user

    @property
    def detail(self):
        return DETAILS.get(self.status, "")


def exchange_identity(claims):
    if not isinstance(claims, dict):
        return IdentityResult(INVALID_TOKEN)
    uid = claims.get("uid")
    email = normalize_account_email(claims.get("email"))
    verified = claims.get("email_verified") is True
    if not _valid_uid(uid) or not email:
        return IdentityResult(INVALID_TOKEN)
    with transaction.atomic():
        _lock_identity(uid, email)
        return _exchange_locked(uid, email, verified)


def _valid_uid(uid):
    if not isinstance(uid, str) or not uid or len(uid) > 150 or uid.strip() != uid:
        return False
    return not any(char.isspace() for char in uid)


def _lock_identity(uid, email):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s)::bigint), pg_advisory_xact_lock(hashtext(%s)::bigint)",
            [f"nexaerp-uid:{uid}", f"nexaerp-email:{email}"],
        )


def _exchange_locked(uid, email, verified):
    # Lock order matches administrator actions: user, then onboarding, then invitation.
    try:
        user = User.objects.select_for_update().get(username=uid)
        created_now = False
    except User.DoesNotExist:
        if _email_belongs_to_other_uid(uid, email):
            return IdentityResult(IDENTITY_CONFLICT)
        user = User(username=uid, email=email, is_active=False)
        user.set_unusable_password()
        try:
            with transaction.atomic():
                user.save()
        except IntegrityError:
            user = User.objects.select_for_update().get(username=uid)
            created_now = False
        else:
            created_now = True

    onboarding = _onboarding_for(user, created_now=created_now, verified=verified)
    if user.is_active:
        return _preserve_active_account(user, onboarding, verified)
    if onboarding.state == UserOnboarding.State.SUSPENDED or (
        not created_now and onboarding.state == UserOnboarding.State.ACTIVE
    ):
        if normalize_account_email(user.email) == email:
            onboarding.email_verified = verified
        onboarding.state = UserOnboarding.State.SUSPENDED
        onboarding.save(update_fields=["state", "email_verified", "updated_at"])
        return IdentityResult(INACTIVE, user)
    if normalize_account_email(user.email) != email:
        return IdentityResult(IDENTITY_CONFLICT, user)
    if not verified:
        onboarding.state = UserOnboarding.State.PENDING_EMAIL
        onboarding.email_verified = False
        user.is_active = False
        user.save(update_fields=["is_active"])
        onboarding.save(update_fields=["state", "email_verified", "updated_at"])
        return IdentityResult(PENDING_EMAIL, user)
    return _activate_if_invited(user, onboarding, email)


def _email_belongs_to_other_uid(uid, email):
    return User.objects.exclude(username=uid).filter(email__iexact=email).exists()


def _onboarding_for(user, *, created_now, verified):
    if created_now:
        state = (
            UserOnboarding.State.PENDING_EMAIL
            if not verified
            else UserOnboarding.State.PENDING_APPROVAL
        )
        return UserOnboarding.objects.create(
            user=user,
            state=state,
            email_verified=verified,
        )
    try:
        return UserOnboarding.objects.select_for_update().get(user=user)
    except UserOnboarding.DoesNotExist:
        state = UserOnboarding.State.ACTIVE if user.is_active else UserOnboarding.State.SUSPENDED
        try:
            with transaction.atomic():
                return UserOnboarding.objects.create(
                    user=user,
                    state=state,
                    email_verified=bool(verified and user.is_active),
                )
        except IntegrityError:
            return UserOnboarding.objects.select_for_update().get(user=user)


def _preserve_active_account(user, onboarding, verified):
    """Keep an already active uid mapping. Do not retarget its email or roles."""
    changed = []
    if onboarding.state != UserOnboarding.State.ACTIVE:
        onboarding.state = UserOnboarding.State.ACTIVE
        changed.append("state")
    if verified and not onboarding.email_verified:
        onboarding.email_verified = True
        changed.append("email_verified")
    if changed:
        changed.append("updated_at")
        onboarding.save(update_fields=changed)
    return IdentityResult(ACTIVE, user)


def _activate_if_invited(user, onboarding, email):
    onboarding.email_verified = True
    invitation = (
        AccountInvitation.objects.select_for_update()
        .filter(email=email, status=AccountInvitation.Status.APPROVED)
        .first()
    )
    if invitation is not None and invitation.consume_for(user, timezone.now()):
        user.is_active = True
        user.save(update_fields=["is_active"])
        onboarding.state = UserOnboarding.State.ACTIVE
        onboarding.save(update_fields=["state", "email_verified", "updated_at"])
        return IdentityResult(ACTIVE, user)
    user.is_active = False
    user.save(update_fields=["is_active"])
    onboarding.state = UserOnboarding.State.PENDING_APPROVAL
    onboarding.save(update_fields=["state", "email_verified", "updated_at"])
    return IdentityResult(PENDING_APPROVAL, user)
