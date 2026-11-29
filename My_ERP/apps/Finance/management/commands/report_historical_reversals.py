"""Print the read-only historical reversal report.

The command classifies candidate journals and orphaned Void originals.
It does not link, update, or create journal entries. It refuses to run
when the connected database name is the production database erp_db.
"""

import json

from django.core.management.base import BaseCommand, CommandError

from apps.Finance.reconciliation import (
    ProductionDatabaseRefused,
    assert_database_allowed,
    build_report,
)


class Command(BaseCommand):
    help = "Print a read-only report of historical journal reversals. Writes nothing."

    def handle(self, *args, **options):
        try:
            assert_database_allowed()
        except ProductionDatabaseRefused as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(build_report(), indent=2))
