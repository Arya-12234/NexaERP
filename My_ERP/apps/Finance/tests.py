import threading
import time
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.admin.sites import AdminSite
from django.core.exceptions import ValidationError as ModelValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test import RequestFactory, TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from apps.Finance.admin import JournalEntryAdmin, JournalLineInline
from apps.Finance.models import Account, JournalEntry, JournalLine
from apps.Finance.reconciliation import (
    ALREADY_LINKED,
    AMBIGUOUS,
    HIGH_CONFIDENCE,
    UNMATCHED,
    ProductionDatabaseRefused,
    assert_database_allowed,
    build_report,
)
from apps.Users.tests import assert_protected, grant, make_user

ENDPOINTS = [
    ("get", "/api/finance/accounts/", ("Finance.view_account",)),
    ("post", "/api/finance/accounts/", ("Finance.add_account",)),
    ("get", "/api/finance/accounts/999999/", ("Finance.view_account",)),
    ("put", "/api/finance/accounts/999999/", ("Finance.change_account",)),
    ("delete", "/api/finance/accounts/999999/", ("Finance.delete_account",)),
    ("get", "/api/finance/journal-entries/", ("Finance.view_journalentry",)),
    ("post", "/api/finance/journal-entries/", ("Finance.add_journalentry",)),
    ("get", "/api/finance/journal-entries/999999/", ("Finance.view_journalentry",)),
    ("post", "/api/finance/journal-entries/999999/post/", ("Finance.post_journal",)),
    ("post", "/api/finance/journal-entries/999999/void/", ("Finance.void_journal",)),
    ("get", "/api/finance/trial-balance/", ("Finance.view_account",)),
]


def seal_journal(entry, status):
    """Move a draft fixture to a later status after its lines exist."""
    if status == JournalEntry.Status.DRAFT:
        return entry
    if status == JournalEntry.Status.POSTED:
        JournalEntry.objects.filter(pk=entry.pk).update(
            status=status,
            posted_at=timezone.now(),
        )
        entry.refresh_from_db()
        return entry
    if status == JournalEntry.Status.VOID:
        return force_historical_status(entry, status)
    JournalEntry.objects.filter(pk=entry.pk).update(status=status)
    entry.refresh_from_db()
    return entry


def force_historical_status(entry, status):
    """Load a posted shape the lifecycle no longer accepts.

    The historical report still classifies one-line posted journals that
    already exist. New writes cannot create that shape. Replica mode skips
    the guard for this one status update, then normal checks resume.
    """
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL session_replication_role = replica")
        cursor.execute(
            'UPDATE "Finance_journalentry" SET status = %s WHERE id = %s',
            [status, entry.pk],
        )
        cursor.execute("SET LOCAL session_replication_role = origin")
    entry.refresh_from_db()
    return entry


def balanced_entry(status):
    debit_account = Account.objects.create(code=f"D{Account.objects.count()}", name="Cash", account_type="Asset")
    credit_account = Account.objects.create(code=f"C{Account.objects.count()}", name="Revenue", account_type="Revenue")
    entry = JournalEntry.objects.create(
        date=date(2026, 3, 1),
        description="Fixture entry",
        status=JournalEntry.Status.DRAFT,
    )
    JournalLine.objects.create(entry=entry, account=debit_account, debit=Decimal("15.00"))
    JournalLine.objects.create(entry=entry, account=credit_account, credit=Decimal("15.00"))
    return seal_journal(entry, status)


class FinanceEndpointPermissionTests(TestCase):
    def test_every_protected_finance_endpoint(self):
        for method, url, perms in ENDPOINTS:
            with self.subTest(method=method, url=url):
                assert_protected(self, method, url, perms)

    def test_rejected_post_and_void_do_not_write(self):
        draft = balanced_entry(JournalEntry.Status.DRAFT)
        posted = balanced_entry(JournalEntry.Status.POSTED)
        journal_count = JournalEntry.objects.count()
        line_count = JournalLine.objects.count()
        denied = APIClient()
        denied.force_authenticate(user=grant(make_user(), "Finance.view_account"))
        for client in (APIClient(), denied):
            post_response = client.post(f"/api/finance/journal-entries/{draft.pk}/post/", {}, format="json")
            void_response = client.post(f"/api/finance/journal-entries/{posted.pk}/void/", {}, format="json")
            self.assertIn(post_response.status_code, (401, 403))
            self.assertIn(void_response.status_code, (401, 403))
        draft.refresh_from_db()
        posted.refresh_from_db()
        self.assertEqual(draft.status, JournalEntry.Status.DRAFT)
        self.assertIsNone(draft.posted_at)
        self.assertEqual(posted.status, JournalEntry.Status.POSTED)
        staff = make_user()
        staff.is_staff = True
        staff.save(update_fields=["is_staff"])
        staff_client = APIClient()
        staff_client.force_authenticate(user=staff)
        staff_response = staff_client.post(
            f"/api/finance/journal-entries/{draft.pk}/post/",
            {},
            format="json",
        )
        self.assertEqual(staff_response.status_code, 403)
        draft.refresh_from_db()
        self.assertEqual(draft.status, JournalEntry.Status.DRAFT)
        self.assertEqual(JournalEntry.objects.count(), journal_count)
        self.assertEqual(JournalLine.objects.count(), line_count)

    def test_permitted_user_and_superuser_can_post_and_void(self):
        for superuser in (False, True):
            with self.subTest(superuser=superuser):
                draft = balanced_entry(JournalEntry.Status.DRAFT)
                posted = balanced_entry(JournalEntry.Status.POSTED)
                poster = make_user(superuser=superuser)
                voider = poster if superuser else make_user()
                if not superuser:
                    poster = grant(poster, "Finance.post_journal")
                    voider = grant(voider, "Finance.void_journal")
                post_client = APIClient()
                post_client.force_authenticate(user=poster)
                void_client = APIClient()
                void_client.force_authenticate(user=voider)
                post_response = post_client.post(f"/api/finance/journal-entries/{draft.pk}/post/", {}, format="json")
                void_response = void_client.post(f"/api/finance/journal-entries/{posted.pk}/void/", {}, format="json")
                self.assertEqual(post_response.status_code, 200, getattr(post_response, "data", None))
                self.assertEqual(void_response.status_code, 200, getattr(void_response, "data", None))
                draft.refresh_from_db()
                posted.refresh_from_db()
                self.assertEqual(draft.status, JournalEntry.Status.POSTED)
                self.assertEqual(posted.status, JournalEntry.Status.VOID)


def line_rows(entry):
    return list(entry.lines.order_by("id").values_list("account_id", "debit", "credit"))


class FinanceJournalIntegrityTests(TestCase):
    def setUp(self):
        self.user = grant(
            make_user(),
            "Finance.view_account",
            "Finance.post_journal",
            "Finance.void_journal",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def trial_balance(self):
        response = self.client.get("/api/finance/trial-balance/")
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))
        return response.data

    def test_posting_and_voiding_restore_pre_post_balances(self):
        asset = Account.objects.create(code="INT-CASH", name="Integrity Cash", account_type="Asset")
        revenue = Account.objects.create(code="INT-REV", name="Integrity Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 3, 19),
            description="Integrity entry",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("15.00"))
        original_lines = line_rows(entry)
        asset_before = asset.balance
        revenue_before = revenue.balance
        trial_before = self.trial_balance()

        posted = self.client.post(f"/api/finance/journal-entries/{entry.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, getattr(posted, "data", None))
        entry.refresh_from_db()
        asset.refresh_from_db()
        revenue.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertIsNotNone(entry.posted_at)
        self.assertEqual(asset.balance, Decimal(asset_before) + Decimal("15.00"))
        self.assertEqual(revenue.balance, Decimal(revenue_before) + Decimal("15.00"))
        trial_posted = self.trial_balance()
        self.assertEqual(Decimal(trial_posted["total_debit"]), Decimal(trial_before["total_debit"]) + Decimal("15.00"))
        self.assertEqual(Decimal(trial_posted["total_credit"]), Decimal(trial_before["total_credit"]) + Decimal("15.00"))
        self.assertTrue(trial_posted["balanced"])
        posted_rows = {row["code"]: row for row in trial_posted["accounts"]}
        self.assertEqual(Decimal(posted_rows["INT-CASH"]["debit"]), Decimal("15.00"))
        self.assertEqual(Decimal(posted_rows["INT-CASH"]["credit"]), Decimal("0.00"))
        self.assertEqual(Decimal(posted_rows["INT-REV"]["debit"]), Decimal("0.00"))
        self.assertEqual(Decimal(posted_rows["INT-REV"]["credit"]), Decimal("15.00"))

        voided = self.client.post(f"/api/finance/journal-entries/{entry.pk}/void/", {}, format="json")
        self.assertEqual(voided.status_code, 200, getattr(voided, "data", None))
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.VOID)
        self.assertEqual(line_rows(entry), original_lines)
        reversals = JournalEntry.objects.filter(notes=f"Auto-reversing entry for {entry.reference}")
        self.assertEqual(reversals.count(), 1)
        reversal = reversals.get()
        self.assertEqual(reversal.description, "VOID: Integrity entry")
        self.assertEqual(reversal.source, JournalEntry.Source.SYSTEM)
        self.assertEqual(reversal.date, entry.date)
        self.assertEqual(reversal.reverses_id, entry.pk)
        reversed_lines = line_rows(reversal)
        self.assertEqual(
            reversed_lines,
            [(account_id, credit, debit) for account_id, debit, credit in original_lines],
        )

        with self.subTest("reversal is posted and timestamped"):
            self.assertEqual(reversal.status, JournalEntry.Status.POSTED)
            self.assertIsNotNone(reversal.posted_at)

        with self.subTest("balances return to their pre-post values"):
            asset.refresh_from_db()
            revenue.refresh_from_db()
            trial_voided = self.trial_balance()
            self.assertEqual(asset.balance, asset_before)
            self.assertEqual(revenue.balance, revenue_before)
            self.assertEqual(Decimal(trial_voided["total_debit"]), Decimal(trial_before["total_debit"]))
            self.assertEqual(Decimal(trial_voided["total_credit"]), Decimal(trial_before["total_credit"]))
            self.assertTrue(trial_voided["balanced"])

        asset.refresh_from_db()
        revenue.refresh_from_db()
        balances_after_void = (asset.balance, revenue.balance)
        trial_after_void = self.trial_balance()
        again = self.client.post(f"/api/finance/journal-entries/{entry.pk}/void/", {}, format="json")
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.data["detail"], "Only posted entries can be voided.")
        entry.refresh_from_db()
        asset.refresh_from_db()
        revenue.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.VOID)
        self.assertEqual(line_rows(entry), original_lines)
        self.assertEqual(JournalEntry.objects.filter(notes__startswith="Auto-reversing entry for").count(), 1)
        self.assertEqual((asset.balance, revenue.balance), balances_after_void)
        trial_after_repeat = self.trial_balance()
        self.assertEqual(Decimal(trial_after_repeat["total_debit"]), Decimal(trial_after_void["total_debit"]))
        self.assertEqual(Decimal(trial_after_repeat["total_credit"]), Decimal(trial_after_void["total_credit"]))

    def test_failed_reversal_rolls_back_the_void(self):
        asset = Account.objects.create(code="ROLL-CASH", name="Rollback Cash", account_type="Asset")
        revenue = Account.objects.create(code="ROLL-REV", name="Rollback Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 3, 19),
            description="Rollback entry",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("15.00"))
        posted = self.client.post(f"/api/finance/journal-entries/{entry.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, getattr(posted, "data", None))
        entry.refresh_from_db()
        posted_at = entry.posted_at
        original_lines = line_rows(entry)

        with patch(
            "apps.Finance.views.JournalLine.objects.create",
            side_effect=RuntimeError("induced reversal failure"),
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(f"/api/finance/journal-entries/{entry.pk}/void/", {}, format="json")

        entry.refresh_from_db()
        asset.refresh_from_db()
        revenue.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertEqual(entry.posted_at, posted_at)
        self.assertEqual(line_rows(entry), original_lines)
        self.assertFalse(
            JournalEntry.objects.filter(notes__startswith=JournalEntry.VOID_REVERSAL_NOTE_PREFIX).exists()
        )
        self.assertEqual(asset.balance, Decimal("15.00"))
        self.assertEqual(revenue.balance, Decimal("15.00"))
        trial = self.trial_balance()
        self.assertEqual(Decimal(trial["total_debit"]), Decimal("15.00"))
        self.assertEqual(Decimal(trial["total_credit"]), Decimal("15.00"))

    def test_posted_journal_with_reversal_note_text_still_affects_balances(self):
        asset = Account.objects.create(code="NOTE-CASH", name="Note Cash", account_type="Asset")
        revenue = Account.objects.create(code="NOTE-REV", name="Note Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 3, 19),
            description="Ordinary entry",
            notes="Auto-reversing entry for JE-999999",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("15.00"))
        response = self.client.post(f"/api/finance/journal-entries/{entry.pk}/post/", {}, format="json")
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))
        asset.refresh_from_db()
        revenue.refresh_from_db()
        self.assertIsNone(entry.reverses_id)
        self.assertEqual(asset.balance, Decimal("15.00"))
        self.assertEqual(revenue.balance, Decimal("15.00"))
        trial = self.trial_balance()
        self.assertEqual(Decimal(trial["total_debit"]), Decimal("15.00"))
        self.assertEqual(Decimal(trial["total_credit"]), Decimal("15.00"))

    def test_voiding_a_reversal_does_not_create_a_chain(self):
        asset = Account.objects.create(code="CHAIN-CASH", name="Chain Cash", account_type="Asset")
        revenue = Account.objects.create(code="CHAIN-REV", name="Chain Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 3, 19),
            description="Chain entry",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("15.00"))
        posted = self.client.post(f"/api/finance/journal-entries/{entry.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, getattr(posted, "data", None))
        voided = self.client.post(f"/api/finance/journal-entries/{entry.pk}/void/", {}, format="json")
        self.assertEqual(voided.status_code, 200, getattr(voided, "data", None))
        reversal = JournalEntry.objects.get(reverses=entry)
        balances = (asset.balance, revenue.balance)
        trial = self.trial_balance()

        again = self.client.post(f"/api/finance/journal-entries/{reversal.pk}/void/", {}, format="json")
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.data["detail"], "A reversal journal cannot be voided.")
        entry.refresh_from_db()
        reversal.refresh_from_db()
        asset.refresh_from_db()
        revenue.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.VOID)
        self.assertEqual(reversal.status, JournalEntry.Status.POSTED)
        self.assertEqual(reversal.reverses_id, entry.pk)
        self.assertEqual(JournalEntry.objects.filter(reverses__isnull=False).count(), 1)
        self.assertEqual((asset.balance, revenue.balance), balances)
        trial_after = self.trial_balance()
        self.assertEqual(Decimal(trial_after["total_debit"]), Decimal(trial["total_debit"]))
        self.assertEqual(Decimal(trial_after["total_credit"]), Decimal(trial["total_credit"]))

    def test_duplicate_reversal_is_rejected_by_the_view_and_the_database(self):
        asset = Account.objects.create(code="DUP-CASH", name="Duplicate Cash", account_type="Asset")
        revenue = Account.objects.create(code="DUP-REV", name="Duplicate Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 3, 19),
            description="Duplicate entry",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("15.00"))
        posted = self.client.post(f"/api/finance/journal-entries/{entry.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, getattr(posted, "data", None))
        entry.refresh_from_db()
        JournalEntry.objects.create(
            date=entry.date,
            description="Existing reversal",
            reverses=entry,
        )
        response = self.client.post(f"/api/finance/journal-entries/{entry.pk}/void/", {}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["detail"], "This entry has already been reversed.")
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertEqual(JournalEntry.objects.filter(reverses=entry).count(), 1)
        self.assertEqual(asset.balance, Decimal("15.00"))

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                JournalEntry.objects.create(
                    date=entry.date,
                    description="Second reversal",
                    reverses=entry,
                )
        self.assertEqual(JournalEntry.objects.filter(reverses=entry).count(), 1)

    def test_api_create_cannot_set_reverses(self):
        asset = Account.objects.create(code="FORGE-CASH", name="Forge Cash", account_type="Asset")
        revenue = Account.objects.create(code="FORGE-REV", name="Forge Revenue", account_type="Revenue")
        original = JournalEntry.objects.create(
            date=date(2026, 3, 19),
            description="Original",
            status=JournalEntry.Status.DRAFT,
        )
        creator = grant(make_user(), "Finance.add_journalentry")
        client = APIClient()
        client.force_authenticate(user=creator)
        response = client.post(
            "/api/finance/journal-entries/",
            {
                "date": "2026-03-19",
                "description": "Forged reversal",
                "notes": "Auto-reversing entry for JE-000001",
                "reverses": original.pk,
                "lines": [
                    {"account": asset.pk, "debit": "15.00", "credit": "0.00"},
                    {"account": revenue.pk, "debit": "0.00", "credit": "15.00"},
                ],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, getattr(response, "data", None))
        created = JournalEntry.objects.get(pk=response.data["id"])
        self.assertIsNone(created.reverses_id)
        self.assertEqual(created.status, JournalEntry.Status.DRAFT)
        self.assertEqual(JournalEntry.objects.filter(reverses=original).count(), 0)

    def test_posted_journal_admin_cannot_change_status_amounts_or_reverses(self):
        asset = Account.objects.create(code="ADM-CASH", name="Admin Cash", account_type="Asset")
        revenue = Account.objects.create(code="ADM-REV", name="Admin Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 3, 19),
            description="Admin entry",
            status=JournalEntry.Status.DRAFT,
        )
        line = JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"), credit=Decimal("0.00"))
        JournalLine.objects.create(entry=entry, account=revenue, debit=Decimal("0.00"), credit=Decimal("15.00"))
        seal_journal(entry, JournalEntry.Status.POSTED)
        request = RequestFactory().get("/admin/finance/journalentry/")
        request.user = make_user(superuser=True)
        entry_admin = JournalEntryAdmin(JournalEntry, AdminSite())
        inline = JournalLineInline(JournalEntry, entry_admin.admin_site)
        posted_fields = entry_admin.get_readonly_fields(request, entry)
        self.assertIn("reverses", posted_fields)
        self.assertIn("status", posted_fields)
        draft = JournalEntry.objects.create(
            date=date(2026, 3, 19),
            description="Draft admin entry",
            status=JournalEntry.Status.DRAFT,
        )
        draft_fields = entry_admin.get_readonly_fields(request, draft)
        self.assertIn("reverses", draft_fields)
        self.assertNotIn("status", draft_fields)
        self.assertFalse(inline.has_add_permission(request, entry))
        self.assertFalse(inline.has_delete_permission(request, entry))
        self.assertIn("debit", inline.get_readonly_fields(request, line))
        self.assertIn("credit", inline.get_readonly_fields(request, line))
        self.assertIn("debit", inline.get_readonly_fields(request, entry))
        self.assertIn("date", posted_fields)
        self.assertIn("description", posted_fields)
        self.assertNotIn("date", draft_fields)
        entry.description = "Changed after posting"
        with self.assertRaises(ModelValidationError):
            entry.save()
        entry.refresh_from_db()
        self.assertEqual(entry.description, "Admin entry")
        line.debit = Decimal("20.00")
        with self.assertRaises(ModelValidationError):
            line.save()
        line.refresh_from_db()
        self.assertEqual(line.debit, Decimal("15.00"))
        self.assertFalse(entry_admin.has_delete_permission(request, entry))
        self.assertTrue(entry_admin.has_delete_permission(request, draft))

    def test_posting_rejects_invalid_entries_without_changing_state(self):
        cases = (
            ("unbalanced", self.unbalanced_entry(), "Entry is not balanced. Debits: 15.00, Credits: 10.00"),
            ("fewer than two lines", self.short_entry(), "A journal entry must have at least 2 lines."),
            ("already posted", None, "This entry has already been posted."),
            ("voided", self.voided_entry(), "Cannot post a voided entry."),
        )
        posted_entry, posted_at, posted_lines, posted_balances = self.posted_entry()
        built = {
            "unbalanced": cases[0][1],
            "fewer than two lines": cases[1][1],
            "already posted": posted_entry,
            "voided": cases[3][1],
        }
        messages = {name: message for name, _entry, message in cases}
        for name, entry in built.items():
            with self.subTest(case=name):
                before_lines = line_rows(entry)
                before_status = entry.status
                before_posted_at = entry.posted_at
                accounts = list(Account.objects.filter(journal_lines__entry=entry).distinct())
                before_balances = {account.pk: account.balance for account in accounts}
                before_reversals = JournalEntry.objects.filter(source=JournalEntry.Source.SYSTEM).count()
                before_journals = JournalEntry.objects.count()
                before_line_count = JournalLine.objects.count()
                response = self.client.post(f"/api/finance/journal-entries/{entry.pk}/post/", {}, format="json")
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data["detail"], messages[name])
                entry.refresh_from_db()
                self.assertEqual(entry.status, before_status)
                self.assertEqual(entry.posted_at, before_posted_at)
                self.assertEqual(line_rows(entry), before_lines)
                for account in accounts:
                    account.refresh_from_db()
                    self.assertEqual(account.balance, before_balances[account.pk])
                self.assertEqual(JournalEntry.objects.filter(source=JournalEntry.Source.SYSTEM).count(), before_reversals)
                self.assertEqual(JournalEntry.objects.count(), before_journals)
                self.assertEqual(JournalLine.objects.count(), before_line_count)
        posted_entry.refresh_from_db()
        self.assertEqual(posted_entry.posted_at, posted_at)
        self.assertEqual(line_rows(posted_entry), posted_lines)
        for account, balance in posted_balances:
            account.refresh_from_db()
            self.assertEqual(account.balance, balance)

    def unbalanced_entry(self):
        asset = Account.objects.create(code="UNBAL-CASH", name="Unbalanced Cash", account_type="Asset")
        revenue = Account.objects.create(code="UNBAL-REV", name="Unbalanced Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 3, 19),
            description="Unbalanced entry",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("10.00"))
        return entry

    def short_entry(self):
        asset = Account.objects.create(code="SHORT-CASH", name="Short Cash", account_type="Asset")
        entry = JournalEntry.objects.create(
            date=date(2026, 3, 19),
            description="Short entry",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"))
        return entry

    def voided_entry(self):
        asset = Account.objects.create(code="VOID-CASH", name="Void Cash", account_type="Asset")
        revenue = Account.objects.create(code="VOID-REV", name="Void Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 3, 19),
            description="Already void",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("15.00"))
        return seal_journal(entry, JournalEntry.Status.VOID)

    def posted_entry(self):
        asset = Account.objects.create(code="POST-CASH", name="Posted Cash", account_type="Asset")
        revenue = Account.objects.create(code="POST-REV", name="Posted Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 3, 19),
            description="Posted entry",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("15.00"))
        response = self.client.post(f"/api/finance/journal-entries/{entry.pk}/post/", {}, format="json")
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))
        entry.refresh_from_db()
        asset.refresh_from_db()
        revenue.refresh_from_db()
        return entry, entry.posted_at, line_rows(entry), ((asset, asset.balance), (revenue, revenue.balance))


def ledger_snapshot():
    entries = list(
        JournalEntry.objects.order_by("id").values(
            "id",
            "reference",
            "date",
            "description",
            "source",
            "status",
            "notes",
            "reverses_id",
            "created_by_id",
            "created_at",
            "posted_at",
        )
    )
    lines = list(
        JournalLine.objects.order_by("id").values(
            "id",
            "entry_id",
            "account_id",
            "description",
            "debit",
            "credit",
        )
    )
    balances = [
        (account.id, str(Decimal(account.balance).quantize(Decimal("0.01"))))
        for account in Account.objects.order_by("id")
    ]
    return {"entries": entries, "lines": lines, "balances": balances}


class FinanceHistoricalReversalReportTests(TestCase):
    def setUp(self):
        self.seq = 0
        name = connection.settings_dict["NAME"]
        if name == "erp_db":
            raise AssertionError("Refusing to run against production database erp_db")
        self.assertEqual(name, "test_erp_db")

    def accounts(self):
        self.seq += 1
        asset = Account.objects.create(
            code=f"R{self.seq}C",
            name=f"Cash {self.seq}",
            account_type="Asset",
        )
        revenue = Account.objects.create(
            code=f"R{self.seq}R",
            name=f"Revenue {self.seq}",
            account_type="Revenue",
        )
        return asset, revenue

    def make_original(self, asset, revenue, **overrides):
        values = {
            "date": date(2026, 4, 1),
            "description": "Sale",
            "source": JournalEntry.Source.MANUAL,
            "status": JournalEntry.Status.VOID,
            "notes": "",
            "reverses": None,
        }
        values.update(overrides)
        requested_status = values["status"]
        values["status"] = JournalEntry.Status.DRAFT
        entry = JournalEntry.objects.create(**values)
        JournalLine.objects.create(
            entry=entry,
            account=asset,
            description="",
            debit=Decimal("15.00"),
            credit=Decimal("0.00"),
        )
        JournalLine.objects.create(
            entry=entry,
            account=revenue,
            description="",
            debit=Decimal("0.00"),
            credit=Decimal("15.00"),
        )
        if requested_status != JournalEntry.Status.DRAFT:
            force_historical_status(entry, requested_status)
        entry.refresh_from_db()
        return entry

    def make_candidate(self, original, asset, revenue, **overrides):
        swap = overrides.pop("swap", True)
        reverse_order = overrides.pop("reverse_order", False)
        second_account = overrides.pop("second_account", revenue)
        omit_second_line = overrides.pop("omit_second_line", False)
        amount = overrides.pop("amount", Decimal("15.00"))
        line_description = overrides.pop("line_description", "")
        values = {
            "date": original.date,
            "description": f"VOID: {original.description}",
            "source": JournalEntry.Source.SYSTEM,
            "status": JournalEntry.Status.POSTED,
            "notes": f"{JournalEntry.VOID_REVERSAL_NOTE_PREFIX}{original.reference}",
            "posted_at": None,
            "reverses": None,
        }
        values.update(overrides)
        requested_status = values["status"]
        values["status"] = JournalEntry.Status.DRAFT
        entry = JournalEntry.objects.create(**values)
        if swap:
            first = {
                "account": asset,
                "debit": Decimal("0.00"),
                "credit": amount,
                "description": line_description,
            }
            second = {
                "account": second_account,
                "debit": amount,
                "credit": Decimal("0.00"),
                "description": line_description,
            }
        else:
            first = {
                "account": asset,
                "debit": amount,
                "credit": Decimal("0.00"),
                "description": line_description,
            }
            second = {
                "account": second_account,
                "debit": Decimal("0.00"),
                "credit": amount,
                "description": line_description,
            }
        ordered = [second, first] if reverse_order and not omit_second_line else [first]
        if not omit_second_line and not reverse_order:
            ordered.append(second)
        for line in ordered:
            JournalLine.objects.create(entry=entry, **line)
        if requested_status != JournalEntry.Status.DRAFT:
            return force_historical_status(entry, requested_status)
        entry.refresh_from_db()
        return entry

    def run_report(self):
        before = ledger_snapshot()
        with CaptureQueriesContext(connection) as captured:
            report = build_report()
        after = ledger_snapshot()
        self.assertEqual(before, after)
        for query in captured.captured_queries:
            statement = query["sql"].lstrip().upper()
            self.assertTrue(statement.startswith("SELECT"), statement)
            self.assertNotIn("FOR UPDATE", statement)
        self.assertEqual(report["database_name"], "test_erp_db")
        self.assertNotEqual(report["database_name"], "erp_db")
        self.assertTrue(report["read_only"])
        self.assertEqual(report["links_applied"], 0)
        return report

    def row(self, report, candidate_id):
        matches = [item for item in report["candidates"] if item["candidate_id"] == candidate_id]
        self.assertEqual(len(matches), 1)
        return matches[0]

    def test_exact_historical_pair_is_high_confidence_and_stays_unlinked(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        candidate = self.make_candidate(original, asset, revenue)

        report = self.run_report()
        again = self.run_report()
        row = self.row(report, candidate.id)

        self.assertEqual(row["classification"], HIGH_CONFIDENCE)
        self.assertEqual(row["reasons"], [])
        self.assertEqual(row["candidate_id"], candidate.id)
        self.assertEqual(row["original_id"], original.id)
        self.assertEqual(row["extracted_reference"], original.reference)
        self.assertEqual(row["candidate_notes"], f"Auto-reversing entry for {original.reference}")
        self.assertEqual(row["candidate_description"], "VOID: Sale")
        self.assertEqual(row["candidate_status"], JournalEntry.Status.POSTED)
        self.assertEqual(row["candidate_source"], JournalEntry.Source.SYSTEM)
        self.assertIsNone(row["candidate_posted_at"])
        self.assertIsNone(row["candidate_reverses_id"])
        self.assertEqual(row["original_status"], JournalEntry.Status.VOID)
        self.assertIsNone(row["original_reverses_id"])
        self.assertEqual(row["original_notes"], "")
        self.assertTrue(row["lines_exact_swap"])
        self.assertEqual(row["candidate_line_count"], 2)
        self.assertEqual(row["original_line_count"], 2)
        self.assertEqual(row["chain_ids"], sorted([original.id, candidate.id]))
        self.assertEqual(row["sibling_candidate_ids"], [])
        self.assertEqual(row["child_candidate_ids"], [])
        self.assertIsNone(row["existing_reversal_id"])
        self.assertEqual(row["line_pairs"][0]["candidate_account_id"], asset.id)
        self.assertEqual(row["line_pairs"][0]["original_account_id"], asset.id)
        self.assertEqual(row["line_pairs"][0]["candidate_debit"], "0.00")
        self.assertEqual(row["line_pairs"][0]["candidate_credit"], "15.00")
        self.assertEqual(row["line_pairs"][0]["original_debit"], "15.00")
        self.assertEqual(row["line_pairs"][0]["original_credit"], "0.00")
        self.assertEqual(row["line_pairs"][0]["candidate_line_description"], "")
        self.assertEqual(row["line_pairs"][1]["candidate_account_id"], revenue.id)
        self.assertEqual(row["line_pairs"][1]["candidate_debit"], "15.00")
        self.assertEqual(row["line_pairs"][1]["candidate_credit"], "0.00")
        self.assertEqual(len(row["report_checksum"]), 64)
        self.assertEqual(report["report_checksum"], again["report_checksum"])
        self.assertEqual(report["summary"][HIGH_CONFIDENCE], 1)
        self.assertEqual(report["orphaned_void_originals"], [])
        self.assertEqual(report["proposed_balance_effect"]["total_debit"], "15.00")
        self.assertEqual(report["proposed_balance_effect"]["total_credit"], "15.00")

        candidate.refresh_from_db()
        original.refresh_from_db()
        self.assertIsNone(candidate.reverses_id)
        self.assertEqual(original.status, JournalEntry.Status.VOID)
        self.assertEqual(candidate.status, JournalEntry.Status.POSTED)
        self.assertEqual(asset.balance, Decimal("-15.00"))
        self.assertEqual(revenue.balance, Decimal("-15.00"))

    def test_each_failed_check_is_not_high_confidence(self):
        cases = [
            ("posted_at", self.fail_posted_at, ["posted_at_populated"]),
            ("source", self.fail_source, ["source_not_system"]),
            ("description", self.fail_description, ["description_mismatch"]),
            ("date", self.fail_date, ["date_mismatch"]),
            ("created_at", self.fail_created_at, ["created_before_original"]),
            ("draft", self.fail_draft, ["status_not_posted"]),
            ("void_candidate", self.fail_void_candidate, ["status_not_posted"]),
            ("original_posted", self.fail_original_posted, ["original_not_void"]),
            ("amount", self.fail_amount, ["lines_not_exact_swap"]),
            ("line_description", self.fail_line_description, ["lines_not_exact_swap"]),
            ("line_order", self.fail_line_order, ["lines_not_exact_swap"]),
            ("line_account", self.fail_line_account, ["lines_not_exact_swap"]),
            ("line_count", self.fail_line_count, ["lines_not_exact_swap"]),
            ("original_notes", self.fail_original_notes, ["original_notes_use_prefix"]),
            ("reverses_elsewhere", self.fail_reverses_elsewhere, ["reverses_mismatch"]),
        ]
        for name, builder, reasons in cases:
            with self.subTest(check=name):
                candidate = builder()
                report = self.run_report()
                row = self.row(report, candidate.id)
                self.assertNotEqual(row["classification"], HIGH_CONFIDENCE)
                self.assertEqual(row["reasons"], reasons)
                self.assertIn(row["classification"], (AMBIGUOUS, UNMATCHED))
                stored_reverses = candidate.reverses_id
                candidate.refresh_from_db()
                self.assertEqual(candidate.reverses_id, stored_reverses)

    def fail_posted_at(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        return self.make_candidate(original, asset, revenue, posted_at=timezone.now())

    def fail_source(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        return self.make_candidate(original, asset, revenue, source=JournalEntry.Source.MANUAL)

    def fail_description(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        return self.make_candidate(original, asset, revenue, description="void: Sale")

    def fail_date(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        return self.make_candidate(original, asset, revenue, date=date(2026, 5, 2))

    def fail_created_at(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        candidate = self.make_candidate(
            original,
            asset,
            revenue,
            status=JournalEntry.Status.DRAFT,
        )
        JournalEntry.objects.filter(pk=candidate.pk).update(
            created_at=original.created_at - timedelta(seconds=1)
        )
        return force_historical_status(candidate, JournalEntry.Status.POSTED)

    def fail_draft(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        return self.make_candidate(original, asset, revenue, status=JournalEntry.Status.DRAFT)

    def fail_void_candidate(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        return self.make_candidate(original, asset, revenue, status=JournalEntry.Status.VOID)

    def fail_original_posted(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue, status=JournalEntry.Status.POSTED)
        return self.make_candidate(original, asset, revenue)

    def fail_amount(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        return self.make_candidate(original, asset, revenue, amount=Decimal("15.01"))

    def fail_line_description(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        return self.make_candidate(original, asset, revenue, line_description="fee")

    def fail_line_order(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        return self.make_candidate(original, asset, revenue, reverse_order=True)

    def fail_line_account(self):
        asset, revenue = self.accounts()
        other = Account.objects.create(code=f"R{self.seq}X", name="Other", account_type="Expense")
        original = self.make_original(asset, revenue)
        return self.make_candidate(original, asset, revenue, second_account=other)

    def fail_line_count(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        return self.make_candidate(original, asset, revenue, omit_second_line=True)

    def fail_original_notes(self):
        asset, revenue = self.accounts()
        original = self.make_original(
            asset,
            revenue,
            notes=f"{JournalEntry.VOID_REVERSAL_NOTE_PREFIX}JE-NO-SUCH",
        )
        return self.make_candidate(original, asset, revenue)

    def fail_reverses_elsewhere(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        other_asset, other_revenue = self.accounts()
        other = self.make_original(other_asset, other_revenue, description="Other sale")
        return self.make_candidate(original, asset, revenue, reverses=other)

    def test_unknown_self_and_empty_references_are_unmatched(self):
        asset, revenue = self.accounts()
        missing = self.make_candidate_without_original(
            asset,
            revenue,
            notes=f"{JournalEntry.VOID_REVERSAL_NOTE_PREFIX}JE-999999",
        )
        empty = self.make_candidate_without_original(
            asset,
            revenue,
            notes=JournalEntry.VOID_REVERSAL_NOTE_PREFIX,
        )
        self_entry = self.make_original(asset, revenue, status=JournalEntry.Status.DRAFT, description="Self")
        JournalEntry.objects.filter(pk=self_entry.pk).update(
            notes=f"{JournalEntry.VOID_REVERSAL_NOTE_PREFIX}{self_entry.reference}"
        )
        force_historical_status(self_entry, JournalEntry.Status.POSTED)

        report = self.run_report()
        self.assertEqual(self.row(report, missing.id)["classification"], UNMATCHED)
        self.assertEqual(self.row(report, missing.id)["reasons"], ["reference_not_found"])
        self.assertIsNone(self.row(report, missing.id)["original_id"])
        self.assertEqual(self.row(report, empty.id)["classification"], UNMATCHED)
        self.assertEqual(self.row(report, empty.id)["reasons"], ["empty_reference"])
        self.assertEqual(self.row(report, self_entry.id)["classification"], UNMATCHED)
        self.assertEqual(self.row(report, self_entry.id)["reasons"], ["self_reference"])
        for entry in (missing, empty, self_entry):
            entry.refresh_from_db()
            self.assertIsNone(entry.reverses_id)
        self.assertEqual(report["summary"][HIGH_CONFIDENCE], 0)
        self.assertEqual(report["proposed_balance_effect"]["accounts"], [])

    def make_candidate_without_original(self, asset, revenue, **overrides):
        values = {
            "date": date(2026, 4, 1),
            "description": "Ordinary sale",
            "source": JournalEntry.Source.MANUAL,
            "status": JournalEntry.Status.POSTED,
            "notes": "",
        }
        values.update(overrides)
        requested_status = values["status"]
        values["status"] = JournalEntry.Status.DRAFT
        entry = JournalEntry.objects.create(**values)
        JournalLine.objects.create(
            entry=entry, account=asset, debit=Decimal("15.00"), credit=Decimal("0.00"), description=""
        )
        JournalLine.objects.create(
            entry=entry, account=revenue, debit=Decimal("0.00"), credit=Decimal("15.00"), description=""
        )
        return seal_journal(entry, requested_status)

    def test_note_prefix_on_a_normal_posted_journal_still_affects_balances(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        candidate = self.make_candidate(
            original,
            asset,
            revenue,
            source=JournalEntry.Source.MANUAL,
            description="Ordinary entry",
            swap=False,
            posted_at=timezone.now(),
        )

        report = self.run_report()
        row = self.row(report, candidate.id)
        self.assertEqual(row["classification"], AMBIGUOUS)
        self.assertNotEqual(row["classification"], HIGH_CONFIDENCE)
        self.assertIn("lines_not_exact_swap", row["reasons"])
        self.assertIn("source_not_system", row["reasons"])
        self.assertEqual(report["proposed_balance_effect"]["accounts"], [])
        candidate.refresh_from_db()
        self.assertIsNone(candidate.reverses_id)
        self.assertEqual(asset.balance, Decimal("15.00"))
        self.assertEqual(revenue.balance, Decimal("15.00"))

    def test_near_match_is_ambiguous_and_void_original_stays_orphaned(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        candidate = self.make_candidate(
            original,
            asset,
            revenue,
            notes=f"{JournalEntry.VOID_REVERSAL_NOTE_PREFIX}{original.reference} extra",
        )

        report = self.run_report()
        row = self.row(report, candidate.id)
        self.assertEqual(row["classification"], AMBIGUOUS)
        self.assertEqual(row["reasons"], ["reference_near_match"])
        self.assertIsNone(row["original_id"])
        self.assertEqual(row["near_original_ids"], [original.id])
        orphans = report["orphaned_void_originals"]
        self.assertEqual([item["id"] for item in orphans], [original.id])
        self.assertEqual(orphans[0]["near_candidate_ids"], [candidate.id])
        self.assertEqual(orphans[0]["reasons"], ["no_exact_candidate"])
        candidate.refresh_from_db()
        original.refresh_from_db()
        self.assertIsNone(candidate.reverses_id)
        self.assertIsNone(original.reverses_id)
        self.assertEqual(original.status, JournalEntry.Status.VOID)

    def test_void_description_without_the_note_prefix_is_ignored(self):
        asset, revenue = self.accounts()
        entry = JournalEntry.objects.create(
            date=date(2026, 4, 1),
            description="VOID: Rent",
            source=JournalEntry.Source.SYSTEM,
            status=JournalEntry.Status.DRAFT,
            notes="Rent accrual",
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"), credit=Decimal("0.00"))
        JournalLine.objects.create(entry=entry, account=revenue, debit=Decimal("0.00"), credit=Decimal("15.00"))
        seal_journal(entry, JournalEntry.Status.POSTED)

        report = self.run_report()
        self.assertEqual(report["candidates"], [])
        self.assertEqual(report["orphaned_void_originals"], [])
        self.assertEqual(asset.balance, Decimal("15.00"))

    def test_inexact_prefix_text_is_ignored(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue, status=JournalEntry.Status.POSTED)
        lower = self.make_candidate(
            original,
            asset,
            revenue,
            notes=f"auto-reversing entry for {original.reference}",
            description="Lower case note",
            swap=False,
        )
        trimmed = self.make_candidate(
            original,
            asset,
            revenue,
            notes=f"Auto-reversing entry for{original.reference}",
            description="Missing space",
            swap=False,
        )

        report = self.run_report()
        candidate_ids = [row["candidate_id"] for row in report["candidates"]]
        self.assertNotIn(lower.id, candidate_ids)
        self.assertNotIn(trimmed.id, candidate_ids)
        self.assertEqual(report["summary"][HIGH_CONFIDENCE], 0)

    def test_duplicate_candidates_are_ambiguous(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        first = self.make_candidate(original, asset, revenue)
        second = self.make_candidate(original, asset, revenue)

        report = self.run_report()
        for candidate in (first, second):
            row = self.row(report, candidate.id)
            self.assertEqual(row["classification"], AMBIGUOUS)
            self.assertIn("duplicate_candidates", row["reasons"])
            self.assertIn("reversal_chain", row["reasons"])
            self.assertEqual(sorted(row["sibling_candidate_ids"]), sorted(
                [other.id for other in (first, second) if other.id != candidate.id]
            ))
            self.assertNotEqual(row["classification"], HIGH_CONFIDENCE)
            candidate.refresh_from_db()
            self.assertIsNone(candidate.reverses_id)
        self.assertEqual(report["summary"][HIGH_CONFIDENCE], 0)
        self.assertEqual(report["proposed_balance_effect"]["accounts"], [])
        self.assertEqual(asset.balance, Decimal("-30.00"))

    def test_reversal_chain_is_ambiguous(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        first = self.make_candidate(original, asset, revenue)
        second = self.make_candidate(first, asset, revenue, swap=False)

        report = self.run_report()
        first_row = self.row(report, first.id)
        second_row = self.row(report, second.id)
        self.assertEqual(first_row["classification"], AMBIGUOUS)
        self.assertIn("child_reversal", first_row["reasons"])
        self.assertIn("reversal_chain", first_row["reasons"])
        self.assertEqual(first_row["child_candidate_ids"], [second.id])
        self.assertEqual(first_row["chain_ids"], sorted([original.id, first.id, second.id]))
        self.assertEqual(second_row["classification"], AMBIGUOUS)
        self.assertIn("reversal_chain", second_row["reasons"])
        self.assertIn("original_not_void", second_row["reasons"])
        self.assertIn("original_notes_use_prefix", second_row["reasons"])
        self.assertEqual(report["summary"][HIGH_CONFIDENCE], 0)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertIsNone(first.reverses_id)
        self.assertIsNone(second.reverses_id)
        self.assertEqual(asset.balance, Decimal("0.00"))

    def test_existing_reversal_blocks_another_candidate(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        linked = self.make_candidate(original, asset, revenue, notes="manual link", reverses=original)
        candidate = self.make_candidate(original, asset, revenue)

        report = self.run_report()
        row = self.row(report, candidate.id)
        self.assertEqual(row["classification"], AMBIGUOUS)
        self.assertIn("existing_reversal", row["reasons"])
        self.assertEqual(row["existing_reversal_id"], linked.id)
        self.assertNotIn(linked.id, [item["candidate_id"] for item in report["candidates"]])
        candidate.refresh_from_db()
        linked.refresh_from_db()
        original.refresh_from_db()
        self.assertIsNone(candidate.reverses_id)
        self.assertEqual(linked.reverses_id, original.id)
        self.assertEqual(original.status, JournalEntry.Status.VOID)

    def test_original_that_is_itself_a_reversal_is_ambiguous(self):
        asset, revenue = self.accounts()
        base = self.make_original(asset, revenue, description="Base")
        original = self.make_original(asset, revenue, description="Middle", reverses=base)
        candidate = self.make_candidate(original, asset, revenue)

        report = self.run_report()
        row = self.row(report, candidate.id)
        self.assertEqual(row["classification"], AMBIGUOUS)
        self.assertIn("original_is_reversal", row["reasons"])
        self.assertIn("reversal_chain", row["reasons"])
        self.assertEqual(row["chain_ids"], sorted([base.id, original.id, candidate.id]))
        candidate.refresh_from_db()
        self.assertIsNone(candidate.reverses_id)
        original.refresh_from_db()
        self.assertEqual(original.reverses_id, base.id)

    def test_already_linked_pair_is_unchanged(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        candidate = self.make_candidate(original, asset, revenue, reverses=original)

        report = self.run_report()
        row = self.row(report, candidate.id)
        self.assertEqual(row["classification"], ALREADY_LINKED)
        self.assertEqual(row["reasons"], ["already_linked"])
        self.assertEqual(row["candidate_reverses_id"], original.id)
        self.assertEqual(row["original_id"], original.id)
        self.assertTrue(row["lines_exact_swap"])
        self.assertEqual(row["balance_effect_if_linked"], [])
        self.assertEqual(report["proposed_balance_effect"]["accounts"], [])
        self.assertEqual(report["summary"][ALREADY_LINKED], 1)
        self.assertEqual(report["summary"][HIGH_CONFIDENCE], 0)
        candidate.refresh_from_db()
        original.refresh_from_db()
        self.assertEqual(candidate.reverses_id, original.id)
        self.assertEqual(candidate.status, JournalEntry.Status.POSTED)
        self.assertEqual(original.status, JournalEntry.Status.VOID)
        self.assertEqual(asset.balance, Decimal("0.00"))

    def test_orphaned_void_original_is_reported(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue, description="Unreversed")

        report = self.run_report()
        self.assertEqual(report["candidates"], [])
        self.assertEqual(len(report["orphaned_void_originals"]), 1)
        orphan = report["orphaned_void_originals"][0]
        self.assertEqual(orphan["id"], original.id)
        self.assertEqual(orphan["reference"], original.reference)
        self.assertEqual(orphan["status"], JournalEntry.Status.VOID)
        self.assertIsNone(orphan["reverses_id"])
        self.assertEqual(orphan["near_candidate_ids"], [])
        self.assertEqual(orphan["reasons"], ["no_exact_candidate"])
        self.assertEqual(len(orphan["report_checksum"]), 64)
        original.refresh_from_db()
        self.assertEqual(original.status, JournalEntry.Status.VOID)
        self.assertIsNone(original.reverses_id)

    def test_checksum_tracks_line_amounts_and_repeat_runs_match(self):
        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        candidate = self.make_candidate(original, asset, revenue)
        first = self.run_report()
        first_row = self.row(first, candidate.id)
        line = candidate.lines.order_by("id").first()

        with self.assertRaises(ModelValidationError):
            JournalLine.objects.filter(pk=line.pk).update(credit=Decimal("15.01"))
        line.refresh_from_db()
        self.assertEqual(line.credit, Decimal("15.00"))
        second = self.run_report()
        self.assertEqual(second["report_checksum"], first["report_checksum"])
        self.assertEqual(self.row(second, candidate.id)["classification"], HIGH_CONFIDENCE)
        self.assertEqual(self.row(second, candidate.id)["report_checksum"], first_row["report_checksum"])

        other_asset, other_revenue = self.accounts()
        other_original = self.make_original(other_asset, other_revenue)
        other = self.make_candidate(
            other_original,
            other_asset,
            other_revenue,
            amount=Decimal("15.01"),
        )
        third = self.run_report()
        self.assertNotEqual(third["report_checksum"], first["report_checksum"])
        self.assertEqual(self.row(third, candidate.id)["classification"], HIGH_CONFIDENCE)
        self.assertEqual(self.row(third, other.id)["classification"], AMBIGUOUS)
        self.assertEqual(self.run_report()["report_checksum"], third["report_checksum"])

    def test_mixed_ledger_report_does_not_change_rows_or_balances(self):
        safe_asset, safe_revenue = self.accounts()
        safe_original = self.make_original(safe_asset, safe_revenue, description="Safe")
        safe_candidate = self.make_candidate(safe_original, safe_asset, safe_revenue)

        ambiguous_asset, ambiguous_revenue = self.accounts()
        ambiguous_original = self.make_original(ambiguous_asset, ambiguous_revenue, description="Ambiguous")
        ambiguous_candidate = self.make_candidate(
            ambiguous_original,
            ambiguous_asset,
            ambiguous_revenue,
            amount=Decimal("15.01"),
        )

        unmatched_asset, unmatched_revenue = self.accounts()
        unmatched = self.make_candidate_without_original(
            unmatched_asset,
            unmatched_revenue,
            notes=f"{JournalEntry.VOID_REVERSAL_NOTE_PREFIX}JE-MISSING",
        )

        orphan_asset, orphan_revenue = self.accounts()
        orphan = self.make_original(orphan_asset, orphan_revenue, description="Orphan")

        linked_asset, linked_revenue = self.accounts()
        linked_original = self.make_original(linked_asset, linked_revenue, description="Linked")
        linked_candidate = self.make_candidate(
            linked_original,
            linked_asset,
            linked_revenue,
            reverses=linked_original,
        )

        report = self.run_report()
        self.assertEqual(self.row(report, safe_candidate.id)["classification"], HIGH_CONFIDENCE)
        self.assertEqual(self.row(report, ambiguous_candidate.id)["classification"], AMBIGUOUS)
        self.assertEqual(self.row(report, unmatched.id)["classification"], UNMATCHED)
        self.assertEqual(self.row(report, linked_candidate.id)["classification"], ALREADY_LINKED)
        self.assertEqual(
            [item["id"] for item in report["orphaned_void_originals"]],
            [orphan.id],
        )

        safe_candidate.refresh_from_db()
        ambiguous_candidate.refresh_from_db()
        unmatched.refresh_from_db()
        orphan.refresh_from_db()
        linked_candidate.refresh_from_db()
        self.assertIsNone(safe_candidate.reverses_id)
        self.assertIsNone(ambiguous_candidate.reverses_id)
        self.assertIsNone(unmatched.reverses_id)
        self.assertIsNone(orphan.reverses_id)
        self.assertEqual(linked_candidate.reverses_id, linked_original.id)
        self.assertEqual(safe_original.status, JournalEntry.Status.VOID)
        self.assertEqual(safe_candidate.status, JournalEntry.Status.POSTED)
        self.assertEqual(JournalLine.objects.filter(entry=safe_candidate).count(), 2)
        self.assertEqual(safe_asset.balance, Decimal("-15.00"))
        self.assertEqual(ambiguous_asset.balance, Decimal("-15.01"))
        self.assertEqual(unmatched_asset.balance, Decimal("15.00"))
        self.assertEqual(orphan_asset.balance, Decimal("0.00"))
        self.assertEqual(linked_asset.balance, Decimal("0.00"))
        proposed_ids = [item["account_id"] for item in report["proposed_balance_effect"]["accounts"]]
        self.assertIn(safe_asset.id, proposed_ids)
        self.assertNotIn(ambiguous_asset.id, proposed_ids)
        self.assertNotIn(unmatched_asset.id, proposed_ids)

    def test_command_is_read_only_and_refuses_production_database_name(self):
        with self.assertRaises(ProductionDatabaseRefused):
            assert_database_allowed("erp_db")
        self.assertEqual(assert_database_allowed(), "test_erp_db")

        asset, revenue = self.accounts()
        original = self.make_original(asset, revenue)
        candidate = self.make_candidate(original, asset, revenue)
        before = ledger_snapshot()
        output = StringIO()
        with CaptureQueriesContext(connection) as captured:
            call_command("report_historical_reversals", stdout=output, skip_checks=True)
        payload = json_report(output.getvalue())
        self.assertEqual(payload["database_name"], "test_erp_db")
        self.assertEqual(payload["links_applied"], 0)
        self.assertEqual(self.row(payload, candidate.id)["classification"], HIGH_CONFIDENCE)
        self.assertEqual(ledger_snapshot(), before)
        for query in captured.captured_queries:
            statement = query["sql"].lstrip().upper()
            self.assertTrue(statement.startswith("SELECT"), statement)

        with patch(
            "apps.Finance.management.commands.report_historical_reversals.assert_database_allowed",
            side_effect=ProductionDatabaseRefused("Refusing to read production database erp_db."),
        ):
            with CaptureQueriesContext(connection) as captured:
                with self.assertRaises(CommandError):
                    call_command("report_historical_reversals", skip_checks=True)
            self.assertEqual(captured.captured_queries, [])
        candidate.refresh_from_db()
        self.assertIsNone(candidate.reverses_id)


def json_report(text):
    import json
    return json.loads(text)


class PayrollAccountReportTests(TransactionTestCase):
    # Keep the migrated permission rows restorable. A plain flush recreates
    # content types and breaks later serialized_rollback tests.
    serialized_rollback = True
    def account(self, code, name, account_type, *, active=True):
        return Account.objects.create(
            code=code,
            name=name,
            account_type=account_type,
            is_active=active,
        )

    def snapshot(self):
        return list(
            Account.objects.order_by("id").values_list(
                "id", "code", "name", "account_type", "description", "is_active",
            )
        )

    def assert_read_only_sql(self, queries):
        forbidden = {
            "INSERT", "UPDATE", "DELETE", "ALTER", "DROP",
            "TRUNCATE", "CREATE", "GRANT", "REVOKE", "COPY",
        }
        saw_select = False
        for query in queries:
            word = query["sql"].lstrip().split(None, 1)[0].upper()
            self.assertNotIn(word, forbidden, query["sql"])
            if word == "SELECT" and Account._meta.db_table in query["sql"]:
                saw_select = True
        self.assertTrue(saw_select)

    def report(self):
        from apps.Finance.management.commands.report_payroll_accounts import (
            EXPECTED_PAYROLL_ACCOUNTS,
        )

        before = self.snapshot()
        output = StringIO()
        with CaptureQueriesContext(connection) as captured:
            call_command("report_payroll_accounts", stdout=output, skip_checks=True)
        self.assertEqual(self.snapshot(), before)
        self.assert_read_only_sql(captured.captured_queries)
        payload = json_report(output.getvalue())
        self.assertTrue(payload["read_only"])
        self.assertTrue(payload["transaction_read_only"])
        self.assertEqual(payload["writes"], 0)
        self.assertEqual(payload["database_name"], "test_erp_db")
        self.assertTrue(payload["nhif_shif_separate"])
        self.assertEqual(
            [item["code"] for item in payload["accounts"]],
            [code for code, _name, _account_type in EXPECTED_PAYROLL_ACCOUNTS],
        )
        return payload

    def entry(self, payload, code):
        return next(item for item in payload["accounts"] if item["code"] == code)

    def test_expected_accounts_report_their_metadata(self):
        from apps.Finance.management.commands.report_payroll_accounts import (
            EXPECTED_PAYROLL_ACCOUNTS,
        )

        created = {
            code: self.account(code, name, account_type)
            for code, name, account_type in EXPECTED_PAYROLL_ACCOUNTS
        }
        payload = self.report()
        self.assertEqual(payload["same_name_different_code"], [])
        for code, name, account_type in EXPECTED_PAYROLL_ACCOUNTS:
            item = self.entry(payload, code)
            self.assertEqual(item["expected_name"], name)
            self.assertEqual(item["expected_type"], account_type)
            self.assertEqual(item["findings"], [])
            self.assertEqual(item["rows"], [{
                "id": created[code].id,
                "code": code,
                "name": name,
                "account_type": account_type,
                "is_active": True,
            }])
        self.assertEqual(self.entry(payload, "2500")["rows"][0]["code"], "2500")
        self.assertEqual(self.entry(payload, "2700")["rows"][0]["code"], "2700")

    def test_missing_codes_are_not_inferred(self):
        from apps.Finance.management.commands.report_payroll_accounts import (
            EXPECTED_PAYROLL_ACCOUNTS,
        )

        payload = self.report()
        for code, _name, _account_type in EXPECTED_PAYROLL_ACCOUNTS:
            item = self.entry(payload, code)
            self.assertEqual(item["rows"], [])
            self.assertEqual(item["findings"], ["missing"])
        self.assertEqual(payload["same_name_different_code"], [])

    def test_inactive_and_wrong_type_are_labelled(self):
        self.account("5100", "Salaries & Wages", "Expense", active=False)
        self.account("2300", "PAYE Payable", "Asset")
        self.account("6000", "Wrong NSSF", "Asset", active=False)
        payload = self.report()
        self.assertEqual(self.entry(payload, "5100")["findings"], ["inactive"])
        self.assertEqual(self.entry(payload, "5100")["rows"][0]["is_active"], False)
        self.assertEqual(self.entry(payload, "2300")["findings"], ["wrong-type"])
        self.assertEqual(self.entry(payload, "2300")["rows"][0]["account_type"], "Asset")
        self.assertEqual(
            self.entry(payload, "6000")["findings"],
            ["inactive", "wrong-type", "name-mismatch"],
        )
        self.assertEqual(self.entry(payload, "2700")["findings"], ["missing"])

    def test_name_mismatch_reports_the_stored_name(self):
        stored = self.account("2400", "NSSF Liability", "Liability")
        payload = self.report()
        item = self.entry(payload, "2400")
        self.assertEqual(item["findings"], ["name-mismatch"])
        self.assertEqual(item["rows"][0]["id"], stored.id)
        self.assertEqual(item["rows"][0]["name"], "NSSF Liability")
        self.assertEqual(item["rows"][0]["is_active"], True)
        self.assertEqual(item["expected_name"], "NSSF Payable")

    def test_expected_name_under_a_different_code(self):
        other = self.account("5199", "Salaries & Wages", "Expense")
        payload = self.report()
        self.assertEqual(self.entry(payload, "5100")["findings"], ["missing"])
        self.assertEqual(self.entry(payload, "5100")["rows"], [])
        self.assertEqual(payload["same_name_different_code"], [{
            "finding": "same-name/different-code",
            "expected_code": "5100",
            "expected_name": "Salaries & Wages",
            "rows": [{
                "id": other.id,
                "code": "5199",
                "name": "Salaries & Wages",
                "account_type": "Expense",
                "is_active": True,
            }],
        }])

    def test_nhif_and_shif_remain_separate(self):
        nhif = self.account("2500", "NHIF Payable", "Liability")
        shif = self.account("2700", "SHIF Payable", "Liability")
        payload = self.report()
        self.assertEqual(self.entry(payload, "2500")["findings"], [])
        self.assertEqual(self.entry(payload, "2700")["findings"], [])
        self.assertEqual(self.entry(payload, "2500")["rows"][0]["id"], nhif.id)
        self.assertEqual(self.entry(payload, "2700")["rows"][0]["id"], shif.id)
        self.assertNotEqual(
            self.entry(payload, "2500")["rows"][0]["code"],
            self.entry(payload, "2700")["rows"][0]["code"],
        )

    def test_shif_name_on_nhif_code_does_not_satisfy_shif(self):
        nhif = self.account("2500", "SHIF Payable", "Liability")
        payload = self.report()
        self.assertEqual(self.entry(payload, "2700")["rows"], [])
        self.assertEqual(self.entry(payload, "2700")["findings"], ["missing"])
        self.assertEqual(self.entry(payload, "2500")["findings"], ["name-mismatch"])
        self.assertEqual(self.entry(payload, "2500")["rows"][0]["id"], nhif.id)
        self.assertEqual(self.entry(payload, "2500")["expected_name"], "NHIF Payable")
        shif_names = [
            item for item in payload["same_name_different_code"]
            if item["expected_code"] == "2700"
        ]
        self.assertEqual(shif_names, [{
            "finding": "same-name/different-code",
            "expected_code": "2700",
            "expected_name": "SHIF Payable",
            "rows": [{
                "id": nhif.id,
                "code": "2500",
                "name": "SHIF Payable",
                "account_type": "Liability",
                "is_active": True,
            }],
        }])

    def test_report_does_not_change_account_records(self):
        original = self.account("5100", "Old wages", "Asset", active=False)
        before = self.snapshot()
        self.report()
        original.refresh_from_db()
        self.assertEqual(original.name, "Old wages")
        self.assertEqual(original.account_type, "Asset")
        self.assertFalse(original.is_active)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(Account.objects.count(), 1)


class PayrollAccountReportRefusalTests(TestCase):
    def test_erp_db_and_other_names_are_refused_before_any_query(self):
        from apps.Finance.management.commands.report_payroll_accounts import (
            PayrollAccountReportRefused,
            assert_payroll_report_database,
        )

        with CaptureQueriesContext(connection) as captured:
            with self.assertRaises(PayrollAccountReportRefused):
                assert_payroll_report_database("erp_db")
            with self.assertRaises(PayrollAccountReportRefused):
                assert_payroll_report_database("payroll_live")
        self.assertEqual(captured.captured_queries, [])
        self.assertEqual(assert_payroll_report_database(), "test_erp_db")

        for database_name in ("erp_db", "payroll_live"):
            with self.subTest(database_name=database_name):
                with patch(
                    "apps.Finance.management.commands.report_payroll_accounts.configured_database_name",
                    return_value=database_name,
                ):
                    with CaptureQueriesContext(connection) as captured:
                        with self.assertRaises(CommandError) as raised:
                            call_command("report_payroll_accounts", skip_checks=True)
                self.assertEqual(captured.captured_queries, [])
                message = str(raised.exception)
                self.assertIn("Refusing to read", message)
                if database_name == "erp_db":
                    self.assertIn("production database erp_db", message)
                else:
                    self.assertIn("test_erp_db", message)
                    self.assertNotIn("production database erp_db", message)

    def test_existing_transaction_is_refused_before_an_account_query(self):
        from apps.Finance.management.commands.report_payroll_accounts import (
            PayrollAccountReportRefused,
            build_payroll_account_report,
        )

        with CaptureQueriesContext(connection) as captured:
            with self.assertRaises(PayrollAccountReportRefused) as raised:
                build_payroll_account_report()
        self.assertIn("existing transaction", str(raised.exception))
        self.assertEqual(captured.captured_queries, [])
        self.assertEqual(Account.objects.count(), 0)


class FinanceJournalLifecycleTests(TestCase):
    def setUp(self):
        self.user = grant(
            make_user(),
            "Finance.add_journalentry",
            "Finance.post_journal",
            "Finance.void_journal",
            "Finance.view_journalentry",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def draft_pair(self, code="LIFE"):
        asset = Account.objects.create(code=f"{code}-CASH", name=f"{code} Cash", account_type="Asset")
        revenue = Account.objects.create(code=f"{code}-REV", name=f"{code} Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 6, 1),
            description=f"{code} draft",
            status=JournalEntry.Status.DRAFT,
        )
        debit = JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"))
        credit = JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("15.00"))
        return asset, revenue, entry, debit, credit

    def test_draft_journal_can_be_created_and_edited(self):
        asset = Account.objects.create(code="NEW-CASH", name="New Cash", account_type="Asset")
        revenue = Account.objects.create(code="NEW-REV", name="New Revenue", account_type="Revenue")
        response = self.client.post(
            "/api/finance/journal-entries/",
            {
                "date": "2026-06-01",
                "description": "Draft from API",
                "lines": [
                    {"account": asset.pk, "debit": "10.00", "credit": "0.00"},
                    {"account": revenue.pk, "debit": "0.00", "credit": "10.00"},
                ],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, getattr(response, "data", None))
        self.assertNotIn("Traceback", str(response.data))
        entry = JournalEntry.objects.get(pk=response.data["id"])
        self.assertEqual(entry.status, JournalEntry.Status.DRAFT)
        debit = entry.lines.get(debit__gt=0)
        credit = entry.lines.get(credit__gt=0)
        debit.debit = Decimal("12.50")
        debit.description = "Edited draft"
        debit.save()
        credit.credit = Decimal("12.50")
        credit.save()
        extra = JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("1.00"))
        entry.lines.filter(pk=extra.pk).delete()
        entry.refresh_from_db()
        self.assertEqual(entry.get_total_debits(), Decimal("12.50"))
        self.assertTrue(entry.is_balanced())
        entry.description = "Renamed draft"
        entry.save()
        entry.refresh_from_db()
        self.assertEqual(entry.description, "Renamed draft")

    def test_posting_requires_a_decimal_balance(self):
        _, _, entry, _, _ = self.draft_pair("BAL")
        entry.post()
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertIsNotNone(entry.posted_at)

        unbalanced = JournalEntry.objects.create(
            date=date(2026, 6, 1),
            description="Unbalanced",
            status=JournalEntry.Status.DRAFT,
        )
        asset = Account.objects.get(code="BAL-CASH")
        revenue = Account.objects.get(code="BAL-REV")
        JournalLine.objects.create(entry=unbalanced, account=asset, debit=Decimal("15.00"))
        JournalLine.objects.create(entry=unbalanced, account=revenue, credit=Decimal("10.00"))
        with self.assertRaises(ModelValidationError) as raised:
            unbalanced.post()
        self.assertEqual(
            raised.exception.messages[0],
            "Entry is not balanced. Debits: 15.00, Credits: 10.00",
        )
        unbalanced.refresh_from_db()
        self.assertEqual(unbalanced.status, JournalEntry.Status.DRAFT)

    def test_decimal_tenths_stay_exact(self):
        asset = Account.objects.create(code="DEC-CASH", name="Decimal Cash", account_type="Asset")
        revenue = Account.objects.create(code="DEC-REV", name="Decimal Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 6, 1),
            description="Tenths",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("0.10"))
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("0.20"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("0.30"))
        self.assertIsInstance(entry.get_total_debits(), Decimal)
        self.assertEqual(entry.get_total_debits(), Decimal("0.30"))
        self.assertEqual(entry.get_total_credits(), Decimal("0.30"))
        entry.post()
        asset.refresh_from_db()
        self.assertEqual(asset.balance, Decimal("0.30"))

    def test_posting_twice_is_rejected(self):
        _, _, entry, _, _ = self.draft_pair("TWICE")
        entry.post()
        with self.assertRaises(ModelValidationError) as raised:
            JournalEntry.objects.get(pk=entry.pk).post()
        self.assertEqual(raised.exception.messages[0], "This entry has already been posted.")
        again = self.client.post(f"/api/finance/journal-entries/{entry.pk}/post/", {}, format="json")
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.data["detail"], "This entry has already been posted.")
        self.assertNotIn("Traceback", str(again.data))

    def test_posted_and_void_lines_cannot_be_inserted_edited_moved_or_deleted(self):
        asset, revenue, entry, debit, credit = self.draft_pair("LOCK")
        entry.post()
        other = JournalEntry.objects.create(
            date=date(2026, 6, 2),
            description="Other draft",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=other, account=asset, debit=Decimal("4.00"))
        JournalLine.objects.create(entry=other, account=revenue, credit=Decimal("4.00"))
        attempts = []

        def record(action):
            with self.assertRaises(ModelValidationError):
                action()

        record(lambda: JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("1.00")))
        record(lambda: entry.lines.create(account=asset, debit=Decimal("1.00")))
        record(lambda: JournalLine.objects.bulk_create([
            JournalLine(entry=entry, account=asset, debit=Decimal("1.00"), credit=Decimal("0.00")),
        ]))
        record(lambda: JournalLine.objects.filter(pk=debit.pk).update(debit=Decimal("16.00")))
        debit.debit = Decimal("16.00")
        record(lambda: debit.save())
        debit.refresh_from_db()
        self.assertEqual(debit.debit, Decimal("15.00"))
        record(lambda: debit.delete())
        record(lambda: JournalLine.objects.filter(pk=credit.pk).delete())
        record(lambda: entry.lines.all().delete())
        debit.entry = other
        record(lambda: debit.save())
        moved = other.lines.get(debit__gt=0)
        moved.entry = entry
        record(lambda: moved.save())
        record(lambda: entry.delete())
        record(lambda: JournalEntry.objects.filter(pk=entry.pk).delete())
        self.assertEqual(entry.lines.count(), 2)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)

        voided = self.client.post(f"/api/finance/journal-entries/{entry.pk}/void/", {}, format="json")
        self.assertEqual(voided.status_code, 200, getattr(voided, "data", None))
        entry.refresh_from_db()
        reversal = JournalEntry.objects.get(reverses=entry)
        self.assertNotEqual(reversal.pk, entry.pk)
        self.assertEqual(reversal.status, JournalEntry.Status.POSTED)
        self.assertEqual(line_rows(entry), [
            (asset.pk, Decimal("15.00"), Decimal("0.00")),
            (revenue.pk, Decimal("0.00"), Decimal("15.00")),
        ])
        record(lambda: JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("1.00")))
        record(lambda: JournalLine.objects.create(entry=reversal, account=asset, debit=Decimal("1.00")))
        duplicate = self.client.post(f"/api/finance/journal-entries/{entry.pk}/void/", {}, format="json")
        self.assertEqual(duplicate.status_code, 400)
        self.assertEqual(duplicate.data["detail"], "Only posted entries can be voided.")
        self.assertEqual(JournalEntry.objects.filter(reverses=entry).count(), 1)
        self.assertNotIn("Traceback", str(duplicate.data))

    def test_inactive_account_cannot_be_posted_or_used_on_create(self):
        asset, revenue, entry, _, _ = self.draft_pair("DEAD")
        asset.is_active = False
        asset.save(update_fields=["is_active"])
        with self.assertRaises(ModelValidationError) as raised:
            entry.post()
        self.assertEqual(raised.exception.messages[0], "Cannot post a journal that uses an inactive account.")
        response = self.client.post(f"/api/finance/journal-entries/{entry.pk}/post/", {}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["detail"], "Cannot post a journal that uses an inactive account.")
        self.assertNotIn("Traceback", str(response.data))
        created = self.client.post(
            "/api/finance/journal-entries/",
            {
                "date": "2026-06-01",
                "description": "Uses inactive account",
                "lines": [
                    {"account": asset.pk, "debit": "5.00", "credit": "0.00"},
                    {"account": revenue.pk, "debit": "0.00", "credit": "5.00"},
                ],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 400)
        self.assertIn("Inactive accounts", str(created.data))
        self.assertNotIn("Traceback", str(created.data))

    def test_reversal_of_a_journal_that_is_still_posted_cannot_be_posted(self):
        _, _, entry, _, _ = self.draft_pair("REL")
        entry.post()
        reversal = JournalEntry.objects.create(
            date=entry.date,
            description="Early reversal",
            reverses=entry,
        )
        JournalLine.objects.create(entry=reversal, account=Account.objects.get(code="REL-CASH"), credit=Decimal("15.00"))
        JournalLine.objects.create(entry=reversal, account=Account.objects.get(code="REL-REV"), debit=Decimal("15.00"))
        with self.assertRaises(ModelValidationError) as raised:
            reversal.post()
        self.assertEqual(
            raised.exception.messages[0],
            "A reversal can only be posted against a voided journal.",
        )
        reversal.refresh_from_db()
        self.assertEqual(reversal.status, JournalEntry.Status.DRAFT)

    def test_database_trigger_blocks_raw_sql_bypasses(self):
        asset, _, entry, debit, _ = self.draft_pair("SQL")
        entry.post()
        with self.assertRaises(DatabaseError) as inserted:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        '''
                        INSERT INTO "Finance_journalline"
                            (entry_id, account_id, description, debit, credit)
                        VALUES (%s, %s, %s, %s, %s)
                        ''',
                        [entry.pk, asset.pk, "raw", "1.00", "0.00"],
                    )
        self.assertIn("cannot be changed", str(inserted.exception))
        with self.assertRaises(DatabaseError) as updated:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        'UPDATE "Finance_journalline" SET debit = %s WHERE id = %s',
                        ["99.00", debit.pk],
                    )
        self.assertIn("cannot be changed", str(updated.exception))
        unbalanced = JournalEntry.objects.create(
            date=date(2026, 6, 1),
            description="Raw unbalanced",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=unbalanced, account=asset, debit=Decimal("3.00"))
        with self.assertRaises(DatabaseError) as posted:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        'UPDATE "Finance_journalentry" SET status = %s, posted_at = %s WHERE id = %s',
                        ["Posted", timezone.now(), unbalanced.pk],
                    )
        self.assertIn("at least 2 lines", str(posted.exception))
        debit.refresh_from_db()
        self.assertEqual(debit.debit, Decimal("15.00"))
        self.assertEqual(entry.lines.count(), 2)
        early = JournalEntry.objects.create(
            date=entry.date,
            description="Early raw reversal",
            reverses=entry,
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=early, account=asset, credit=Decimal("15.00"))
        JournalLine.objects.create(
            entry=early,
            account=Account.objects.get(code="SQL-REV"),
            debit=Decimal("15.00"),
        )
        with self.assertRaises(DatabaseError) as reversed_early:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        'UPDATE "Finance_journalentry" SET status = %s, posted_at = %s WHERE id = %s',
                        ["Posted", timezone.now(), early.pk],
                    )
        self.assertIn("voided journal", str(reversed_early.exception))
        early.refresh_from_db()
        self.assertEqual(early.status, JournalEntry.Status.DRAFT)

    def test_unauthorized_staff_cannot_post(self):
        _, _, entry, _, _ = self.draft_pair("STAFF")
        staff = make_user()
        staff.is_staff = True
        staff.save(update_fields=["is_staff"])
        client = APIClient()
        client.force_authenticate(user=staff)
        response = client.post(f"/api/finance/journal-entries/{entry.pk}/post/", {}, format="json")
        self.assertEqual(response.status_code, 403)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.DRAFT)


class FinanceConcurrentPostingTests(TransactionTestCase):
    serialized_rollback = True

    def test_concurrent_posts_allow_one_winner(self):
        asset = Account.objects.create(code="RACE-CASH", name="Race Cash", account_type="Asset")
        revenue = Account.objects.create(code="RACE-REV", name="Race Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 6, 3),
            description="Race",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("10.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("10.00"))
        entry_id = entry.pk
        barrier = threading.Barrier(2)
        results = []
        results_lock = threading.Lock()

        def attempt():
            try:
                barrier.wait(timeout=10)
                JournalEntry.objects.get(pk=entry_id).post()
                with results_lock:
                    results.append("posted")
            except ModelValidationError as exc:
                with results_lock:
                    results.append(exc.messages[0])
            finally:
                connection.close()

        threads = [threading.Thread(target=attempt), threading.Thread(target=attempt)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(results.count("posted"), 1)
        self.assertIn("This entry has already been posted.", results)
        saved = JournalEntry.objects.get(pk=entry_id)
        self.assertEqual(saved.status, JournalEntry.Status.POSTED)
        self.assertEqual(saved.lines.count(), 2)

    def test_line_insert_waits_for_posting_and_is_rejected(self):
        asset = Account.objects.create(code="WAIT-CASH", name="Wait Cash", account_type="Asset")
        revenue = Account.objects.create(code="WAIT-REV", name="Wait Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 6, 4),
            description="Wait",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("8.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("8.00"))
        entry_id = entry.pk
        asset_id = asset.pk
        locked = threading.Event()
        outcome = {}

        def hold_and_post():
            try:
                with transaction.atomic():
                    JournalEntry.objects.select_for_update().get(pk=entry_id)
                    locked.set()
                    time.sleep(0.4)
                    JournalEntry.objects.get(pk=entry_id).post()
            finally:
                connection.close()

        def insert_line():
            try:
                if not locked.wait(timeout=10):
                    outcome["result"] = "lock-not-held"
                    return
                try:
                    JournalLine.objects.create(
                        entry_id=entry_id,
                        account_id=asset_id,
                        debit=Decimal("1.00"),
                        credit=Decimal("0.00"),
                    )
                    outcome["result"] = "inserted"
                except (ModelValidationError, DatabaseError):
                    outcome["result"] = "rejected"
            finally:
                connection.close()

        poster = threading.Thread(target=hold_and_post)
        inserter = threading.Thread(target=insert_line)
        poster.start()
        inserter.start()
        poster.join(timeout=20)
        inserter.join(timeout=20)
        self.assertFalse(poster.is_alive())
        self.assertFalse(inserter.is_alive())
        self.assertEqual(outcome.get("result"), "rejected")
        saved = JournalEntry.objects.get(pk=entry_id)
        self.assertEqual(saved.status, JournalEntry.Status.POSTED)
        self.assertEqual(saved.lines.count(), 2)


class FinancePhase1BLifecycleIntegrityTests(TestCase):
    def setUp(self):
        self.user = grant(
            make_user(),
            "Finance.add_journalentry",
            "Finance.post_journal",
            "Finance.void_journal",
            "Finance.view_journalentry",
            "Finance.view_account",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.seq = 0

    def pair(self, prefix="P1B"):
        self.seq += 1
        code = f"{prefix}{self.seq}"
        asset = Account.objects.create(code=f"{code}-C", name=f"{code} Cash", account_type="Asset")
        revenue = Account.objects.create(code=f"{code}-R", name=f"{code} Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 7, 1),
            description=f"{code} entry",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("15.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("15.00"))
        return asset, revenue, entry

    def blocked(self, action, match):
        with self.assertRaises((ModelValidationError, DatabaseError, IntegrityError)) as raised:
            with transaction.atomic():
                action()
        if match:
            self.assertIn(match, str(raised.exception))

    def _set_status(self, entry, status):
        entry.refresh_from_db()
        entry.status = status
        entry.save()

    def _bulk_status(self, entry, status, **extra):
        entry.refresh_from_db()
        entry.status = status
        fields = ["status"]
        for name, value in extra.items():
            setattr(entry, name, value)
            fields.append(name)
        JournalEntry.objects.bulk_update([entry], fields)

    def _sql_status(self, entry_id, status, posted_at=None):
        with connection.cursor() as cursor:
            if posted_at is None:
                cursor.execute(
                    'UPDATE "Finance_journalentry" SET status = %s WHERE id = %s',
                    [status, entry_id],
                )
            else:
                cursor.execute(
                    'UPDATE "Finance_journalentry" SET status = %s, posted_at = %s WHERE id = %s',
                    [status, posted_at, entry_id],
                )

    def _sql(self, statement, params):
        with connection.cursor() as cursor:
            cursor.execute(statement, params)

    def test_invalid_status_transitions_are_blocked(self):
        _, _, draft = self.pair("TR")
        cases = [
            ("save draft to void", lambda: self._set_status(draft, JournalEntry.Status.VOID), "Invalid journal status"),
            (
                "queryset draft to void",
                lambda: JournalEntry.objects.filter(pk=draft.pk).update(status=JournalEntry.Status.VOID),
                "Invalid journal status",
            ),
            (
                "bulk draft to void",
                lambda: self._bulk_status(draft, JournalEntry.Status.VOID),
                "Invalid journal status",
            ),
            (
                "sql draft to void",
                lambda: self._sql_status(draft.pk, "Void"),
                "Invalid journal status",
            ),
        ]
        for name, action, match in cases:
            with self.subTest(name=name):
                draft.refresh_from_db()
                self.blocked(action, match)
                draft.refresh_from_db()
                self.assertEqual(draft.status, JournalEntry.Status.DRAFT)

        draft.post()
        posted = JournalEntry.objects.get(pk=draft.pk)
        posted_cases = [
            ("save posted to draft", lambda: self._set_status(posted, JournalEntry.Status.DRAFT), "Invalid journal status"),
            (
                "queryset posted to draft",
                lambda: JournalEntry.objects.filter(pk=posted.pk).update(status=JournalEntry.Status.DRAFT),
                "Invalid journal status",
            ),
            (
                "bulk posted to draft",
                lambda: self._bulk_status(posted, JournalEntry.Status.DRAFT),
                "Invalid journal status",
            ),
            (
                "sql posted to draft",
                lambda: self._sql_status(posted.pk, "Draft"),
                "Invalid journal status",
            ),
            (
                "sql posted to pending",
                lambda: self._sql_status(posted.pk, "Pending"),
                "Invalid journal status",
            ),
        ]
        for name, action, match in posted_cases:
            with self.subTest(name=name):
                posted.refresh_from_db()
                self.blocked(action, match)
                posted.refresh_from_db()
                self.assertEqual(posted.status, JournalEntry.Status.POSTED)

        voided = self.client.post(f"/api/finance/journal-entries/{posted.pk}/void/", {}, format="json")
        self.assertEqual(voided.status_code, 200, getattr(voided, "data", None))
        posted.refresh_from_db()
        self.assertEqual(posted.status, JournalEntry.Status.VOID)
        for name, action in (
            ("save void to draft", lambda: self._set_status(posted, JournalEntry.Status.DRAFT)),
            ("sql void to posted", lambda: self._sql_status(posted.pk, "Posted")),
        ):
            with self.subTest(name=name):
                self.blocked(action, "Invalid journal status")
                posted.refresh_from_db()
                self.assertEqual(posted.status, JournalEntry.Status.VOID)

    def test_posting_requires_timestamp_balance_lines_and_active_accounts(self):
        asset, revenue, entry = self.pair("TS")
        self.blocked(
            lambda: JournalEntry.objects.filter(pk=entry.pk).update(status=JournalEntry.Status.POSTED),
            "posting timestamp",
        )
        self.blocked(
            lambda: self._sql_status(entry.pk, "Posted"),
            "posting timestamp",
        )
        self.blocked(
            lambda: self._bulk_status(entry, JournalEntry.Status.POSTED),
            "posting timestamp",
        )
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.DRAFT)
        self.assertIsNone(entry.posted_at)

        unbalanced = JournalEntry.objects.create(
            date=date(2026, 7, 1),
            description="Unbalanced raw",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=unbalanced, account=asset, debit=Decimal("15.00"))
        JournalLine.objects.create(entry=unbalanced, account=revenue, credit=Decimal("10.00"))
        now = timezone.now()
        self.blocked(
            lambda: JournalEntry.objects.filter(pk=unbalanced.pk).update(
                status=JournalEntry.Status.POSTED,
                posted_at=now,
            ),
            "not balanced",
        )
        self.blocked(
            lambda: self._sql_status(unbalanced.pk, "Posted", posted_at=now),
            "not balanced",
        )
        unbalanced.refresh_from_db()
        self.assertEqual(unbalanced.status, JournalEntry.Status.DRAFT)

        short = JournalEntry.objects.create(
            date=date(2026, 7, 1),
            description="One line",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=short, account=asset, debit=Decimal("15.00"))
        self.blocked(
            lambda: self._sql_status(short.pk, "Posted", posted_at=now),
            "at least 2 lines",
        )

        inactive = JournalEntry.objects.create(
            date=date(2026, 7, 1),
            description="Inactive account",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=inactive, account=asset, debit=Decimal("2.00"))
        JournalLine.objects.create(entry=inactive, account=revenue, credit=Decimal("2.00"))
        asset.is_active = False
        asset.save(update_fields=["is_active"])
        self.blocked(
            lambda: self._sql_status(inactive.pk, "Posted", posted_at=now),
            "inactive account",
        )
        asset.is_active = True
        asset.save(update_fields=["is_active"])

        entry.post()
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertIsNotNone(entry.posted_at)
        posted_at = entry.posted_at
        self.blocked(
            lambda: self._sql(
                'UPDATE "Finance_journalentry" SET posted_at = NULL WHERE id = %s',
                [entry.pk],
            ),
            "cannot be modified",
        )
        entry.refresh_from_db()
        self.assertEqual(entry.posted_at, posted_at)

    def test_invalid_duplicate_and_relationship_reversals(self):
        asset, revenue, original = self.pair("RV")
        original.post()
        early = JournalEntry.objects.create(
            date=original.date,
            description="Early reversal",
            reverses=original,
        )
        JournalLine.objects.create(entry=early, account=asset, credit=Decimal("15.00"))
        JournalLine.objects.create(entry=early, account=revenue, debit=Decimal("15.00"))
        now = timezone.now()
        self.blocked(
            lambda: JournalEntry.objects.filter(pk=early.pk).update(
                status=JournalEntry.Status.POSTED,
                posted_at=now,
            ),
            "voided journal",
        )
        self.blocked(
            lambda: self._sql_status(early.pk, "Posted", posted_at=now),
            "voided journal",
        )
        early.refresh_from_db()
        self.assertEqual(early.status, JournalEntry.Status.DRAFT)

        self.blocked(
            lambda: self._sql(
                'UPDATE "Finance_journalentry" SET reverses_id = id WHERE id = %s',
                [early.pk],
            ),
            "cannot reverse itself",
        )

        voided = self.client.post(f"/api/finance/journal-entries/{original.pk}/void/", {}, format="json")
        self.assertEqual(voided.status_code, 400)
        early.delete()
        voided = self.client.post(f"/api/finance/journal-entries/{original.pk}/void/", {}, format="json")
        self.assertEqual(voided.status_code, 200, getattr(voided, "data", None))
        original.refresh_from_db()
        reversal = JournalEntry.objects.get(reverses=original)
        self.assertEqual(reversal.status, JournalEntry.Status.POSTED)

        other = JournalEntry.objects.create(
            date=original.date,
            description="Other draft",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=other, account=asset, debit=Decimal("1.00"))
        JournalLine.objects.create(entry=other, account=revenue, credit=Decimal("1.00"))
        self.blocked(
            lambda: JournalEntry.objects.create(
                date=original.date,
                description="Second reversal",
                reverses=original,
            ),
            "",
        )
        self.assertEqual(JournalEntry.objects.filter(reverses=original).count(), 1)
        self.blocked(
            lambda: self._sql(
                'UPDATE "Finance_journalentry" SET reverses_id = %s WHERE id = %s',
                [other.pk, reversal.pk],
            ),
            "cannot be modified",
        )
        self.blocked(
            lambda: self._sql(
                'UPDATE "Finance_journalentry" SET reverses_id = NULL WHERE id = %s',
                [reversal.pk],
            ),
            "cannot be modified",
        )
        reversal.refresh_from_db()
        self.assertEqual(reversal.reverses_id, original.pk)
        self.blocked(
            lambda: JournalEntry.objects.filter(pk=reversal.pk).update(status=JournalEntry.Status.VOID),
            "cannot be voided",
        )
        reversal.refresh_from_db()
        self.assertEqual(reversal.status, JournalEntry.Status.POSTED)

    def test_deletion_cannot_leave_inconsistent_history(self):
        _, _, entry = self.pair("DEL")
        debit = entry.lines.get(debit__gt=0)
        entry.post()
        self.blocked(lambda: entry.delete(), "cannot be deleted")
        self.blocked(
            lambda: JournalEntry.objects.filter(pk=entry.pk).delete(),
            "cannot be deleted",
        )
        self.blocked(
            lambda: self._sql('DELETE FROM "Finance_journalentry" WHERE id = %s', [entry.pk]),
            "cannot be deleted",
        )

        JournalEntry.objects.filter(pk=entry.pk).update(status=JournalEntry.Status.VOID)
        leftover = JournalEntry.objects.create(
            date=date(2026, 7, 2),
            description="Draft leftover",
            reverses=entry,
        )
        self.blocked(
            lambda: leftover.delete(),
            "Cannot delete a reversal of a voided journal",
        )
        leftover.refresh_from_db()
        self.assertEqual(leftover.reverses_id, entry.pk)

        _, _, posted = self.pair("DELV")
        posted.post()
        voided = self.client.post(f"/api/finance/journal-entries/{posted.pk}/void/", {}, format="json")
        self.assertEqual(voided.status_code, 200, getattr(voided, "data", None))
        posted.refresh_from_db()
        reversal = JournalEntry.objects.get(reverses=posted)
        self.blocked(
            lambda: JournalEntry.objects.get(pk=posted.pk).delete(),
            "cannot be deleted",
        )
        self.blocked(
            lambda: reversal.delete(),
            "cannot be deleted",
        )
        self.blocked(
            lambda: self._sql('DELETE FROM "Finance_journalentry" WHERE id = %s', [reversal.pk]),
            "cannot be deleted",
        )
        self.blocked(
            lambda: debit.delete(),
            "cannot be changed",
        )
        self.assertEqual(JournalEntry.objects.filter(pk__in=[posted.pk, reversal.pk]).count(), 2)

    def test_line_shape_and_legitimate_post_void(self):
        asset, revenue, entry = self.pair("OK")
        self.blocked(
            lambda: self._sql(
                '''
                INSERT INTO "Finance_journalline"
                    (entry_id, account_id, description, debit, credit)
                VALUES (%s, %s, %s, %s, %s)
                ''',
                [entry.pk, asset.pk, "both", "1.00", "1.00"],
            ),
            "finance_journalline_debit_xor_credit",
        )
        posted = self.client.post(f"/api/finance/journal-entries/{entry.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, getattr(posted, "data", None))
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertIsNotNone(entry.posted_at)
        voided = self.client.post(f"/api/finance/journal-entries/{entry.pk}/void/", {}, format="json")
        self.assertEqual(voided.status_code, 200, getattr(voided, "data", None))
        entry.refresh_from_db()
        reversal = JournalEntry.objects.get(reverses=entry)
        self.assertEqual(entry.status, JournalEntry.Status.VOID)
        self.assertEqual(reversal.status, JournalEntry.Status.POSTED)
        self.assertEqual(reversal.get_total_debits(), reversal.get_total_credits())
        self.assertEqual(asset.balance, Decimal("0.00"))
        self.assertEqual(revenue.balance, Decimal("0.00"))

        pending = JournalEntry.objects.create(
            date=date(2026, 7, 3),
            description="Pending path",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=pending, account=asset, debit=Decimal("4.00"))
        JournalLine.objects.create(entry=pending, account=revenue, credit=Decimal("4.00"))
        JournalEntry.objects.filter(pk=pending.pk).update(status=JournalEntry.Status.PENDING)
        pending.refresh_from_db()
        self.assertEqual(pending.status, JournalEntry.Status.PENDING)
        pending.post()
        pending.refresh_from_db()
        self.assertEqual(pending.status, JournalEntry.Status.POSTED)
        self.assertIsNotNone(pending.posted_at)


class FinanceVoidCommitIntegrityTests(TransactionTestCase):
    serialized_rollback = True

    def test_commit_rejects_void_without_reversal(self):
        asset = Account.objects.create(code="CMT-CASH", name="Commit Cash", account_type="Asset")
        revenue = Account.objects.create(code="CMT-REV", name="Commit Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 7, 4),
            description="Commit void",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("9.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("9.00"))
        entry.post()
        with self.assertRaises(DatabaseError) as raised:
            with transaction.atomic():
                JournalEntry.objects.filter(pk=entry.pk).update(status=JournalEntry.Status.VOID)
        self.assertIn("must have a reversal", str(raised.exception))
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertFalse(JournalEntry.objects.filter(reverses=entry).exists())

    def test_legitimate_void_still_commits(self):
        user = grant(make_user(), "Finance.post_journal", "Finance.void_journal")
        client = APIClient()
        client.force_authenticate(user=user)
        asset = Account.objects.create(code="CMT2-CASH", name="Commit2 Cash", account_type="Asset")
        revenue = Account.objects.create(code="CMT2-REV", name="Commit2 Revenue", account_type="Revenue")
        entry = JournalEntry.objects.create(
            date=date(2026, 7, 4),
            description="Commit void ok",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("9.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("9.00"))
        posted = client.post(f"/api/finance/journal-entries/{entry.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, getattr(posted, "data", None))
        voided = client.post(f"/api/finance/journal-entries/{entry.pk}/void/", {}, format="json")
        self.assertEqual(voided.status_code, 200, getattr(voided, "data", None))
        entry.refresh_from_db()
        reversal = JournalEntry.objects.get(reverses=entry)
        self.assertEqual(entry.status, JournalEntry.Status.VOID)
        self.assertEqual(reversal.status, JournalEntry.Status.POSTED)


class AccountChartManagementTests(TestCase):
    def setUp(self):
        self.user = grant(
            make_user(),
            "Finance.view_account",
            "Finance.add_account",
            "Finance.change_account",
            "Finance.delete_account",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def account_codes(self, response):
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))
        return [row["code"] for row in response.data["results"]]

    def test_create_edit_keeps_identity_and_duplicate_code_is_rejected(self):
        created = self.client.post(
            "/api/finance/accounts/",
            {
                "code": "8100",
                "name": "Consulting",
                "account_type": "Revenue",
                "description": "Advisory",
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, getattr(created, "data", None))
        account_id = created.data["id"]
        offset = Account.objects.create(code="8199", name="Offset", account_type="Expense")
        entry = JournalEntry.objects.create(
            date=date(2026, 6, 2),
            description="Consulting invoice",
            status=JournalEntry.Status.DRAFT,
        )
        debit = JournalLine.objects.create(entry=entry, account=offset, debit=Decimal("12.50"))
        credit = JournalLine.objects.create(entry=entry, account_id=account_id, credit=Decimal("12.50"))
        entry.post()
        original_lines = line_rows(entry)

        updated = self.client.put(
            f"/api/finance/accounts/{account_id}/",
            {
                "code": "8100",
                "name": "Consulting income",
                "account_type": "Revenue",
                "description": "Advisory fees",
            },
            format="json",
        )
        self.assertEqual(updated.status_code, 200, getattr(updated, "data", None))
        self.assertEqual(updated.data["id"], account_id)
        self.assertEqual(updated.data["code"], "8100")
        self.assertEqual(updated.data["name"], "Consulting income")
        account = Account.objects.get(pk=account_id)
        self.assertEqual(account.name, "Consulting income")
        self.assertTrue(account.is_active)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertEqual(line_rows(entry), original_lines)
        self.assertEqual(JournalLine.objects.get(pk=credit.pk).account_id, account_id)
        self.assertEqual(debit.account_id, offset.pk)

        duplicate = self.client.post(
            "/api/finance/accounts/",
            {"code": "8100", "name": "Other", "account_type": "Expense"},
            format="json",
        )
        self.assertEqual(duplicate.status_code, 400)
        self.assertIn("code", duplicate.data)
        self.assertEqual(Account.objects.filter(code="8100").count(), 1)

    def test_permission_denied_does_not_change_accounts(self):
        account = Account.objects.create(code="8200", name="Utilities", account_type="Expense")
        viewer = grant(make_user(), "Finance.view_account")
        client = APIClient()
        client.force_authenticate(user=viewer)
        before = Account.objects.count()

        created = client.post(
            "/api/finance/accounts/",
            {"code": "8201", "name": "New", "account_type": "Asset"},
            format="json",
        )
        edited = client.put(
            f"/api/finance/accounts/{account.pk}/",
            {"code": "8200", "name": "Changed", "account_type": "Expense"},
            format="json",
        )
        deleted = client.delete(f"/api/finance/accounts/{account.pk}/")

        self.assertEqual(created.status_code, 403)
        self.assertEqual(edited.status_code, 403)
        self.assertEqual(deleted.status_code, 403)
        account.refresh_from_db()
        self.assertEqual(account.name, "Utilities")
        self.assertTrue(account.is_active)
        self.assertEqual(Account.objects.count(), before)
        self.assertFalse(Account.objects.filter(code="8201").exists())

    def test_deactivated_account_with_posted_balance_stays_on_trial_balance(self):
        asset = Account.objects.create(code="8300", name="Petty", account_type="Asset")
        revenue = Account.objects.create(code="8301", name="Fees", account_type="Revenue")
        unused = Account.objects.create(
            code="8302", name="Unused", account_type="Expense", is_active=False
        )
        active_unused = Account.objects.create(code="8303", name="Idle", account_type="Asset")
        entry = JournalEntry.objects.create(
            date=date(2026, 6, 2),
            description="Petty receipt",
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(entry=entry, account=asset, debit=Decimal("40.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("40.00"))
        entry.post()
        original_lines = line_rows(entry)

        deactivated = self.client.delete(f"/api/finance/accounts/{asset.pk}/")
        self.assertEqual(deactivated.status_code, 200, getattr(deactivated, "data", None))
        self.assertEqual(deactivated.data["detail"], "Account deactivated.")
        asset.refresh_from_db()
        self.assertFalse(asset.is_active)
        self.assertTrue(Account.objects.filter(pk=asset.pk).exists())
        self.assertEqual(asset.balance, Decimal("40.00"))
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertEqual(line_rows(entry), original_lines)

        listed = self.account_codes(self.client.get("/api/finance/accounts/"))
        self.assertNotIn("8300", listed)
        self.assertIn("8301", listed)

        trial = self.client.get("/api/finance/trial-balance/")
        self.assertEqual(trial.status_code, 200, getattr(trial, "data", None))
        rows = {row["code"]: row for row in trial.data["accounts"]}
        self.assertEqual(Decimal(rows["8300"]["debit"]), Decimal("40.00"))
        self.assertEqual(Decimal(rows["8300"]["credit"]), Decimal("0.00"))
        self.assertEqual(rows["8300"]["name"], "Petty")
        self.assertEqual(rows["8300"]["account_type"], "Asset")
        self.assertEqual(Decimal(rows["8301"]["credit"]), Decimal("40.00"))
        self.assertNotIn("8302", rows)
        self.assertNotIn(active_unused.code, rows)
        self.assertTrue(trial.data["balanced"])
        self.assertEqual(Decimal(trial.data["total_debit"]), Decimal("40.00"))
        self.assertEqual(Decimal(trial.data["total_credit"]), Decimal("40.00"))

        outside = self.client.get("/api/finance/trial-balance/", {"date_from": "2026-08-01"})
        self.assertEqual(outside.status_code, 200, getattr(outside, "data", None))
        self.assertNotIn("8300", [row["code"] for row in outside.data["accounts"]])
        self.assertEqual(unused.journal_lines.count(), 0)

