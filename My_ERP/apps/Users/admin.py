from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied, ValidationError

from apps.Users.models import AccountInvitation, UserOnboarding, normalize_account_email


class InvitationApprovalMixin:
    def _apply(self, request, queryset, method_name, success):
        changed = 0
        for invitation in queryset:
            try:
                getattr(invitation, method_name)(request.user)
            except PermissionDenied as exc:
                self.message_user(request, str(exc), level=messages.ERROR)
                return
            except ValidationError as exc:
                self.message_user(request, _validation_text(exc), level=messages.ERROR)
            else:
                changed += 1
        if changed:
            self.message_user(request, success.format(count=changed))


@admin.action(description="Approve selected invitations", permissions=["change"])
def approve_invitations(modeladmin, request, queryset):
    modeladmin._apply(request, queryset, "approve", "Approved {count} invitation(s).")


@admin.action(description="Revoke selected invitations", permissions=["change"])
def revoke_invitations(modeladmin, request, queryset):
    modeladmin._apply(request, queryset, "revoke", "Revoked {count} invitation(s).")


@admin.register(AccountInvitation)
class AccountInvitationAdmin(InvitationApprovalMixin, admin.ModelAdmin):
    list_display = (
        "email",
        "status",
        "issued_by",
        "approved_by",
        "approved_at",
        "expires_at",
        "consumed_by",
        "consumed_at",
    )
    list_filter = ("status",)
    search_fields = ("email",)
    actions = (approve_invitations, revoke_invitations)

    def get_readonly_fields(self, request, obj=None):
        fields = [
            "status",
            "issued_by",
            "approved_by",
            "approved_at",
            "consumed_by",
            "consumed_at",
            "created_at",
        ]
        if obj is not None:
            fields.append("email")
        if obj is not None and obj.status != AccountInvitation.Status.PENDING:
            fields.append("expires_at")
        return fields

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        obj.email = normalize_account_email(obj.email)
        if not change:
            obj.issued_by = request.user
            obj.status = AccountInvitation.Status.PENDING
            obj.approved_by = None
            obj.approved_at = None
            obj.consumed_by = None
            obj.consumed_at = None
        super().save_model(request, obj, form, change)


@admin.action(description="Suspend selected accounts", permissions=["change"])
def suspend_accounts(modeladmin, request, queryset):
    _apply_onboarding(modeladmin, request, queryset, "suspend", "Suspended {count} account(s).")


@admin.action(description="Reactivate selected deactivated accounts", permissions=["change"])
def reactivate_accounts(modeladmin, request, queryset):
    _apply_onboarding(modeladmin, request, queryset, "reactivate", "Reactivated {count} account(s).")


@admin.action(description="Return selected deactivated accounts to approval", permissions=["change"])
def return_accounts_to_approval(modeladmin, request, queryset):
    _apply_onboarding(
        modeladmin,
        request,
        queryset,
        "return_to_approval",
        "Returned {count} account(s) to administrator approval.",
    )


def _apply_onboarding(modeladmin, request, queryset, method_name, success):
    changed = 0
    for onboarding in queryset:
        try:
            getattr(onboarding, method_name)(request.user)
        except PermissionDenied as exc:
            modeladmin.message_user(request, str(exc), level=messages.ERROR)
            return
        except ValidationError as exc:
            modeladmin.message_user(request, _validation_text(exc), level=messages.ERROR)
        else:
            changed += 1
    if changed:
        modeladmin.message_user(request, success.format(count=changed))


@admin.register(UserOnboarding)
class UserOnboardingAdmin(admin.ModelAdmin):
    list_display = ("user", "state", "email_verified", "updated_at")
    list_filter = ("state", "email_verified")
    search_fields = ("user__username", "user__email")
    readonly_fields = ("user", "state", "email_verified", "updated_at")
    actions = (suspend_accounts, reactivate_accounts, return_accounts_to_approval)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.unregister(Group)


@admin.register(Group)
class NexaGroupAdmin(admin.ModelAdmin):
    """Group contents are provisioned in code. The admin screen cannot change them."""

    readonly_fields = ("name", "permissions")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_actions(self, request):
        return {}


admin.site.unregister(User)


@admin.register(User)
class NexaUserAdmin(UserAdmin):
    """Keep account flags and business permissions out of the user form.

    Activation goes through onboarding. Permission grants stay on the
    ``grant_access`` command. Staff status is not a business-permission bypass.
    """

    readonly_fields = (
        "last_login",
        "date_joined",
        "email",
        "is_active",
        "is_staff",
        "is_superuser",
        "groups",
        "user_permissions",
    )

    def has_delete_permission(self, request, obj=None):
        return False


def _validation_text(exc):
    if getattr(exc, "messages", None):
        return " ".join(str(message) for message in exc.messages)
    return str(exc)
