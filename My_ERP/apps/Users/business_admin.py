"""Grant the dedicated business administrator role to one existing account.

The operational permissions live on the business_administrator group. The five
administrative permissions are direct user permissions, so the role API cannot
hand them out with an operational bundle. The command never sets a superuser
and never adds or removes the six operational groups.
"""

from django.contrib.auth.models import Group, Permission, User
from django.core.management.base import CommandError
from django.db import transaction

from apps.Users.models import RoleAssignmentEvent
from apps.Users.permissions import (
    BUNDLES,
    BUSINESS_ADMIN_DIRECT_PERMISSIONS,
    BUSINESS_ADMIN_DIRECT_TARGETS,
    BUSINESS_ADMINISTRATOR_GROUP,
    BUSINESS_ADMINISTRATOR_PERMISSIONS,
    PERMISSION_TARGETS,
)
from apps.Users.roles import ACTION_ASSIGN, ACTION_REMOVE, REASON_OK


def install_business_administrator_group():
    """Create or repair the dedicated group. Do not assign it to any account.

    Only the operational permissions belong on the group. The five direct
    administrative permissions are resolved when an account is granted the role,
    after Django has created the session-permission row.
    """
    missing = []
    duplicates = []
    operational = _rows(
        BUSINESS_ADMINISTRATOR_PERMISSIONS,
        missing,
        duplicates,
        PERMISSION_TARGETS,
    )
    if missing or duplicates:
        raise CommandError(
            "Business administrator permissions are unavailable. No changes made. "
            f"missing={','.join(sorted(set(missing))) or '(none)'} "
            f"duplicate={','.join(sorted(set(duplicates))) or '(none)'}"
        )
    return _ensure_group(operational)


def grant_business_admin(*, email, username):
    """Grant the role or leave an existing grant unchanged. Raise CommandError with no writes."""
    user = _matched_account(email, username)
    _operational, direct = resolve_business_admin_permissions()
    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=user.pk)
        if locked.is_superuser:
            raise CommandError("A superuser cannot receive this role. No changes made.")
        before = describe_business_admin(locked)
        group = install_business_administrator_group()
        changed = _apply_grant(locked, group, direct)
        if changed:
            _audit(locked, ACTION_ASSIGN)
        after_user = User.objects.select_for_update().get(pk=locked.pk)
        after = describe_business_admin(after_user)
    return before, after, changed


def remove_business_administrator(account):
    """Remove this role and its five direct permissions. Leave staff and other access in place."""
    _operational, direct = resolve_business_admin_permissions()
    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=account.pk)
        changed = False
        group = Group.objects.filter(name=BUSINESS_ADMINISTRATOR_GROUP).first()
        if group is not None and locked.groups.filter(pk=group.pk).exists():
            locked.groups.remove(group)
            changed = True
        held = list(locked.user_permissions.filter(pk__in=[row.pk for row in direct]))
        if held:
            locked.user_permissions.remove(*held)
            changed = True
        if changed:
            _audit(locked, ACTION_REMOVE)
        return User.objects.get(pk=locked.pk)


def resolve_business_admin_permissions(
    operational=BUSINESS_ADMINISTRATOR_PERMISSIONS,
    direct=BUSINESS_ADMIN_DIRECT_PERMISSIONS,
):
    """Return permission rows. Stop when any label is missing or repeated."""
    missing = []
    duplicates = []
    operational_rows = _rows(operational, missing, duplicates, PERMISSION_TARGETS)
    direct_rows = _rows(direct, missing, duplicates, BUSINESS_ADMIN_DIRECT_TARGETS)
    overlap = sorted(set(operational).intersection(direct))
    duplicates.extend(overlap)
    if missing or duplicates:
        raise CommandError(
            "Business administrator permissions are unavailable. No changes made. "
            f"missing={','.join(sorted(set(missing))) or '(none)'} "
            f"duplicate={','.join(sorted(set(duplicates))) or '(none)'}"
        )
    return operational_rows, direct_rows


def describe_business_admin(user):
    groups = list(user.groups.order_by("name").values_list("name", flat=True))
    direct = {
        f"{perm.content_type.app_label}.{perm.codename}"
        for perm in user.user_permissions.select_related("content_type")
    }
    admin_direct = [label for label in BUSINESS_ADMIN_DIRECT_PERMISSIONS if label in direct]
    return (
        f"id={user.pk} username={user.username} email={user.email} "
        f"is_active={user.is_active} is_staff={user.is_staff} is_superuser={user.is_superuser} "
        f"groups={','.join(groups) if groups else '(none)'} "
        f"admin_permissions={','.join(admin_direct) if admin_direct else '(none)'}"
    )


def _matched_account(email, username):
    if not email or not username or "*" in email or "*" in username:
        raise CommandError("A specific email and username are required. No changes made.")
    matches = list(User.objects.filter(email=email))
    if len(matches) != 1:
        raise CommandError("Email matched zero or several users. No changes made.")
    user = matches[0]
    if user.username != username:
        raise CommandError("Username does not match that email. No changes made.")
    return user


def _rows(labels, missing, duplicates, targets):
    seen = set()
    rows = []
    for label in labels:
        if label in seen:
            duplicates.append(label)
            continue
        seen.add(label)
        target = targets.get(label)
        if target is None:
            missing.append(label)
            continue
        app_label, model = target
        codename = label.split(".", 1)[1]
        found = list(
            Permission.objects.filter(
                content_type__app_label=app_label,
                content_type__model=model,
                codename=codename,
            )
        )
        if len(found) != 1:
            if len(found) > 1:
                duplicates.append(label)
            else:
                missing.append(label)
            continue
        rows.append(found[0])
    return rows


def _ensure_group(operational):
    """Install the dedicated group without changing any operational role."""
    if BUSINESS_ADMINISTRATOR_GROUP in BUNDLES:
        raise CommandError("business_administrator cannot be an operational role. No changes made.")
    group, _created = Group.objects.get_or_create(name=BUSINESS_ADMINISTRATOR_GROUP)
    if Group.objects.filter(pk=group.pk, name__in=BUNDLES).exists():
        raise CommandError("business_administrator cannot be an operational role. No changes made.")
    desired = {row.pk for row in operational}
    current = set(group.permissions.values_list("pk", flat=True))
    if current != desired:
        group.permissions.set(operational)
    return group


def _apply_grant(locked, group, direct):
    changed = False
    active = locked.is_active
    if not locked.is_staff:
        locked.is_staff = True
        locked.save(update_fields=["is_staff"])
        changed = True
    if not locked.groups.filter(pk=group.pk).exists():
        locked.groups.add(group)
        changed = True
    missing_direct = [row for row in direct if not locked.user_permissions.filter(pk=row.pk).exists()]
    if missing_direct:
        locked.user_permissions.add(*missing_direct)
        changed = True
    locked.refresh_from_db()
    if locked.is_superuser or locked.is_active != active:
        raise CommandError("Account flags changed unexpectedly. No changes made.")
    return changed


def _audit(account, action):
    RoleAssignmentEvent.objects.create(
        actor_id=account.pk,
        account_id=account.pk,
        group_name=BUSINESS_ADMINISTRATOR_GROUP,
        action=action,
        succeeded=True,
        reason=REASON_OK,
    )
