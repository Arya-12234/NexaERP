from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError

from apps.Users.permissions import BUNDLES, PERMISSION_TARGETS


class Command(BaseCommand):
    help = "Grant, revoke, or show one user's direct NexaERP permissions. Does not assign every user."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--username", required=True)
        parser.add_argument("--permission", default="")
        parser.add_argument("--bundle", default="")
        parser.add_argument("--revoke", action="store_true")
        parser.add_argument("--show", action="store_true")

    def handle(self, *args, **options):
        email = (options["email"] or "").strip()
        username = (options["username"] or "").strip()
        permission = (options["permission"] or "").strip()
        bundle = (options["bundle"] or "").strip()
        show = options["show"]
        revoke = options["revoke"]

        if not email or not username or "*" in email or "*" in username:
            raise CommandError("A specific email and username are required. No changes made.")
        if show and (permission or bundle or revoke):
            raise CommandError("--show only displays permissions. No changes made.")
        if permission and bundle:
            raise CommandError("Pass one permission or one bundle, not both. No changes made.")
        if not show and not permission and not bundle:
            raise CommandError("Pass one permission, one bundle, or --show. No changes made.")

        labels = ()
        if permission:
            if "*" in permission or permission not in PERMISSION_TARGETS:
                raise CommandError("That permission cannot be granted by this command. No changes made.")
            labels = (permission,)
        elif bundle:
            if bundle not in BUNDLES:
                raise CommandError("Unknown bundle. No changes made.")
            labels = BUNDLES[bundle]

        user = self._one_user(email, username)
        before = self._describe(user)
        self.stdout.write(f"before {before}")
        if show:
            self.stdout.write("show made no changes")
            return

        perm_objects = self._permission_rows(labels)
        if revoke:
            user.user_permissions.remove(*perm_objects)
        else:
            user.user_permissions.add(*perm_objects)
        user = User.objects.get(pk=user.pk)
        self.stdout.write(f"after {self._describe(user)}")

    def _one_user(self, email, username):
        matches = list(User.objects.filter(email=email))
        if len(matches) != 1:
            raise CommandError("Email matched zero or several users. No changes made.")
        user = matches[0]
        if user.username != username:
            raise CommandError("Username does not match that email. No changes made.")
        return user

    def _permission_rows(self, labels):
        rows = []
        missing = []
        for label in labels:
            app_label, model = PERMISSION_TARGETS[label]
            codename = label.split(".", 1)[1]
            try:
                content_type = ContentType.objects.get(app_label=app_label, model=model)
                rows.append(Permission.objects.get(content_type=content_type, codename=codename))
            except (ContentType.DoesNotExist, Permission.DoesNotExist):
                missing.append(label)
        if missing:
            raise CommandError("One or more permission rows are not installed. No changes made.")
        return rows

    def _describe(self, user):
        direct = sorted(
            f"{perm.content_type.app_label}.{perm.codename}"
            for perm in user.user_permissions.select_related("content_type")
        )
        listed = ",".join(direct) if direct else "(none)"
        return (
            f"id={user.pk} username={user.username} email={user.email} "
            f"is_superuser={user.is_superuser} permissions={listed}"
        )
