from django.core.management.base import BaseCommand, CommandError

from apps.Users.roles import sync_managed_groups


class Command(BaseCommand):
    help = "Create or update the six managed business groups. Other groups are left unchanged."

    def handle(self, *args, **options):
        try:
            names = sync_managed_groups()
        except LookupError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write("managed groups: " + ", ".join(names))
