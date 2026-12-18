from django.shortcuts import render

# Create your views here.
from rest_framework import generics, status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.views import APIView
from apps.Users.permissions import HasPerm, NexaAuthPhaseMixin
from django.shortcuts import get_object_or_404
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from decimal import Decimal

from .models import Account, JournalEntry, JournalLine


def _validation_detail(exc):
    """Return one validation message and never a traceback."""
    messages = getattr(exc, 'messages', None) or []
    if messages:
        return messages[0]
    return 'The journal could not be saved.'
from .serializers import (
    AccountSerializer,
    JournalEntrySerializer,
    JournalEntryListSerializer,
    TrialBalanceRowSerializer,
)


# ── Chart of Accounts ─────────────────────────────────────────

class AccountListCreateView(NexaAuthPhaseMixin, generics.ListCreateAPIView):
    permission_classes = [HasPerm]
    required_permissions = {
        "GET": ("Finance.view_account",),
        "POST": ("Finance.add_account",),
    }
    """
    GET  /api/finance/accounts/       — list all accounts
    POST /api/finance/accounts/       — create a new account
    """
    serializer_class = AccountSerializer

    def get_queryset(self):
        qs = Account.objects.filter(is_active=True)
        account_type = self.request.query_params.get('type')
        if account_type:
            qs = qs.filter(account_type__iexact=account_type)
        return qs


class AccountDetailView(NexaAuthPhaseMixin, generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [HasPerm]
    required_permissions = {
        "GET": ("Finance.view_account",),
        "PUT": ("Finance.change_account",),
        "DELETE": ("Finance.delete_account",),
    }
    """
    GET    /api/finance/accounts/<id>/  — retrieve account + live balance
    PUT    /api/finance/accounts/<id>/  — update account
    DELETE /api/finance/accounts/<id>/  — soft-delete (sets is_active=False)
    """
    serializer_class = AccountSerializer
    queryset = Account.objects.all()

    def destroy(self, request, *args, **kwargs):
        account = self.get_object()
        # Soft delete — never hard-delete accounts that have journal lines
        account.is_active = False
        account.save()
        return Response(
            {'detail': 'Account deactivated.'},
            status=status.HTTP_200_OK
        )


# ── Journal Entries ───────────────────────────────────────────

class JournalEntryListCreateView(NexaAuthPhaseMixin, generics.ListCreateAPIView):
    permission_classes = [HasPerm]
    required_permissions = {
        "GET": ("Finance.view_journalentry",),
        "POST": ("Finance.add_journalentry",),
    }
    """
    GET  /api/finance/journal-entries/       — list entries (lightweight)
    POST /api/finance/journal-entries/       — create a new draft entry

    Supports query params:
      ?status=Posted|Draft|Pending|Void
      ?source=Manual|Payroll|Sales|...
      ?date_from=YYYY-MM-DD
      ?date_to=YYYY-MM-DD
    """
    def get_serializer_class(self):
        if self.request.method == 'POST':
            return JournalEntrySerializer
        return JournalEntryListSerializer

    def get_queryset(self):
        qs = JournalEntry.objects.all()

        status_param = self.request.query_params.get('status')
        source_param = self.request.query_params.get('source')
        date_from    = self.request.query_params.get('date_from')
        date_to      = self.request.query_params.get('date_to')

        if status_param:
            qs = qs.filter(status__iexact=status_param)
        if source_param:
            qs = qs.filter(source__iexact=source_param)
        if date_from:
            qs = qs.filter(date__gte=date_from)
        if date_to:
            qs = qs.filter(date__lte=date_to)

        return qs

    def perform_create(self, serializer):
        user = self.request.user if self.request.user.is_authenticated else None
        serializer.save(created_by=user)


class JournalEntryDetailView(NexaAuthPhaseMixin, generics.RetrieveAPIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Finance.view_journalentry",)}
    """
    GET /api/finance/journal-entries/<id>/  — full entry with all lines
    """
    serializer_class = JournalEntrySerializer
    queryset = JournalEntry.objects.prefetch_related('lines__account').all()


class PostJournalEntryView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"POST": ("Finance.post_journal",)}
    """
    POST /api/finance/journal-entries/<id>/post/

    Posts a Draft or Pending journal entry.
    Enforces double-entry balance inside an atomic transaction.
    Returns 400 if debits ≠ credits or entry is already posted/voided.
    """
    def post(self, request, pk):
        entry = get_object_or_404(JournalEntry, pk=pk)
        try:
            entry.post()
        except ValidationError as e:
            return Response(
                {'detail': _validation_detail(e)},
                status=status.HTTP_400_BAD_REQUEST
            )
        serializer = JournalEntrySerializer(entry)
        return Response(serializer.data, status=status.HTTP_200_OK)


class VoidJournalEntryView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"POST": ("Finance.void_journal",)}
    """
    POST /api/finance/journal-entries/<id>/void/

    Voids a posted entry. Does NOT delete it — preserves audit trail.
    Creates a reversing entry automatically.
    """
    def post(self, request, pk):
        try:
            with transaction.atomic():
                entry = get_object_or_404(JournalEntry.objects.select_for_update(), pk=pk)

                if entry.reverses_id is not None:
                    return Response(
                        {'detail': 'A reversal journal cannot be voided.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if entry.status != JournalEntry.Status.POSTED:
                    return Response(
                        {'detail': 'Only posted entries can be voided.'},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                if JournalEntry.objects.filter(reverses=entry).exists():
                    return Response(
                        {'detail': 'This entry has already been reversed.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                # Mark original as void. It stays in the ledger, but posted reports omit it.
                entry.status = JournalEntry.Status.VOID
                entry.save()

                # One posted reversing journal records the swapped lines for audit.
                # post() sets posted_at. Balance reports omit it because reverses is set.
                reversing = JournalEntry.objects.create(
                    date        = entry.date,
                    description = f'VOID: {entry.description}',
                    source      = JournalEntry.Source.SYSTEM,
                    notes       = f'{JournalEntry.VOID_REVERSAL_NOTE_PREFIX}{entry.reference}',
                    reverses    = entry,
                    created_by  = request.user if request.user.is_authenticated else None,
                )
                for line in entry.lines.all():
                    JournalLine.objects.create(
                        entry   = reversing,
                        account = line.account,
                        debit   = line.credit,   # swap
                        credit  = line.debit,    # swap
                    )
                reversing.post()

                serializer = JournalEntrySerializer(reversing)
                return Response(
                    {
                        'detail': f'{entry.reference} voided. Reversing entry created.',
                        'reversing_entry': serializer.data,
                    },
                    status=status.HTTP_200_OK,
                )
        except IntegrityError:
            return Response(
                {'detail': 'This entry has already been reversed.'},
                status=status.HTTP_400_BAD_REQUEST,
            )


# ── Trial Balance ─────────────────────────────────────────────

class TrialBalanceView(NexaAuthPhaseMixin, APIView):
    permission_classes = [HasPerm]
    required_permissions = {"GET": ("Finance.view_account",)}
    """
    GET /api/finance/trial-balance/

    Returns debit/credit balances from posted entries.
    Inactive accounts stay in the query so a deactivated account with posted
    history is still reported. Accounts with no posted activity in the
    selected period are skipped. Also returns totals and a balanced flag.

    Optional query params:
      ?date_from=YYYY-MM-DD
      ?date_to=YYYY-MM-DD
    """
    def get(self, request):
        date_from = request.query_params.get('date_from')
        date_to   = request.query_params.get('date_to')

        posted_entries = JournalEntry.affecting_balances()
        if date_from:
            posted_entries = posted_entries.filter(date__gte=date_from)
        if date_to:
            posted_entries = posted_entries.filter(date__lte=date_to)

        accounts = Account.objects.order_by('code')
        rows = []
        total_debit  = Decimal('0.00')
        total_credit = Decimal('0.00')

        for account in accounts:
            totals = JournalLine.objects.filter(
                entry__in=posted_entries,
                account=account,
            ).aggregate(debit=Sum('debit'), credit=Sum('credit'))
            dr = totals['debit'] or Decimal('0.00')
            cr = totals['credit'] or Decimal('0.00')

            if dr == 0 and cr == 0:
                continue  # skip accounts with no activity

            rows.append({
                'code':         account.code,
                'name':         account.name,
                'account_type': account.account_type,
                'debit':        dr,
                'credit':       cr,
            })
            total_debit  += dr
            total_credit += cr

        return Response({
            'accounts':    rows,
            'total_debit':  total_debit,
            'total_credit': total_credit,
            'balanced':     total_debit == total_credit,
            'date_from':    date_from,
            'date_to':      date_to,
        })