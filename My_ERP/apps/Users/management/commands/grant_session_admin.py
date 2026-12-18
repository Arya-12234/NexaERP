from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Grant Users.revoke_user_sessions to one existing active staff account."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--username", required=True)

    def handle(self, *args, **options):
        email = (options["email"] or "").strip()
        username = (options["username"] or "").strip()
        if not email or not username or "*" in email or "*" in username:
            raise CommandError("A specific email and username are required. No changes made.")
        matches = list(User.objects.filter(email=email))
        if len(matches) != 1:
            raise CommandError("Email matched zero or several users. No changes made.")
        user = matches[0]
        if user.username != username:
            raise CommandError("Username does not match that email. No changes made.")
        if not user.is_active or not user.is_staff:
            raise CommandError("Session revocation requires an active staff account. No changes made.")
        try:
            content_type = ContentType.objects.get(app_label="Users", model="usersession")
            permission = Permission.objects.get(
                content_type=content_type,
                codename="revoke_user_sessions",
            )
        except (ContentType.DoesNotExist, Permission.DoesNotExist) as exc:
            raise CommandError("Users.revoke_user_sessions is not installed. No changes made.") from exc
        before_groups = set(user.groups.values_list("pk", flat=True))
        before_flags = (user.is_active, user.is_staff, user.is_superuser)
        before_permissions = set(user.user_permissions.values_list("pk", flat=True))
        if user.user_permissions.filter(pk=permission.pk).exists():
            self.stdout.write("already granted")
        else:
            user.user_permissions.add(permission)
            self.stdout.write("granted Users.revoke_user_sessions")
        user.refresh_from_db()
        if (user.is_active, user.is_staff, user.is_superuser) != before_flags:
            raise CommandError("Account flags changed. No changes should have been made.")
        if set(user.groups.values_list("pk", flat=True)) != before_groups:
            raise CommandError("Group membership changed. No changes should have been made.")
        added = set(user.user_permissions.values_list("pk", flat=True)) - before_permissions
        if added - {permission.pk}:
            raise CommandError("Another permission changed. No other permission should have been granted.")
