import logging
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connections, models, transaction
from django.db.models.functions import Lower
from django.utils import timezone

logger = logging.getLogger("django.security")

ACTION_SUSPEND = "suspend"
ACTION_REACTIVATE = "reactivate"
ACTION_RETURN_TO_APPROVAL = "return_to_approval"
LIFECYCLE_ACTIONS = (
    ACTION_SUSPEND,
    ACTION_REACTIVATE,
    ACTION_RETURN_TO_APPROVAL,
)
REASON_OK = "ok"
REASON_SELF = "self"
REASON_UNVERIFIED_EMAIL = "unverified_email"
REASON_INVALID_STATE = "invalid_state"


class LifecycleRejected(ValidationError):
    """A lifecycle rule rejected the action. Account state must stay unchanged."""

    def __init__(self, reason, message):
        self.reason = reason
        super().__init__(message)


def default_invitation_expiry():
    return timezone.now() + timedelta(days=14)


def normalize_account_email(value):
    """Return a comparable email, or an empty string when the claim is unusable."""
    if not isinstance(value, str):
        return ""
    cleaned = value.strip().lower()
    if not cleaned or len(cleaned) > 254 or any(char.isspace() for char in cleaned):
        return ""
    if cleaned.count("@") != 1:
        return ""
    local, domain = cleaned.split("@")
    if not local or not domain or "." not in domain or domain.startswith(".") or domain.endswith("."):
        return ""
    return cleaned


def administrator_can_manage_invitations(user):
    return bool(
        getattr(user, "is_authenticated", False)
        and user.is_active
        and user.is_staff
        and user.has_perm("Users.change_accountinvitation")
    )


def administrator_can_manage_onboarding(user):
    return bool(
        getattr(user, "is_authenticated", False)
        and user.is_active
        and user.is_staff
        and user.has_perm("Users.change_useronboarding")
    )


class UserOnboarding(models.Model):
    """Explains where an account is in onboarding.

    Django's ``User.is_active`` remains the only switch that allows a JWT.
    ``state`` does not authorize anything on its own.
    """

    class State(models.TextChoices):
        PENDING_EMAIL = "pending_email_verification", "Pending email verification"
        PENDING_APPROVAL = "pending_approval", "Pending administrator approval"
        ACTIVE = "active", "Active"
        SUSPENDED = "suspended", "Deactivated"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="onboarding",
    )
    state = models.CharField(max_length=32, choices=State.choices)
    email_verified = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=models.Q(
                    state__in=[
                        "pending_email_verification",
                        "pending_approval",
                        "active",
                        "suspended",
                    ]
                ),
                name="users_onboarding_state_known",
            ),
        ]

    def __str__(self):
        return f"{self.user_id}:{self.state}"

    def suspend(self, actor):
        self._perform(actor, ACTION_SUSPEND, self._suspend_locked)

    def reactivate(self, actor):
        """Explicit administrator reactivation. Does not grant a role or permission."""
        self._perform(actor, ACTION_REACTIVATE, self._reactivate_locked)

    def return_to_approval(self, actor):
        """Put a deactivated account back into onboarding without activating it."""
        self._perform(actor, ACTION_RETURN_TO_APPROVAL, self._return_to_approval_locked)

    def _perform(self, actor, action, apply):
        self._require_actor(actor)
        try:
            with transaction.atomic():
                # Lock the user, then this onboarding row, then any invitation.
                locked = self._locked()
                apply(locked, actor)
                AccountLifecycleEvent.objects.create(
                    actor_id=actor.pk,
                    account_id=locked.user_id,
                    action=action,
                    succeeded=True,
                    reason=REASON_OK,
                )
        except LifecycleRejected as exc:
            record_failed_lifecycle_event(
                actor_id=actor.pk,
                account_id=self.user_id,
                action=action,
                reason=exc.reason,
            )
            raise
        self.refresh_from_db()

    def _suspend_locked(self, locked, actor):
        locked._reject_self(actor)
        locked.user.is_active = False
        locked.user.save(update_fields=["is_active"])
        locked.state = self.State.SUSPENDED
        locked.save(update_fields=["state", "updated_at"])

    def _reactivate_locked(self, locked, actor):
        locked._reject_self(actor)
        if locked.state != self.State.SUSPENDED:
            raise LifecycleRejected(
                REASON_INVALID_STATE,
                "Only a deactivated account can be reactivated by an administrator.",
            )
        if not locked.email_verified:
            raise LifecycleRejected(
                REASON_UNVERIFIED_EMAIL,
                "An unverified email cannot be activated.",
            )
        email = normalize_account_email(locked.user.email)
        invitation = (
            AccountInvitation.objects.select_for_update()
            .filter(email=email, status=AccountInvitation.Status.APPROVED)
            .first()
        )
        now = timezone.now()
        if invitation is not None and invitation.expires_at <= now:
            invitation.status = AccountInvitation.Status.REVOKED
            invitation.save(update_fields=["status"])
        elif invitation is not None and not invitation.consume_for(locked.user, now):
            raise LifecycleRejected(REASON_INVALID_STATE, "This invitation cannot be used.")
        locked.user.is_active = True
        locked.user.save(update_fields=["is_active"])
        locked.state = self.State.ACTIVE
        locked.save(update_fields=["state", "updated_at"])

    def _return_to_approval_locked(self, locked, actor):
        locked._reject_self(actor)
        if locked.state != self.State.SUSPENDED:
            raise LifecycleRejected(
                REASON_INVALID_STATE,
                "Only a deactivated account can return to administrator approval.",
            )
        locked.user.is_active = False
        locked.user.save(update_fields=["is_active"])
        locked.state = self.State.PENDING_APPROVAL
        locked.save(update_fields=["state", "updated_at"])

    def _locked(self):
        user = type(self.user).objects.select_for_update().get(pk=self.user_id)
        onboarding = UserOnboarding.objects.select_for_update().get(pk=self.pk)
        onboarding.user = user
        return onboarding

    def _require_actor(self, actor):
        if not administrator_can_manage_onboarding(actor):
            raise PermissionDenied("You cannot change account onboarding.")

    def _reject_self(self, actor):
        if actor.pk == self.user_id or (
            normalize_account_email(actor.email)
            and normalize_account_email(actor.email) == normalize_account_email(self.user.email)
        ):
            raise LifecycleRejected(REASON_SELF, "You cannot change your own account.")


class AccountLifecycleEvent(models.Model):
    """Append-only record of an administrator lifecycle attempt.

    Login authorization reads ``User.is_active`` and ``UserOnboarding.state``.
    This row does not grant access and does not replace either of those.
    """

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="performed_account_lifecycle_events",
    )
    account = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="account_lifecycle_events",
    )
    action = models.CharField(max_length=32, choices=[(item, item) for item in LIFECYCLE_ACTIONS])
    succeeded = models.BooleanField()
    reason = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["account", "created_at"], name="users_lifecycle_account_time"),
        ]

    def __str__(self):
        return f"{self.action}:{self.account_id}:{self.succeeded}"


def record_failed_lifecycle_event(*, actor_id, account_id, action, reason):
    """Commit a failed attempt outside the transaction that rolled the account back."""
    if _insert_failed_event_independently(actor_id, account_id, action, reason):
        return
    AccountLifecycleEvent.objects.create(
        actor_id=actor_id,
        account_id=account_id,
        action=action,
        succeeded=False,
        reason=reason,
    )


def _insert_failed_event_independently(actor_id, account_id, action, reason):
    base = connections["default"]
    audit = base.__class__(base.settings_dict, alias="lifecycle_audit")
    try:
        audit.ensure_connection()
        table = audit.ops.quote_name(AccountLifecycleEvent._meta.db_table)
        with audit.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO {table} "
                "(actor_id, account_id, action, succeeded, reason, created_at) "
                "VALUES (%s, %s, %s, FALSE, %s, %s)",
                [actor_id, account_id, action, reason, timezone.now()],
            )
        if not audit.get_autocommit():
            audit.commit()
        return True
    except IntegrityError as exc:
        cause = getattr(exc, "__cause__", None)
        if getattr(cause, "pgcode", None) == "23503":
            if not audit.get_autocommit():
                audit.rollback()
            return False
        logger.error(
            "Account lifecycle failure audit could not be saved. exception_class=%s",
            exc.__class__.__name__,
        )
        raise
    finally:
        audit.close()


class RoleAssignmentEvent(models.Model):
    """Append-only record of an attempt to assign or remove a managed group.

    Membership lives on Django's Group relation. This row does not grant a
    permission and does not activate an account.
    """

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="performed_role_assignment_events",
    )
    account = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="role_assignment_events",
    )
    group_name = models.CharField(max_length=150)
    action = models.CharField(max_length=16)
    succeeded = models.BooleanField()
    reason = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["account", "created_at"], name="users_role_event_account_time"),
        ]
        permissions = [
            ("manage_user_roles", "Can manage user roles"),
        ]

    def __str__(self):
        return f"{self.action}:{self.group_name}:{self.account_id}:{self.succeeded}"


class UserSession(models.Model):
    """One account-wide API session generation.

    A missing row means epoch 0. Logout and administrator revocation advance
    the epoch. They do not activate the account or change its permissions.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="session",
    )
    session_epoch = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=models.Q(session_epoch__gte=0),
                name="users_session_epoch_nonneg",
            ),
        ]
        permissions = [
            ("revoke_user_sessions", "Can revoke user sessions"),
        ]

    def __str__(self):
        return f"{self.user_id}:{self.session_epoch}"


class AccountInvitation(models.Model):
    """Administrator approval for one normalized email address.

    An invitation does not grant groups, staff, or business permissions.
    Only the authentication exchange or an explicit onboarding action may
    consume it, and only for the Django user whose email matches.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending approval"
        APPROVED = "approved", "Approved"
        CONSUMED = "consumed", "Consumed"
        REVOKED = "revoked", "Revoked"

    email = models.EmailField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="issued_account_invitations",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="approved_account_invitations",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(default=default_invitation_expiry)
    consumed_at = models.DateTimeField(null=True, blank=True)
    consumed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="consumed_account_invitations",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["email"],
                condition=models.Q(status__in=["pending", "approved"]),
                name="users_one_open_invitation_per_email",
            ),
            models.CheckConstraint(
                check=models.Q(email=Lower("email")),
                name="users_invitation_email_normalized",
            ),
            models.CheckConstraint(
                check=(
                    models.Q(
                        status="pending",
                        approved_at__isnull=True,
                        approved_by__isnull=True,
                        consumed_at__isnull=True,
                        consumed_by__isnull=True,
                    )
                    | models.Q(
                        status="approved",
                        approved_at__isnull=False,
                        approved_by__isnull=False,
                        consumed_at__isnull=True,
                        consumed_by__isnull=True,
                    )
                    | models.Q(
                        status="consumed",
                        approved_at__isnull=False,
                        approved_by__isnull=False,
                        consumed_at__isnull=False,
                        consumed_by__isnull=False,
                    )
                    | models.Q(
                        status="revoked",
                        consumed_at__isnull=True,
                        consumed_by__isnull=True,
                    )
                ),
                name="users_invitation_status_integrity",
            ),
        ]
        indexes = [
            models.Index(fields=["email", "status"], name="users_invitation_email_status"),
        ]

    def __str__(self):
        return f"{self.email}:{self.status}"

    def save(self, *args, **kwargs):
        self.email = normalize_account_email(self.email)
        if not self.email:
            raise ValidationError({"email": "Enter a valid email address."})
        if self.pk:
            previous = (
                AccountInvitation.objects.filter(pk=self.pk).values_list("email", "status").first()
            )
            if previous and previous[1] != self.Status.PENDING and previous[0] != self.email:
                self.email = previous[0]
        super().save(*args, **kwargs)

    def approve(self, approver):
        if not administrator_can_manage_invitations(approver):
            raise PermissionDenied("You cannot approve invitations.")
        with transaction.atomic():
            locked = AccountInvitation.objects.select_for_update().get(pk=self.pk)
            if normalize_account_email(approver.email) == locked.email:
                raise ValidationError("You cannot approve your own account.")
            if locked.status != self.Status.PENDING:
                raise ValidationError("This invitation cannot be approved.")
            if locked.expires_at <= timezone.now():
                raise ValidationError("This invitation has expired.")
            locked.status = self.Status.APPROVED
            locked.approved_by = approver
            locked.approved_at = timezone.now()
            locked.save(update_fields=["status", "approved_by", "approved_at"])
        self.refresh_from_db()

    def revoke(self, actor):
        if not administrator_can_manage_invitations(actor):
            raise PermissionDenied("You cannot revoke invitations.")
        with transaction.atomic():
            locked = AccountInvitation.objects.select_for_update().get(pk=self.pk)
            if normalize_account_email(actor.email) == locked.email:
                raise ValidationError("You cannot change an invitation for your own account.")
            if locked.status not in (self.Status.PENDING, self.Status.APPROVED):
                raise ValidationError("This invitation cannot be revoked.")
            locked.status = self.Status.REVOKED
            locked.save(update_fields=["status"])
        self.refresh_from_db()

    def consume_for(self, user, now):
        """Mark this approval used by ``user`` when it is still open and matches."""
        if self.status != self.Status.APPROVED:
            return False
        if self.consumed_at is not None or self.consumed_by_id is not None:
            return False
        if self.expires_at <= now:
            return False
        if normalize_account_email(self.email) != normalize_account_email(user.email):
            return False
        self.status = self.Status.CONSUMED
        self.consumed_at = now
        self.consumed_by = user
        self.save(update_fields=["status", "consumed_at", "consumed_by"])
        return True
