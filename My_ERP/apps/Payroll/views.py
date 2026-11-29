import csv
import io
import calendar
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.core.exceptions import ValidationError

from rest_framework import generics, status
from rest_framework.views import APIView
from rest_framework.response import Response
from apps.Users.permissions import HasPerm, NexaAuthPhaseMixin

from apps.Finance.models import Account, JournalEntry, JournalLine
from .models import Department, Employee, PayrollRun, Payslip
from .serializers import (
    DepartmentSerializer,
    EmployeeSerializer,
    EmployeeListSerializer,
    PayrollRunSerializer,
    PayrollRunListSerializer,
    PayslipSerializer,
)
from .tax_engine import calculate_payslip


# ── Helpers ───────────────────────────────────────────────────

def get_user(request):
    return request.user if request.user.is_authenticated else None


def csv_response(filename, headers, rows):
    """Return a CSV file as an HTTP response."""
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return response


class PayrollJournalError(Exception):
    """The payroll journal cannot be built, so nothing may be saved."""


# Exact active-account codes. 2500 NHIF Payable is intentionally absent.
PAYROLL_JOURNAL_ROLES = (
    ('salaries', '5100', Account.AccountType.EXPENSE, 'debit', 'Gross payroll cost'),
    ('employer_nssf', '6000', Account.AccountType.EXPENSE, 'debit', 'Employer NSSF'),
    ('employer_housing', '6100', Account.AccountType.EXPENSE, 'debit', 'Employer housing levy'),
    ('paye', '2300', Account.AccountType.LIABILITY, 'credit', 'PAYE withheld — due to KRA'),
    ('nssf', '2400', Account.AccountType.LIABILITY, 'credit', 'NSSF (employee + employer) — due to NSSF'),
    ('shif', '2700', Account.AccountType.LIABILITY, 'credit', 'SHIF — due to SHA'),
    ('housing', '2800', Account.AccountType.LIABILITY, 'credit', 'Housing Levy (employee + employer) — due to NHFC'),
    ('accrued', '2100', Account.AccountType.LIABILITY, 'credit', 'Net salaries payable to employees'),
)


def _money(value):
    return Decimal(str(value)).quantize(Decimal('0.01'))


def _validation_detail(exc):
    if isinstance(exc, ValidationError):
        messages = getattr(exc, 'messages', None)
        if messages:
            return messages[0]
    return str(exc)


def _stored_payroll_amounts(run):
    """Read stored payslip fields. Do not recalculate statutory deductions."""
    payslips = list(run.payslips.all())

    def total(attr):
        return _money(sum((getattr(slip, attr) for slip in payslips), Decimal('0.00')))

    gross = total('gross_salary')
    paye = total('paye')
    employee_nssf = total('nssf_total')
    shif = total('shif')
    employee_housing = total('housing_levy')
    employer_nssf = total('employer_nssf')
    employer_housing = total('employer_housing')
    stored_net = total('net_pay')

    for label, amount in (
        ('Gross salary', gross),
        ('PAYE', paye),
        ('Employee NSSF', employee_nssf),
        ('SHIF', shif),
        ('Employee housing levy', employee_housing),
        ('Employer NSSF', employer_nssf),
        ('Employer housing levy', employer_housing),
        ('Net pay', stored_net),
    ):
        if amount < 0:
            raise PayrollJournalError(f'{label} cannot be negative.')

    expected_net = _money(gross - paye - employee_nssf - shif - employee_housing)
    if stored_net != expected_net:
        raise PayrollJournalError(
            'Stored net pay does not reconcile to gross salary less employee deductions. '
            f'Stored net: {stored_net}, expected net: {expected_net}.'
        )

    return {
        'salaries': gross,
        'employer_nssf': employer_nssf,
        'employer_housing': employer_housing,
        'paye': paye,
        'nssf': _money(employee_nssf + employer_nssf),
        'shif': shif,
        'housing': _money(employee_housing + employer_housing),
        'accrued': stored_net,
    }


def build_payroll_journal_lines(run):
    """Resolve the approved accounts and return balanced journal lines."""
    amounts = _stored_payroll_amounts(run)
    needed = [role for role in PAYROLL_JOURNAL_ROLES if amounts[role[0]] > 0]
    found = {
        account.code: account
        for account in Account.objects.filter(
            code__in=[role[1] for role in needed],
            is_active=True,
        )
    }

    lines = []
    seen = {}
    for key, code, expected_type, side, description in needed:
        account = found.get(code)
        if account is None:
            raise PayrollJournalError(
                f'Active account {code} is required for this payroll journal.'
            )
        if account.account_type != expected_type:
            raise PayrollJournalError(
                f'Account {code} must be a {expected_type} account.'
            )
        previous = seen.get(account.pk)
        if previous is not None:
            raise PayrollJournalError(
                f'Account {code} is assigned to conflicting payroll roles '
                f'({previous} and {key}).'
            )
        seen[account.pk] = key
        amount = amounts[key]
        lines.append({
            'account': account,
            'debit': amount if side == 'debit' else Decimal('0.00'),
            'credit': amount if side == 'credit' else Decimal('0.00'),
            'description': description,
        })

    debits = _money(sum((line['debit'] for line in lines), Decimal('0.00')))
    credits = _money(sum((line['credit'] for line in lines), Decimal('0.00')))
    if debits != credits:
        raise PayrollJournalError(
            f'Payroll journal is not balanced. Debits: {debits}, Credits: {credits}.'
        )
    if len(lines) < 2:
        raise PayrollJournalError('A payroll journal must have at least 2 lines.')
    return lines


def create_posted_payroll_journal(run, lines, user):
    entry = JournalEntry.objects.create(
        date=timezone.now().date(),
        description=f'Payroll — {run.period_label}',
        source=JournalEntry.Source.PAYROLL,
        status=JournalEntry.Status.DRAFT,
        notes=f'Auto-generated. Run: {run.reference}. Approved by: {user}',
        created_by=user,
    )
    JournalLine.objects.bulk_create([
        JournalLine(
            entry=entry,
            account=line['account'],
            debit=line['debit'],
            credit=line['credit'],
            description=line['description'],
        )
        for line in lines
    ])
    entry.post()
    return entry


# ── Departments ───────────────────────────────────────────────

class DepartmentListCreateView(NexaAuthPhaseMixin, generics.ListCreateAPIView):
    permission_classes = [HasPerm]
    required_permissions = {
        "GET": ("Payroll.view_department",),
        "POST": ("Payroll.add_department",),
    }
    serializer_class = DepartmentSerializer
    queryset         = Department.objects.all()


class DepartmentDetailView(NexaAuthPhaseMixin, generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [HasPerm]
    required_permissions = {
        "GET": ("Payroll.view_department",),
        "PUT": ("Payroll.change_department",),
        "PATCH": ("Payroll.change_department",),
        "DELETE": ("Payroll.delete_department",),
    }
    serializer_class = DepartmentSerializer
    queryset         = Department.objects.all()


# ── Employees ─────────────────────────────────────────────────

class EmployeeListCreateView(NexaAuthPhaseMixin, generics.ListCreateAPIView):
    permission_classes = [HasPerm]
    required_permissions = {
        "GET": ("Payroll.view_employee",),
        "POST": ("Payroll.view_payroll_payment_details",),
    }
    def get_serializer_class(self):
        return EmployeeSerializer if self.request.method == 'POST' else EmployeeListSerializer

    def get_queryset(self):
        qs = Employee.objects.select_related('department').all()
        if s := self.request.query_params.get('status'):
            qs = qs.filter(status=s)
        if d := self.request.query_params.get('department'):
            qs = qs.filter(department_id=d)
        if t := self.request.query_params.get('employment_type'):
            qs = qs.filter(employment_type=t)
        return qs


class EmployeeDetailView(NexaAuthPhaseMixin, generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [HasPerm]
    required_permissions = {
        "GET": ("Payroll.view_payroll_payment_details",),
        "PUT": ("Payroll.view_payroll_payment_details",),
        "DELETE": ("Payroll.view_payroll_payment_details",),
    }
    serializer_class = EmployeeSerializer
    queryset         = Employee.objects.select_related('department').all()

    def destroy(self, request, *args, **kwargs):
        employee = self.get_object()
        employee.status          = Employee.Status.TERMINATED
        employee.date_terminated = timezone.now().date()
        employee.save()
        return Response(
            {'detail': f'{employee.full_name} has been terminated.'},
            status=status.HTTP_200_OK,
        )


# ── Payroll Runs ──────────────────────────────────────────────

class PayrollRunListCreateView(NexaAuthPhaseMixin, generics.ListCreateAPIView):
    permission_classes = [HasPerm]
    required_permissions = {
        "GET": ("Payroll.view_payrollrun",),
        "POST": ("Payroll.add_payrollrun",),
    }
    def get_serializer_class(self):
        return PayrollRunSerializer if self.request.method == 'POST' else PayrollRunListSerializer

    def get_queryset(self):
        qs = PayrollRun.objects.all()
        if s := self.request.query_params.get('status'):
            qs = qs.filter(status=s)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=get_user(self.request))


class PayrollRunDetailView(NexaAuthPhaseMixin, generics.RetrieveAPIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Payroll.view_payrollrun",)}
    serializer_class = PayrollRunSerializer
    queryset         = PayrollRun.objects.prefetch_related(
        'payslips__employee__department'
    ).all()


# ── Stage 2: Calculate Payslips ───────────────────────────────

class CalculatePayrollView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"POST": ("Payroll.calculate_payroll",)}
    """
    POST /api/payroll/runs/<id>/calculate/

    Calculates payslips for all active employees.
    Run must be in DRAFT status.
    Can be re-run to recalculate (deletes existing payslips first).
    Does NOT post to GL — that happens at Finance approval.
    """
    @transaction.atomic
    def post(self, request, pk):
        run = get_object_or_404(PayrollRun, pk=pk)

        if run.status != PayrollRun.Status.DRAFT:
            return Response(
                {'detail': f'Cannot calculate payslips for a run with status "{run.status}". Reset to Draft first.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        employees = Employee.objects.filter(status=Employee.Status.ACTIVE).select_related('department')
        if not employees.exists():
            return Response(
                {'detail': 'No active employees found.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Clear existing payslips for re-calculation
        run.payslips.all().delete()

        payslips = []
        for emp in employees:
            calc = calculate_payslip(emp.gross_salary, emp.insurance_premium)
            payslips.append(Payslip(
                run                 = run,
                employee            = emp,
                status              = Payslip.Status.DRAFT,
                basic_salary        = emp.basic_salary,
                house_allowance     = emp.house_allowance,
                transport_allowance = emp.transport_allowance,
                other_allowances    = emp.other_allowances,
                gross_salary        = calc['gross_salary'],
                paye                = calc['paye'],
                nssf_tier1          = calc['nssf_tier1'],
                nssf_tier2          = calc['nssf_tier2'],
                nssf_total          = calc['nssf_total'],
                shif                = calc['shif'],
                housing_levy        = calc['housing_levy'],
                total_deductions    = calc['total_deductions'],
                employer_nssf       = calc['employer_nssf'],
                employer_housing    = calc['employer_housing'],
                net_pay             = calc['net_pay'],
                taxable_income      = calc['taxable_income'],
                personal_relief     = calc['personal_relief'],
            ))

        Payslip.objects.bulk_create(payslips)

        totals = run.get_totals()
        return Response({
            'detail':  f'{totals["employee_count"]} payslips calculated.',
            'totals':  totals,
        }, status=status.HTTP_200_OK)


# ── Stage 3a: Submit for HR Approval ─────────────────────────

class SubmitPayrollView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"POST": ("Payroll.submit_payroll",)}
    """
    POST /api/payroll/runs/<id>/submit/
    Moves run from DRAFT → SUBMITTED (awaiting HR approval).
    """
    def post(self, request, pk):
        run = get_object_or_404(PayrollRun, pk=pk)
        try:
            run.submit(get_user(request))
        except ValidationError as e:
            return Response({'detail': e.message}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'detail': f'{run.reference} submitted for HR approval.',
            'status': run.status,
        })


# ── Stage 3b: HR Approval ─────────────────────────────────────

class ApproveHRView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"POST": ("Payroll.approve_payroll_hr",)}
    """
    POST /api/payroll/runs/<id>/approve-hr/
    HR approves → APPROVED_HR (awaiting Finance approval).
    """
    def post(self, request, pk):
        run = get_object_or_404(PayrollRun, pk=pk)
        try:
            run.approve_hr(get_user(request))
        except ValidationError as e:
            return Response({'detail': e.message}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'detail': f'{run.reference} approved by HR. Awaiting Finance approval.',
            'status': run.status,
        })


# ── Stage 3c: Finance Approval + GL Posting ──────────────────

class ApproveFinanceView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"POST": ("Payroll.approve_payroll_finance",)}
    """
    POST /api/payroll/runs/<id>/approve-finance/

    Finance approves → APPROVED_FINANCE.
    Automatically posts journal entries to the GL:
      DR  Salaries & Wages Expense    (total gross)
      DR  Employer NSSF Expense       (employer NSSF)
      DR  Employer Housing Expense    (employer housing)
      CR  PAYE Payable                (total PAYE)
      CR  NSSF Payable                (employee + employer NSSF)
      CR  SHIF Payable                (total SHIF)
      CR  Housing Levy Payable        (employee + employer housing)
      CR  Accrued Salaries Payable    (total net pay)
    """
    @transaction.atomic
    def post(self, request, pk):
        run = get_object_or_404(PayrollRun.objects.select_for_update(), pk=pk)
        if run.status != PayrollRun.Status.APPROVED_HR:
            return Response(
                {'detail': 'Run must have HR approval before Finance approval.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if run.journal_entry_id:
            return Response(
                {'detail': 'This payroll run is already linked to a journal entry.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            lines = build_payroll_journal_lines(run)
        except PayrollJournalError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            user = get_user(request)
            run.approve_finance(user)
            entry = create_posted_payroll_journal(run, lines, user)
            run.journal_entry = entry
            run.save(update_fields=['journal_entry'])
        except Exception as exc:
            transaction.set_rollback(True)
            return Response(
                {'detail': _validation_detail(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response({
            'detail': f'{run.reference} approved by Finance and posted to GL.',
            'status': run.status,
            'journal_entry_id': run.journal_entry_id,
        })


# ── Reject ────────────────────────────────────────────────────

class RejectPayrollView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"POST": ("Payroll.reject_payroll",)}
    """
    POST /api/payroll/runs/<id>/reject/
    Body: { "reason": "..." }
    """
    def post(self, request, pk):
        run    = get_object_or_404(PayrollRun, pk=pk)
        reason = request.data.get('reason', '').strip()
        try:
            run.reject(get_user(request), reason)
        except ValidationError as e:
            return Response({'detail': e.message}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'detail': f'{run.reference} rejected.',
            'reason': reason,
            'status': run.status,
        })


# ── Mark Paid ─────────────────────────────────────────────────

class MarkPaidView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"POST": ("Payroll.mark_payroll_paid",)}
    """
    POST /api/payroll/runs/<id>/mark-paid/
    Records that bank transfers have been made.
    """
    def post(self, request, pk):
        run = get_object_or_404(PayrollRun, pk=pk)
        try:
            run.mark_paid(get_user(request))
        except ValidationError as e:
            return Response({'detail': e.message}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'detail': f'{run.reference} marked as paid.',
            'status': run.status,
        })


# ── Payslips ──────────────────────────────────────────────────

class PayrollRunPayslipsView(NexaAuthPhaseMixin, generics.ListAPIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Payroll.view_payroll_payment_details",)}
    serializer_class = PayslipSerializer

    def get_queryset(self):
        run = get_object_or_404(PayrollRun, pk=self.kwargs['pk'])
        return run.payslips.select_related('employee__department').all()


class PayslipDetailView(NexaAuthPhaseMixin, generics.RetrieveAPIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Payroll.view_payroll_payment_details",)}
    serializer_class = PayslipSerializer
    queryset         = Payslip.objects.select_related('employee__department', 'run').all()


# ── Stage 5: Bank Payment File ────────────────────────────────

class PaymentFileView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Payroll.download_payment_file",)}
    """
    GET /api/payroll/runs/<id>/payment-file/

    Downloads a generic bank transfer CSV file.
    Format: Employee Name | Bank | Branch | Account | Amount | Reference
    Compatible with most Kenyan bank bulk payment portals.
    """
    def get(self, request, pk):
        run = get_object_or_404(PayrollRun, pk=pk)

        if run.status not in (
            PayrollRun.Status.APPROVED_FINANCE,
            PayrollRun.Status.PAID,
        ):
            return Response(
                {'detail': 'Payment file only available after Finance approval.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        journal = run.journal_entry
        if journal is None or journal.status != JournalEntry.Status.POSTED:
            return Response(
                {'detail': 'Payment file requires a posted payroll journal.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payslips = run.payslips.select_related('employee').filter(
            employee__payment_method=Employee.PaymentMethod.BANK_TRANSFER
        )

        headers = [
            'Employee Number', 'Employee Name', 'Bank Name', 'Branch',
            'Account Number', 'Net Pay (KES)', 'Payment Reference', 'Period',
        ]
        rows = []
        for p in payslips:
            rows.append([
                p.employee.employee_number,
                p.employee.full_name,
                p.employee.bank_name,
                p.employee.bank_branch,
                p.employee.account_number,
                p.net_pay,
                f'{run.reference}-{p.employee.employee_number}',
                run.period_label,
            ])

        return csv_response(
            filename=f'payment_file_{run.reference}.csv',
            headers=headers,
            rows=rows,
        )


# ── Stage 6: Statutory Remittance Reports ─────────────────────

class P10ReportView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Payroll.download_statutory_return",)}
    """
    GET /api/payroll/runs/<id>/p10/

    KRA P10 Monthly PAYE Return (CSV format).
    Columns required by KRA iTax system.
    """
    def get(self, request, pk):
        run = get_object_or_404(PayrollRun, pk=pk)
        if not run.payslips.exists():
            return Response({'detail': 'No payslips found.'}, status=status.HTTP_400_BAD_REQUEST)

        headers = [
            'PIN of Employee', 'Employee Name', 'Gross Pay',
            'Taxable Pay', 'Tax Before Relief', 'Personal Relief',
            'Insurance Relief', 'PAYE Tax', 'Month', 'Year',
        ]
        rows = []
        for p in run.payslips.select_related('employee').all():
            rows.append([
                p.employee.kra_pin,
                p.employee.full_name,
                p.gross_salary,
                p.taxable_income,
                p.paye + p.personal_relief,  # gross tax before relief
                p.personal_relief,
                0,                            # insurance relief — extend if needed
                p.paye,
                run.period_month,
                run.period_year,
            ])

        return csv_response(
            filename=f'P10_PAYE_{run.reference}.csv',
            headers=headers,
            rows=rows,
        )


class NSSFRemittanceView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Payroll.download_statutory_return",)}
    """
    GET /api/payroll/runs/<id>/nssf/

    NSSF monthly remittance schedule.
    """
    def get(self, request, pk):
        run = get_object_or_404(PayrollRun, pk=pk)
        if not run.payslips.exists():
            return Response({'detail': 'No payslips found.'}, status=status.HTTP_400_BAD_REQUEST)

        headers = [
            'NSSF Number', 'Employee Name', 'ID Number',
            'Gross Salary', 'Tier I (Employee)', 'Tier II (Employee)',
            'Total Employee', 'Total Employer', 'Total Contribution',
            'Month', 'Year',
        ]
        rows = []
        for p in run.payslips.select_related('employee').all():
            rows.append([
                p.employee.nssf_number,
                p.employee.full_name,
                p.employee.national_id,
                p.gross_salary,
                p.nssf_tier1,
                p.nssf_tier2,
                p.nssf_total,
                p.employer_nssf,
                p.nssf_total + p.employer_nssf,
                run.period_month,
                run.period_year,
            ])

        return csv_response(
            filename=f'NSSF_Remittance_{run.reference}.csv',
            headers=headers,
            rows=rows,
        )


class SHIFRemittanceView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Payroll.download_statutory_return",)}
    """
    GET /api/payroll/runs/<id>/shif/

    SHIF (Social Health Insurance Fund) monthly remittance schedule.
    """
    def get(self, request, pk):
        run = get_object_or_404(PayrollRun, pk=pk)
        if not run.payslips.exists():
            return Response({'detail': 'No payslips found.'}, status=status.HTTP_400_BAD_REQUEST)

        headers = [
            'SHIF Number', 'Employee Name', 'ID Number',
            'Gross Salary', 'SHIF Contribution (2.75%)',
            'Month', 'Year',
        ]
        rows = []
        for p in run.payslips.select_related('employee').all():
            rows.append([
                p.employee.shif_number,
                p.employee.full_name,
                p.employee.national_id,
                p.gross_salary,
                p.shif,
                run.period_month,
                run.period_year,
            ])

        return csv_response(
            filename=f'SHIF_Remittance_{run.reference}.csv',
            headers=headers,
            rows=rows,
        )


class HousingLevyView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Payroll.download_statutory_return",)}
    """
    GET /api/payroll/runs/<id>/housing-levy/

    Affordable Housing Levy remittance schedule.
    """
    def get(self, request, pk):
        run = get_object_or_404(PayrollRun, pk=pk)
        if not run.payslips.exists():
            return Response({'detail': 'No payslips found.'}, status=status.HTTP_400_BAD_REQUEST)

        headers = [
            'KRA PIN', 'Employee Name', 'ID Number',
            'Gross Salary',
            'Employee Levy (1.5%)', 'Employer Levy (1.5%)', 'Total Levy',
            'Month', 'Year',
        ]
        rows = []
        for p in run.payslips.select_related('employee').all():
            rows.append([
                p.employee.kra_pin,
                p.employee.full_name,
                p.employee.national_id,
                p.gross_salary,
                p.housing_levy,
                p.employer_housing,
                p.housing_levy + p.employer_housing,
                run.period_month,
                run.period_year,
            ])

        return csv_response(
            filename=f'HousingLevy_{run.reference}.csv',
            headers=headers,
            rows=rows,
        )


# ── Summary ───────────────────────────────────────────────────

class PayrollSummaryView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Payroll.view_payrollrun",)}
    """
    GET /api/payroll/runs/<id>/summary/

    Returns a full payroll cost summary including employer contributions
    and total cost to company (CTC).
    """
    def get(self, request, pk):
        run = get_object_or_404(PayrollRun, pk=pk)
        totals = run.get_totals()

        emp_nssf    = sum(p.employer_nssf    for p in run.payslips.all())
        emp_housing = sum(p.employer_housing for p in run.payslips.all())

        return Response({
            'reference':          run.reference,
            'period':             run.period_label,
            'status':             run.status,
            'employee_count':     totals['employee_count'],

            # Employee costs
            'total_gross':        totals['total_gross'],
            'total_paye':         totals['total_paye'],
            'total_nssf_employee':totals['total_nssf'],
            'total_shif':         totals['total_shif'],
            'total_housing_employee': totals['total_housing'],
            'total_deductions':   (
                totals['total_paye'] + totals['total_nssf'] +
                totals['total_shif'] + totals['total_housing']
            ),
            'total_net_pay':      totals['total_net'],

            # Employer costs
            'employer_nssf':      emp_nssf,
            'employer_housing':   emp_housing,

            # Total cost to company
            'total_ctc':          totals['total_gross'] + emp_nssf + emp_housing,

            # Statutory remittances due
            'kra_paye_due':       totals['total_paye'],
            'nssf_due':           totals['total_nssf'] + emp_nssf,
            'shif_due':           totals['total_shif'],
            'housing_levy_due':   totals['total_housing'] + emp_housing,
        })