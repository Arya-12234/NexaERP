from django.contrib.auth.models import Group, User
from rest_framework import serializers

from apps.Users.models import UserOnboarding
from apps.Users.permissions import BUNDLES


def onboarding_values(user):
    try:
        onboarding = user.onboarding
    except UserOnboarding.DoesNotExist:
        return None, None
    return onboarding.state, onboarding.email_verified


class AccountStatusSerializer(serializers.ModelSerializer):
    onboarding_status = serializers.SerializerMethodField()
    email_verified = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ("id", "email", "is_active", "onboarding_status", "email_verified")
        read_only_fields = fields

    def get_onboarding_status(self, user):
        status, _verified = onboarding_values(user)
        return status

    def get_email_verified(self, user):
        _status, verified = onboarding_values(user)
        return verified


class MeSerializer(AccountStatusSerializer):
    groups = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()

    class Meta(AccountStatusSerializer.Meta):
        fields = AccountStatusSerializer.Meta.fields + ("groups", "permissions")
        read_only_fields = fields

    def get_groups(self, user):
        return sorted(user.groups.values_list("name", flat=True))

    def get_permissions(self, user):
        return sorted(user.get_all_permissions())


def managed_group_catalog():
    grouped = {
        group.name: group
        for group in Group.objects.filter(name__in=BUNDLES).prefetch_related("permissions__content_type")
    }
    payload = []
    for name in BUNDLES:
        group = grouped.get(name)
        permissions = []
        if group is not None:
            permissions = sorted(
                f"{perm.content_type.app_label}.{perm.codename}"
                for perm in group.permissions.all()
            )
        payload.append({"name": name, "permissions": permissions})
    return {"groups": payload}


def account_roles_payload(user, action=None):
    body = {
        "id": user.pk,
        "email": user.email,
        "is_active": user.is_active,
        "groups": sorted(name for name in user.groups.values_list("name", flat=True) if name in BUNDLES),
        "permissions": sorted(user.get_all_permissions()),
    }
    if action:
        body["action"] = action
    return body
