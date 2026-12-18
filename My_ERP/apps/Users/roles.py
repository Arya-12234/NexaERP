"""Assign the six managed business groups.

Group rows are Django's auth groups. Direct user permissions and groups
with any other name stay as they are. Assigning a group does not activate
an account or change staff and superuser flags.
"""

import logging

from django.apps import apps as django_apps
from django.contrib.auth.management import create_permissions
from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connections, transaction
from django.utils import timezone

from apps.Users.models import RoleAssignmentEvent, normalize_account_email
from apps.Users.permissions import BUNDLES, BUSINESS_ADMINISTRATOR_GROUP, PERMISSION_TARGETS

logger = logging.getLogger("django.security")

ACTION_ASSIGN = "assign"
ACTION_REMOVE = "remove"
REASON_OK = "ok"
REASON_SELF = "self"
REASON_UNMANAGED = "unmanaged_group"
PERMISSION_NAME_PREFIX = "NexaERP users.0001:"
FORBIDDEN_ROLE_LABELS = frozenset({
    "Users.manage_user_roles",
    "Users.change_useronboarding",
    "Users.change_accountinvitation",
    "Users.add_accountinvitation",
    "auth.change_group",
    "auth.change_user",
})
PERMISSION_APPS = ("AP", "AR", "Finance", "Payroll", "Users")


class RoleRejected(ValidationError):
    """A role rule rejected the action. Membership must stay unchanged."""

    def __init__(self, reason, message):
        self.reason = reason
        super().__init__(message)


def administrator_can_manage_roles(user):
    return bool(
        getattr(user, "is_authenticated", False)
        and user.is_active
        and user.is_staff
        and user.has_perm("Users.manage_user_roles")
    )


def sync_managed_groups():
    """Create missing bundle permissions and make the six groups match them."""
    if BUSINESS_ADMINISTRATOR_GROUP in BUNDLES:
        raise LookupError("business_administrator cannot be an operational role.")
    for name, labels in BUNDLES.items():
        banned = FORBIDDEN_ROLE_LABELS.intersection(labels)
        if banned:
            raise LookupError(f"{name} includes forbidden permissions.")
    for label in PERMISSION_APPS:
        create_permissions(django_apps.get_app_config(label), verbosity=0, apps=django_apps)
    resolved = {name: _permission_rows(labels) for name, labels in BUNDLES.items()}
    for name, rows in resolved.items():
        group, _created = Group.objects.get_or_create(name=name)
        desired = {row.pk for row in rows}
        current = set(group.permissions.values_list("pk", flat=True))
        if current != desired:
            group.permissions.set(rows)
    return tuple(BUNDLES)


def assign_managed_role(actor, account, group_key):
    return _change_membership(actor, account, group_key, ACTION_ASSIGN)


def remove_managed_role(actor, account, group_key):
    return _change_membership(actor, account, group_key, ACTION_REMOVE)


def _permission_rows(labels):
    rows = []
    for label in labels:
        app_label, model = PERMISSION_TARGETS[label]
        codename = label.split(".", 1)[1]
        content_type = ContentType.objects.get(app_label=app_label, model=model)
        permission, _created = Permission.objects.get_or_create(
            content_type=content_type,
            codename=codename,
            defaults={"name": f"{PERMISSION_NAME_PREFIX}{codename}"},
        )
        rows.append(permission)
    return rows


def _change_membership(actor, account, group_key, action):
    if not administrator_can_manage_roles(actor):
        raise PermissionDenied("You cannot change account roles.")
    if (
        not isinstance(group_key, str)
        or group_key == BUSINESS_ADMINISTRATOR_GROUP
        or group_key not in BUNDLES
    ):
        record_failed_role_event(
            actor_id=actor.pk,
            account_id=account.pk,
            group_name=_stored_group_name(group_key),
            action=action,
            reason=REASON_UNMANAGED,
        )
        raise RoleRejected(REASON_UNMANAGED, "That group cannot be assigned.")
    try:
        with transaction.atomic():
            locked = User.objects.select_for_update().get(pk=account.pk)
            if _is_self(actor, locked):
                raise RoleRejected(REASON_SELF, "You cannot change roles on your own account.")
            try:
                group = Group.objects.get(name=group_key)
            except Group.DoesNotExist:
                raise RoleRejected(REASON_UNMANAGED, "That group cannot be assigned.")
            member = locked.groups.filter(pk=group.pk).exists()
            if action == ACTION_ASSIGN and member:
                return locked
            if action == ACTION_REMOVE and not member:
                return locked
            if action == ACTION_ASSIGN:
                locked.groups.add(group)
            else:
                locked.groups.remove(group)
            RoleAssignmentEvent.objects.create(
                actor_id=actor.pk,
                account_id=locked.pk,
                group_name=group.name,
                action=action,
                succeeded=True,
                reason=REASON_OK,
            )
            return locked
    except RoleRejected as exc:
        record_failed_role_event(
            actor_id=actor.pk,
            account_id=account.pk,
            group_name=group_key if isinstance(group_key, str) and group_key in BUNDLES else _stored_group_name(group_key),
            action=action,
            reason=exc.reason,
        )
        raise


def _is_self(actor, account):
    actor_email = normalize_account_email(actor.email)
    account_email = normalize_account_email(account.email)
    return actor.pk == account.pk or bool(actor_email and actor_email == account_email)


def _stored_group_name(group_key):
    if not isinstance(group_key, str):
        return ""
    cleaned = group_key.strip()
    if not cleaned or len(cleaned) > 150 or any(char.isspace() for char in cleaned):
        return ""
    return cleaned


def record_failed_role_event(*, actor_id, account_id, group_name, action, reason):
    """Commit a rejected attempt outside the transaction that kept membership."""
    if _insert_failed_role_event(actor_id, account_id, group_name, action, reason):
        return
    RoleAssignmentEvent.objects.create(
        actor_id=actor_id,
        account_id=account_id,
        group_name=group_name,
        action=action,
        succeeded=False,
        reason=reason,
    )


def _insert_failed_role_event(actor_id, account_id, group_name, action, reason):
    base = connections["default"]
    audit = base.__class__(base.settings_dict, alias="role_audit")
    try:
        audit.ensure_connection()
        table = audit.ops.quote_name(RoleAssignmentEvent._meta.db_table)
        with audit.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO {table} "
                "(actor_id, account_id, group_name, action, succeeded, reason, created_at) "
                "VALUES (%s, %s, %s, %s, FALSE, %s, %s)",
                [actor_id, account_id, group_name, action, reason, timezone.now()],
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
            "Role assignment failure audit could not be saved. exception_class=%s",
            exc.__class__.__name__,
        )
        raise
    finally:
        audit.close()
