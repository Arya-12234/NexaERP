from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from apps.Finance.models import Account, JournalEntry, JournalLine
from apps.Payroll.models import Department, Employee, PayrollRun, Payslip
from apps.Users.tests import assert_protected, grant, make_user

ENDPOINTS = [
    ("get", "/api/payroll/employees/", ("Payroll.view_employee",)),
    ("post", "/api/payroll/employees/", ("Payroll.view_payroll_payment_details",)),
    ("get", "/api/payroll/employees/999999/", ("Payroll.view_payroll_payment_details",)),
    ("put", "/api/payroll/employees/999999/", ("Payroll.view_payroll_payment_details",)),
    ("delete", "/api/payroll/employees/999999/", ("Payroll.view_payroll_payment_details",)),
    ("get", "/api/payroll/runs/", ("Payroll.view_payrollrun",)),
    ("post", "/api/payroll/runs/", ("Payroll.add_payrollrun",)),
    ("get", "/api/payroll/runs/999999/", ("Payroll.view_payrollrun",)),
    ("post", "/api/payroll/runs/999999/calculate/", ("Payroll.calculate_payroll",)),
    ("post", "/api/payroll/runs/999999/submit/", ("Payroll.submit_payroll",)),
    ("post", "/api/payroll/runs/999999/approve-hr/", ("Payroll.approve_payroll_hr",)),
    ("post", "/api/payroll/runs/999999/approve-finance/", ("Payroll.approve_payroll_finance",)),
    ("post", "/api/payroll/runs/999999/reject/", ("Payroll.reject_payroll",)),
    ("post", "/api/payroll/runs/999999/mark-paid/", ("Payroll.mark_payroll_paid",)),
    ("get", "/api/payroll/runs/999999/payslips/", ("Payroll.view_payroll_payment_details",)),
    ("get", "/api/payroll/runs/999999/summary/", ("Payroll.view_payrollrun",)),
    ("get", "/api/payroll/payslips/999999/", ("Payroll.view_payroll_payment_details",)),
    ("get", "/api/payroll/runs/999999/payment-file/", ("Payroll.download_payment_file",)),
    ("get", "/api/payroll/runs/999999/p10/", ("Payroll.download_statutory_return",)),
    ("get", "/api/payroll/runs/999999/nssf/", ("Payroll.download_statutory_return",)),
    ("get", "/api/payroll/runs/999999/shif/", ("Payroll.download_statutory_return",)),
    ("get", "/api/payroll/runs/999999/housing-levy/", ("Payroll.download_statutory_return",)),
]


def employee():
    return Employee.objects.create(
        first_name="Ada",
        last_name="Lovelace",
        email=f"ada{Employee.objects.count()}@example.com",
        national_id=f"ID{Employee.objects.count() + 1}",
        job_title="Accountant",
        date_joined=date(2026, 1, 1),
        basic_salary=Decimal("50000.00"),
        status=Employee.Status.ACTIVE,
    )


def run(status, month):
    return PayrollRun.objects.create(period_year=2026, period_month=month, status=status)


class PayrollEndpointPermissionTests(TestCase):
    def test_department_methods_use_department_permissions(self):
        assert_protected(self, "get", "/api/payroll/departments/", ("Payroll.view_department",))
        assert_protected(self, "head", "/api/payroll/departments/", ("Payroll.view_department",))
        assert_protected(self, "post", "/api/payroll/departments/", ("Payroll.add_department",))
        assert_protected(self, "get", "/api/payroll/departments/999999/", ("Payroll.view_department",))
        assert_protected(self, "put", "/api/payroll/departments/999999/", ("Payroll.change_department",))
        assert_protected(self, "patch", "/api/payroll/departments/999999/", ("Payroll.change_department",))
        assert_protected(self, "delete", "/api/payroll/departments/999999/", ("Payroll.delete_department",))

    def test_authorized_user_can_create_a_department(self):
        client = APIClient()
        client.force_authenticate(user=grant(make_user(), "Payroll.add_department"))
        response = client.post("/api/payroll/departments/", {"name": "Finance"}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertTrue(Department.objects.filter(name="Finance").exists())

    def test_every_protected_payroll_endpoint(self):
        for method, url, perms in ENDPOINTS:
            with self.subTest(method=method, url=url):
                assert_protected(self, method, url, perms)

    def test_rejected_payroll_mutations_do_not_write(self):
        worker = employee()
        draft = run(PayrollRun.Status.DRAFT, 1)
        payable = run(PayrollRun.Status.APPROVED_FINANCE, 2)
        denied = APIClient()
        denied.force_authenticate(user=grant(make_user(), "Payroll.view_employee"))
        for client in (APIClient(), denied):
            calculate = client.post(f"/api/payroll/runs/{draft.pk}/calculate/", {}, format="json")
            mark_paid = client.post(f"/api/payroll/runs/{payable.pk}/mark-paid/", {}, format="json")
            terminate = client.delete(f"/api/payroll/employees/{worker.pk}/")
            self.assertIn(calculate.status_code, (401, 403))
            self.assertIn(mark_paid.status_code, (401, 403))
            self.assertIn(terminate.status_code, (401, 403))
        draft.refresh_from_db()
        payable.refresh_from_db()
        worker.refresh_from_db()
        self.assertEqual(draft.status, PayrollRun.Status.DRAFT)
        self.assertEqual(payable.status, PayrollRun.Status.APPROVED_FINANCE)
        self.assertIsNone(payable.paid_at)
        self.assertEqual(worker.status, Employee.Status.ACTIVE)
        self.assertEqual(Payslip.objects.count(), 0)

    def test_permitted_user_and_superuser_can_mark_paid(self):
        for superuser in (False, True):
            with self.subTest(superuser=superuser):
                payable = run(PayrollRun.Status.APPROVED_FINANCE, 3 if superuser else 4)
                user = make_user(superuser=superuser)
                if not superuser:
                    user = grant(user, "Payroll.mark_payroll_paid")
                client = APIClient()
                client.force_authenticate(user=user)
                response = client.post(f"/api/payroll/runs/{payable.pk}/mark-paid/", {}, format="json")
                self.assertEqual(response.status_code, 200, getattr(response, "data", None))
                payable.refresh_from_db()
                self.assertEqual(payable.status, PayrollRun.Status.PAID)


GROSS = Decimal("100000.00")
PAYE = Decimal("21735.35")
EMPLOYEE_NSSF = Decimal("2160.00")
SHIF = Decimal("2750.00")
EMPLOYEE_HOUSING = Decimal("1500.00")
EMPLOYER_NSSF = Decimal("2160.00")
EMPLOYER_HOUSING = Decimal("1500.00")
NET = Decimal("71854.65")
JOURNAL_TOTAL = Decimal("103660.00")

PAYROLL_CHART = (
    ("5100", "Salaries & Wages", Account.AccountType.EXPENSE),
    ("6000", "Employer NSSF Expense", Account.AccountType.EXPENSE),
    ("6100", "Employer Housing Levy Expense", Account.AccountType.EXPENSE),
    ("2300", "PAYE Payable", Account.AccountType.LIABILITY),
    ("2400", "NSSF Payable", Account.AccountType.LIABILITY),
    ("2700", "SHIF Payable", Account.AccountType.LIABILITY),
    ("2800", "Housing Levy Payable", Account.AccountType.LIABILITY),
    ("2100", "Accrued Salaries Payable", Account.AccountType.LIABILITY),
    ("2500", "NHIF Payable", Account.AccountType.LIABILITY),
)


def payroll_chart():
    for code, name, account_type in PAYROLL_CHART:
        Account.objects.create(code=code, name=name, account_type=account_type, is_active=True)


def example_run(month, status=PayrollRun.Status.APPROVED_HR, **overrides):
    worker = employee()
    worker.basic_salary = GROSS
    worker.bank_name = "Example Bank"
    worker.bank_branch = "Nairobi"
    worker.account_number = "001234"
    worker.save()
    payroll = run(status, month)
    payslip = {
        "basic_salary": GROSS,
        "gross_salary": GROSS,
        "paye": PAYE,
        "nssf_tier1": Decimal("420.00"),
        "nssf_tier2": Decimal("1740.00"),
        "nssf_total": EMPLOYEE_NSSF,
        "shif": SHIF,
        "housing_levy": EMPLOYEE_HOUSING,
        "total_deductions": PAYE + EMPLOYEE_NSSF + SHIF + EMPLOYEE_HOUSING,
        "employer_nssf": EMPLOYER_NSSF,
        "employer_housing": EMPLOYER_HOUSING,
        "net_pay": NET,
        "taxable_income": Decimal("97840.00"),
        "personal_relief": Decimal("2400.00"),
    }
    payslip.update(overrides)
    Payslip.objects.create(run=payroll, employee=worker, **payslip)
    return payroll


def finance_client():
    user = grant(
        make_user(),
        "Payroll.approve_payroll_finance",
        "Payroll.download_payment_file",
    )
    client = APIClient()
    client.force_authenticate(user=user)
    return client


class PayrollFinanceJournalTests(TestCase):
    def setUp(self):
        payroll_chart()
        self.client = finance_client()

    def approve(self, payroll):
        return self.client.post(
            f"/api/payroll/runs/{payroll.pk}/approve-finance/",
            {},
            format="json",
        )

    def test_example_run_posts_one_balanced_journal(self):
        payroll = example_run(5)
        response = self.approve(payroll)
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))

        payroll.refresh_from_db()
        self.assertEqual(payroll.status, PayrollRun.Status.APPROVED_FINANCE)
        self.assertIsNotNone(payroll.finance_approved_at)
        self.assertEqual(JournalEntry.objects.count(), 1)
        entry = JournalEntry.objects.get()
        self.assertEqual(payroll.journal_entry_id, entry.pk)
        self.assertEqual(response.data["journal_entry_id"], entry.pk)
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        self.assertIsNotNone(entry.posted_at)
        self.assertIsNone(entry.reverses_id)
        self.assertFalse(JournalEntry.objects.filter(reverses=entry).exists())
        self.assertEqual(entry.source, JournalEntry.Source.PAYROLL)
        self.assertEqual(entry.get_total_debits(), JOURNAL_TOTAL)
        self.assertEqual(entry.get_total_credits(), JOURNAL_TOTAL)
        self.assertEqual(entry.lines.count(), 8)

        amounts = {
            line.account.code: (line.debit, line.credit)
            for line in entry.lines.select_related("account")
        }
        self.assertEqual(amounts["5100"], (GROSS, Decimal("0.00")))
        self.assertEqual(amounts["6000"], (EMPLOYER_NSSF, Decimal("0.00")))
        self.assertEqual(amounts["6100"], (EMPLOYER_HOUSING, Decimal("0.00")))
        self.assertEqual(amounts["2300"], (Decimal("0.00"), PAYE))
        self.assertEqual(amounts["2400"], (Decimal("0.00"), EMPLOYEE_NSSF + EMPLOYER_NSSF))
        self.assertEqual(amounts["2700"], (Decimal("0.00"), SHIF))
        self.assertEqual(amounts["2800"], (Decimal("0.00"), EMPLOYEE_HOUSING + EMPLOYER_HOUSING))
        self.assertEqual(amounts["2100"], (Decimal("0.00"), NET))
        self.assertNotIn("2500", amounts)

        self.assertEqual(Account.objects.get(code="5100").balance, GROSS)
        self.assertEqual(Account.objects.get(code="6000").balance, EMPLOYER_NSSF)
        self.assertEqual(Account.objects.get(code="6100").balance, EMPLOYER_HOUSING)
        self.assertEqual(Account.objects.get(code="2300").balance, PAYE)
        self.assertEqual(Account.objects.get(code="2400").balance, EMPLOYEE_NSSF + EMPLOYER_NSSF)
        self.assertEqual(Account.objects.get(code="2700").balance, SHIF)
        self.assertEqual(Account.objects.get(code="2800").balance, EMPLOYEE_HOUSING + EMPLOYER_HOUSING)
        self.assertEqual(Account.objects.get(code="2100").balance, NET)
        self.assertEqual(Decimal(Account.objects.get(code="2500").balance), Decimal("0.00"))

    def test_missing_required_account_leaves_run_unapproved(self):
        Account.objects.filter(code="6000").delete()
        payroll = example_run(6)
        response = self.approve(payroll)
        self.assertEqual(response.status_code, 400, getattr(response, "data", None))
        self.assertIn("6000", response.data["detail"])
        payroll.refresh_from_db()
        self.assertEqual(payroll.status, PayrollRun.Status.APPROVED_HR)
        self.assertIsNone(payroll.finance_approved_at)
        self.assertIsNone(payroll.journal_entry_id)
        self.assertEqual(JournalEntry.objects.count(), 0)
        self.assertEqual(JournalLine.objects.count(), 0)

    def test_wrong_account_type_leaves_run_unapproved(self):
        Account.objects.filter(code="5100").update(account_type=Account.AccountType.LIABILITY)
        payroll = example_run(7)
        response = self.approve(payroll)
        self.assertEqual(response.status_code, 400, getattr(response, "data", None))
        self.assertIn("5100", response.data["detail"])
        payroll.refresh_from_db()
        self.assertEqual(payroll.status, PayrollRun.Status.APPROVED_HR)
        self.assertIsNone(payroll.journal_entry_id)
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_net_pay_mismatch_leaves_run_unapproved(self):
        payroll = example_run(8, net_pay=NET - Decimal("0.01"))
        response = self.approve(payroll)
        self.assertEqual(response.status_code, 400, getattr(response, "data", None))
        self.assertIn("Stored net", response.data["detail"])
        payroll.refresh_from_db()
        self.assertEqual(payroll.status, PayrollRun.Status.APPROVED_HR)
        self.assertIsNone(payroll.finance_approved_at)
        self.assertIsNone(payroll.journal_entry_id)
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_zero_employer_nssf_omits_that_line(self):
        Account.objects.filter(code="6000").delete()
        payroll = example_run(9, employer_nssf=Decimal("0.00"))
        response = self.approve(payroll)
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))
        entry = JournalEntry.objects.get()
        codes = set(entry.lines.values_list("account__code", flat=True))
        self.assertNotIn("6000", codes)
        self.assertEqual(entry.lines.count(), 7)
        nssf_line = entry.lines.get(account__code="2400")
        self.assertEqual(nssf_line.credit, EMPLOYEE_NSSF)
        expected = GROSS + EMPLOYER_HOUSING
        self.assertEqual(entry.get_total_debits(), expected)
        self.assertEqual(entry.get_total_credits(), expected)

    def test_posting_failure_rolls_back_approval_and_journal(self):
        payroll = example_run(10)
        with patch(
            "apps.Finance.models.JournalEntry.post",
            side_effect=ValidationError("Entry is not balanced. Debits: 1.00, Credits: 2.00"),
        ):
            response = self.approve(payroll)
        self.assertEqual(response.status_code, 400, getattr(response, "data", None))
        self.assertNotEqual(response.status_code, 207)
        self.assertIn("not balanced", response.data["detail"])
        self.assertNotIn("Post manually", response.data["detail"])
        payroll.refresh_from_db()
        self.assertEqual(payroll.status, PayrollRun.Status.APPROVED_HR)
        self.assertIsNone(payroll.finance_approved_at)
        self.assertIsNone(payroll.finance_approved_by_id)
        self.assertIsNone(payroll.journal_entry_id)
        self.assertEqual(JournalEntry.objects.count(), 0)
        self.assertEqual(JournalLine.objects.count(), 0)

    def test_repeated_approval_does_not_create_another_journal(self):
        payroll = example_run(11)
        first = self.approve(payroll)
        self.assertEqual(first.status_code, 200, getattr(first, "data", None))
        journal_id = first.data["journal_entry_id"]
        second = self.approve(payroll)
        self.assertEqual(second.status_code, 400, getattr(second, "data", None))
        payroll.refresh_from_db()
        self.assertEqual(payroll.status, PayrollRun.Status.APPROVED_FINANCE)
        self.assertEqual(payroll.journal_entry_id, journal_id)
        self.assertEqual(JournalEntry.objects.count(), 1)

    def test_payment_file_rejects_missing_or_unposted_journal(self):
        missing = example_run(12, status=PayrollRun.Status.APPROVED_FINANCE)
        missing_response = self.client.get(f"/api/payroll/runs/{missing.pk}/payment-file/")
        self.assertEqual(missing_response.status_code, 400, getattr(missing_response, "data", None))
        self.assertIn("posted payroll journal", missing_response.data["detail"])
        self.assertNotIn("Content-Disposition", missing_response)

        draft_run = example_run(1, status=PayrollRun.Status.APPROVED_FINANCE)
        draft = JournalEntry.objects.create(
            date=date(2026, 1, 31),
            description="Unposted payroll",
            source=JournalEntry.Source.PAYROLL,
            status=JournalEntry.Status.DRAFT,
        )
        JournalLine.objects.create(
            entry=draft,
            account=Account.objects.get(code="5100"),
            debit=Decimal("10.00"),
        )
        JournalLine.objects.create(
            entry=draft,
            account=Account.objects.get(code="2100"),
            credit=Decimal("10.00"),
        )
        draft_run.journal_entry = draft
        draft_run.save(update_fields=["journal_entry"])
        draft_response = self.client.get(f"/api/payroll/runs/{draft_run.pk}/payment-file/")
        self.assertEqual(draft_response.status_code, 400, getattr(draft_response, "data", None))
        self.assertIn("posted payroll journal", draft_response.data["detail"])
        self.assertNotIn("Content-Disposition", draft_response)

    def test_payment_file_allowed_for_posted_journal(self):
        payroll = example_run(2)
        approved = self.approve(payroll)
        self.assertEqual(approved.status_code, 200, getattr(approved, "data", None))
        response = self.client.get(f"/api/payroll/runs/{payroll.pk}/payment-file/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("text/csv"))
        body = response.content.decode()
        self.assertIn("71854.65", body)
        self.assertIn("Ada Lovelace", body)

        payroll.status = PayrollRun.Status.PAID
        payroll.save(update_fields=["status"])
        paid = self.client.get(f"/api/payroll/runs/{payroll.pk}/payment-file/")
        self.assertEqual(paid.status_code, 200)
        self.assertTrue(paid["Content-Type"].startswith("text/csv"))
