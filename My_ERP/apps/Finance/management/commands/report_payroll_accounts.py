"""Print a read-only verification of the payroll chart codes.

The command selects account rows and classifies them. It does not create,
rename, activate, deactivate, or delete accounts.

Settings identify the production database only by the default name ``erp_db``.
``DB_NAME`` can point that same configuration at a different database. There
is no environment flag that marks another name as disposable. This command
therefore refuses every database name except ``test_erp_db``, the name Django
builds for the disposable test database when the configured name is
``erp_db``. There is no override flag.
"""

import json
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.Finance.models import Account

PRODUCTION_DATABASE_NAME = "erp_db"
DISPOSABLE_DATABASE_NAME = "test_erp_db"
ACCOUNT_TABLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*$")

FINDING_MISSING = "missing"
FINDING_INACTIVE = "inactive"
FINDING_WRONG_TYPE = "wrong-type"
FINDING_NAME_MISMATCH = "name-mismatch"
FINDING_SAME_NAME = "same-name/different-code"

EXPECTED_PAYROLL_ACCOUNTS = (
    ("5100", "Salaries & Wages", "Expense"),
    ("6000", "Employer NSSF Expense", "Expense"),
    ("6100", "Employer Housing Levy Expense", "Expense"),
    ("2300", "PAYE Payable", "Liability"),
    ("2400", "NSSF Payable", "Liability"),
    ("2700", "SHIF Payable", "Liability"),
    ("2800", "Housing Levy Payable", "Liability"),
    ("2100", "Accrued Salaries Payable", "Liability"),
    ("2500", "NHIF Payable", "Liability"),
)

NHIF_CODE = "2500"
SHIF_CODE = "2700"


class PayrollAccountReportRefused(Exception):
    """Raised before any account query when the database is not disposable."""


def configured_database_name():
    return connection.settings_dict.get("NAME")


def assert_payroll_report_database(name=None):
    """Refuse production and every database name other than the disposable test database."""
    if name is None:
        name = configured_database_name()
    if name == PRODUCTION_DATABASE_NAME:
        raise PayrollAccountReportRefused("Refusing to read production database erp_db.")
    if name != DISPOSABLE_DATABASE_NAME:
        raise PayrollAccountReportRefused(
            "Refusing to read a database that is not the disposable test database "
            "test_erp_db."
        )
    engine = connection.settings_dict.get("ENGINE")
    if engine != "django.db.backends.postgresql":
        raise PayrollAccountReportRefused("Refusing to run on a non-PostgreSQL database.")
    if ACCOUNT_TABLE_NAME.fullmatch(Account._meta.db_table) is None:
        raise PayrollAccountReportRefused("Unexpected account table name.")
    return name


def _set_default_transaction_read_only(enabled):
    statement = (
        "SET default_transaction_read_only TO on"
        if enabled
        else "SET default_transaction_read_only TO off"
    )
    with connection.cursor() as cursor:
        cursor.execute(statement)


def _account_rows(cursor):
    codes = tuple(code for code, _name, _account_type in EXPECTED_PAYROLL_ACCOUNTS)
    names = tuple(name for _code, name, _account_type in EXPECTED_PAYROLL_ACCOUNTS)
    table = connection.ops.quote_name(Account._meta.db_table)
    cursor.execute(
        "SELECT id, code, name, account_type, is_active "
        f"FROM {table} "
        "WHERE code IN %s OR name IN %s "
        "ORDER BY id",
        (codes, names),
    )
    rows = []
    for account_id, code, name, account_type, is_active in cursor.fetchall():
        rows.append({
            "id": account_id,
            "code": code,
            "name": name,
            "account_type": account_type,
            "is_active": bool(is_active),
        })
    return rows


def _findings_for_code(matches, expected_name, expected_type):
    if not matches:
        return [FINDING_MISSING]
    findings = []
    if any(not row["is_active"] for row in matches):
        findings.append(FINDING_INACTIVE)
    if any(row["account_type"] != expected_type for row in matches):
        findings.append(FINDING_WRONG_TYPE)
    if any(row["name"] != expected_name for row in matches):
        findings.append(FINDING_NAME_MISMATCH)
    return findings


def _classify(rows):
    by_code = {}
    for row in rows:
        by_code.setdefault(row["code"], []).append(row)

    accounts = []
    same_name = []
    for code, expected_name, expected_type in EXPECTED_PAYROLL_ACCOUNTS:
        matches = by_code.get(code, [])
        accounts.append({
            "code": code,
            "expected_name": expected_name,
            "expected_type": expected_type,
            "rows": matches,
            "findings": _findings_for_code(matches, expected_name, expected_type),
        })
        others = [
            row for row in rows
            if row["name"] == expected_name and row["code"] != code
        ]
        if others:
            same_name.append({
                "finding": FINDING_SAME_NAME,
                "expected_code": code,
                "expected_name": expected_name,
                "rows": others,
            })

    shif_rows = next(item["rows"] for item in accounts if item["code"] == SHIF_CODE)
    nhif_rows = next(item["rows"] for item in accounts if item["code"] == NHIF_CODE)
    return {
        "accounts": accounts,
        "same_name_different_code": same_name,
        "nhif_shif_separate": (
            all(row["code"] != NHIF_CODE for row in shif_rows)
            and all(row["code"] != SHIF_CODE for row in nhif_rows)
        ),
    }


def build_payroll_account_report():
    """Select and classify payroll accounts. Raises before querying when refused."""
    database_name = assert_payroll_report_database()
    if connection.in_atomic_block:
        raise PayrollAccountReportRefused(
            "Refusing to run inside an existing transaction."
        )

    _set_default_transaction_read_only(True)
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SHOW transaction_read_only")
                read_only = cursor.fetchone()[0] == "on"
                if not read_only:
                    raise PayrollAccountReportRefused(
                        "Database transaction is not read-only."
                    )
                classified = _classify(_account_rows(cursor))
    finally:
        _set_default_transaction_read_only(False)

    return {
        "read_only": True,
        "database_name": database_name,
        "transaction_read_only": True,
        "writes": 0,
        **classified,
    }


class Command(BaseCommand):
    help = "Print a read-only payroll account verification report. Writes nothing."

    def handle(self, *args, **options):
        try:
            report = build_payroll_account_report()
        except PayrollAccountReportRefused as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(report, indent=2))
