from django.core.management.base import BaseCommand

from apps.Users.business_admin import grant_business_admin


class Command(BaseCommand):
    help = (
        "Grant the business_administrator role to one existing account. "
        "Does not create a superuser and does not assign the six operational roles."
    )

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True)
        parser.add_argument("--username", required=True)

    def handle(self, *args, **options):
        email = (options["email"] or "").strip()
        username = (options["username"] or "").strip()
        before, after, changed = grant_business_admin(email=email, username=username)
        self.stdout.write(f"before {before}")
        self.stdout.write(f"after {after}")
        if changed:
            self.stdout.write("granted business_administrator")
        else:
            self.stdout.write("already granted")
