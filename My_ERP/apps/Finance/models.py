from django.db import models

# Create your models here.
from django.db import models
from django.db import transaction
from django.db.models import Sum
from django.core.exceptions import ValidationError
from decimal import Decimal


class Account(models.Model):
    """
    Chart of Accounts entry.
    Every financial transaction must map to an account here.
    """
    class AccountType(models.TextChoices):
        ASSET     = 'Asset',     'Asset'
        LIABILITY = 'Liability', 'Liability'
        EQUITY    = 'Equity',    'Equity'
        REVENUE   = 'Revenue',   'Revenue'
        EXPENSE   = 'Expense',   'Expense'

    code        = models.CharField(max_length=20, unique=True)
    name        = models.CharField(max_length=120)
    account_type= models.CharField(max_length=20, choices=AccountType.choices)
    description = models.TextField(blank=True)
    is_active   = models.BooleanField(default=True)
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.name}'

    @property
    def balance(self):
        """
        Computes running balance from all posted journal lines.
        Assets & Expenses:   balance = total debits  - total credits
        Liabilities, Equity, Revenue: balance = total credits - total debits
        """
        totals = self.journal_lines.filter(
            entry__in=JournalEntry.affecting_balances()
        ).aggregate(debit=Sum('debit'), credit=Sum('credit'))
        total_debit = totals['debit'] or Decimal('0.00')
        total_credit = totals['credit'] or Decimal('0.00')

        if self.account_type in (self.AccountType.ASSET, self.AccountType.EXPENSE):
            return total_debit - total_credit
        return total_credit - total_debit


LINE_LOCKED_MESSAGE = 'Lines on a posted or voided journal cannot be changed.'
JOURNAL_LOCKED_MESSAGE = 'A posted or voided journal cannot be modified.'
JOURNAL_DELETE_MESSAGE = 'A posted or voided journal cannot be deleted.'
JOURNAL_CREATE_MESSAGE = 'Journals must be created as drafts.'
POSTED_TIMESTAMP_MESSAGE = 'A posted journal must have a posting timestamp.'
REVERSAL_VOID_MESSAGE = 'A reversal journal cannot be voided.'


def _invalid_status_transition_message(old_status, new_status):
    return f'Invalid journal status transition from {old_status} to {new_status}.'


def _allowed_status_transitions(old_status):
    return {
        JournalEntry.Status.DRAFT: {
            JournalEntry.Status.DRAFT,
            JournalEntry.Status.PENDING,
            JournalEntry.Status.POSTED,
        },
        JournalEntry.Status.PENDING: {
            JournalEntry.Status.DRAFT,
            JournalEntry.Status.PENDING,
            JournalEntry.Status.POSTED,
        },
        JournalEntry.Status.POSTED: {
            JournalEntry.Status.POSTED,
            JournalEntry.Status.VOID,
        },
        JournalEntry.Status.VOID: {
            JournalEntry.Status.VOID,
        },
    }.get(old_status, set())


def _require_valid_status_transition(old_status, new_status, reverses_id=None):
    if old_status == JournalEntry.Status.POSTED and new_status == JournalEntry.Status.VOID and reverses_id:
        raise ValidationError(REVERSAL_VOID_MESSAGE)
    if new_status not in _allowed_status_transitions(old_status):
        raise ValidationError(_invalid_status_transition_message(old_status, new_status))


def _entry_ids(values):
    ids = []
    for value in values:
        if value is None:
            continue
        ids.append(value.pk if hasattr(value, 'pk') else value)
    return ids


def _reject_line_changes(entry_ids):
    """Lock the parent journals and reject writes once they are posted or void."""
    ids = _entry_ids(entry_ids)
    if not ids:
        return
    with transaction.atomic():
        # Lock by primary key. A status filter would not wait on a draft row
        # that another transaction is posting.
        statuses = list(
            JournalEntry.objects.select_for_update()
            .filter(pk__in=ids)
            .values_list('status', flat=True)
        )
    if any(status in (JournalEntry.Status.POSTED, JournalEntry.Status.VOID) for status in statuses):
        raise ValidationError(LINE_LOCKED_MESSAGE)


def _is_db_expression(value):
    return hasattr(value, 'resolve_expression')


class JournalEntryQuerySet(models.QuerySet):
    def update(self, **kwargs):
        new_status = kwargs.get('status', None)
        # bulk_update passes Case/When expressions; the DB trigger enforces those rows.
        if new_status is not None and not _is_db_expression(new_status):
            becoming_posted = False
            for old_status, reverses_id in self.values_list('status', 'reverses_id'):
                _require_valid_status_transition(old_status, new_status, reverses_id)
                if old_status != JournalEntry.Status.POSTED and new_status == JournalEntry.Status.POSTED:
                    becoming_posted = True
            if becoming_posted and not kwargs.get('posted_at'):
                raise ValidationError(POSTED_TIMESTAMP_MESSAGE)
        locked = self.filter(status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.VOID))
        if locked.exists() and not _is_db_expression(new_status):
            voiding_posted = (
                set(kwargs) == {'status'}
                and new_status == JournalEntry.Status.VOID
                and not self.exclude(status=JournalEntry.Status.POSTED).exists()
            )
            if not voiding_posted:
                raise ValidationError(JOURNAL_LOCKED_MESSAGE)
            return super().update(**kwargs)
        if new_status == JournalEntry.Status.POSTED:
            with transaction.atomic():
                for entry in self.select_for_update():
                    entry._require_postable()
                return super().update(**kwargs)
        return super().update(**kwargs)

    def delete(self):
        if self.filter(status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.VOID)).exists():
            raise ValidationError(JOURNAL_DELETE_MESSAGE)
        return super().delete()


class JournalLineQuerySet(models.QuerySet):
    def create(self, **kwargs):
        entry = kwargs.get('entry')
        entry_id = kwargs.get('entry_id')
        if entry_id is None and entry is not None:
            entry_id = entry.pk
        _reject_line_changes([entry_id])
        return super().create(**kwargs)

    def bulk_create(self, objs, *args, **kwargs):
        entry_ids = []
        for obj in objs:
            entry_id = obj.entry_id
            if entry_id is None and getattr(obj, 'entry', None) is not None:
                entry_id = obj.entry.pk
            entry_ids.append(entry_id)
        _reject_line_changes(entry_ids)
        return super().bulk_create(objs, *args, **kwargs)

    def update(self, **kwargs):
        entry_ids = list(self.values_list('entry_id', flat=True))
        if 'entry' in kwargs:
            entry_ids.append(kwargs['entry'])
        if 'entry_id' in kwargs:
            entry_ids.append(kwargs['entry_id'])
        _reject_line_changes(entry_ids)
        return super().update(**kwargs)

    def delete(self):
        _reject_line_changes(self.values_list('entry_id', flat=True))
        return super().delete()


class JournalEntry(models.Model):
    """
    A Journal Entry is the atomic unit of accounting.
    It contains 2+ JournalLines where SUM(debits) must equal SUM(credits).
    This enforces Double-Entry Bookkeeping at the database level.
    """
    class Status(models.TextChoices):
        DRAFT   = 'Draft',   'Draft'
        PENDING = 'Pending', 'Pending'
        POSTED  = 'Posted',  'Posted'
        VOID    = 'Void',    'Void'

    class Source(models.TextChoices):
        MANUAL   = 'Manual',  'Manual'
        PAYROLL  = 'Payroll', 'Payroll'
        SALES    = 'Sales',   'Sales'
        PURCHASE = 'Purchase','Purchase'
        ASSETS   = 'Assets',  'Assets'
        SYSTEM   = 'System',  'System'

    # Human-readable audit note only. Balances do not look at this text.
    VOID_REVERSAL_NOTE_PREFIX = "Auto-reversing entry for "

    reference   = models.CharField(max_length=30, unique=True, editable=False)
    date        = models.DateField()
    description = models.CharField(max_length=255)
    source      = models.CharField(max_length=20, choices=Source.choices, default=Source.MANUAL)
    status      = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    created_by  = models.ForeignKey(
                    'auth.User', null=True, blank=True,
                    on_delete=models.SET_NULL, related_name='journal_entries'
                  )
    created_at  = models.DateTimeField(auto_now_add=True)
    posted_at   = models.DateTimeField(null=True, blank=True)
    notes       = models.TextField(blank=True)
    reverses    = models.OneToOneField(
                    'self',
                    null=True,
                    blank=True,
                    on_delete=models.PROTECT,
                    related_name='reversal',
                  )

    objects = JournalEntryQuerySet.as_manager()

    class Meta:
        ordering = ['-date', '-created_at']
        verbose_name_plural = 'Journal Entries'

    def __str__(self):
        return f'{self.reference} | {self.date} | {self.description}'

    def _reject_immutable_changes(self):
        """Posted and voided journals stay unchanged, except a posted entry may be voided."""
        if not self.pk:
            return
        previous = (
            JournalEntry.objects.filter(pk=self.pk)
            .values(
                'status', 'reference', 'date', 'description', 'source',
                'notes', 'reverses_id', 'created_by_id', 'posted_at',
            )
            .first()
        )
        if previous is None or previous['status'] not in (self.Status.POSTED, self.Status.VOID):
            return
        comparable = (
            'reference', 'date', 'description', 'source',
            'notes', 'reverses_id', 'created_by_id',
        )
        changed = [name for name in comparable if getattr(self, name) != previous[name]]
        voiding = (
            previous['status'] == self.Status.POSTED
            and self.status == self.Status.VOID
            and self.posted_at == previous['posted_at']
            and not changed
        )
        unchanged = (
            self.status == previous['status']
            and self.posted_at == previous['posted_at']
            and not changed
        )
        if not voiding and not unchanged:
            raise ValidationError('A posted or voided journal cannot be modified.')

    def save(self, *args, **kwargs):
        if not self.pk:
            if self.status != self.Status.DRAFT:
                raise ValidationError(JOURNAL_CREATE_MESSAGE)
        else:
            previous = (
                JournalEntry.objects.filter(pk=self.pk)
                .values('status', 'reverses_id')
                .first()
            )
            if previous is not None:
                _require_valid_status_transition(
                    previous['status'],
                    self.status,
                    self.reverses_id if self.reverses_id is not None else previous['reverses_id'],
                )
                becoming_posted = (
                    previous['status'] != self.Status.POSTED
                    and self.status == self.Status.POSTED
                )
                if becoming_posted and not self.posted_at:
                    raise ValidationError(POSTED_TIMESTAMP_MESSAGE)
        self._reject_immutable_changes()
        # Auto-generate reference like JE-000042
        if not self.reference:
            super().save(*args, **kwargs)
            self.reference = f'JE-{self.pk:06d}'
            kwargs['force_insert'] = False
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.pk:
            status = (
                JournalEntry.objects.filter(pk=self.pk)
                .values_list('status', flat=True)
                .first()
            )
            if status in (self.Status.POSTED, self.Status.VOID):
                raise ValidationError(JOURNAL_DELETE_MESSAGE)
        return super().delete(*args, **kwargs)

    def _line_total(self, field):
        total = self.lines.aggregate(total=Sum(field))['total']
        if total is None:
            return Decimal('0.00')
        return total

    def get_total_debits(self):
        return self._line_total('debit')

    def get_total_credits(self):
        return self._line_total('credit')

    def _require_postable(self):
        """Shared by post() and any status update that would mark the journal posted."""
        if self.lines.count() < 2:
            raise ValidationError('A journal entry must have at least 2 lines.')
        if not self.is_balanced():
            raise ValidationError(
                f'Entry is not balanced. '
                f'Debits: {self.get_total_debits()}, '
                f'Credits: {self.get_total_credits()}'
            )
        if self.lines.filter(account__is_active=False).exists():
            raise ValidationError('Cannot post a journal that uses an inactive account.')
        if self.reverses_id:
            target_status = (
                JournalEntry.objects.filter(pk=self.reverses_id)
                .values_list('status', flat=True)
                .first()
            )
            if target_status != self.Status.VOID:
                raise ValidationError('A reversal can only be posted against a voided journal.')

    def is_balanced(self):
        return self.get_total_debits() == self.get_total_credits()

    @classmethod
    def affecting_balances(cls):
        """Posted journals that belong in account balances and the trial balance.

        A voided original is omitted because its status is Void. The reversal
        is posted for the audit trail and is omitted because reverses is set,
        so the removal is counted once. Notes and description are not used.
        """
        return cls.objects.filter(status=cls.Status.POSTED, reverses__isnull=True)

    @transaction.atomic
    def post(self):
        """
        Posts the entry after validating double-entry balance.
        Locks the row so a second posting cannot commit a partial journal.
        """
        from django.utils import timezone

        locked = JournalEntry.objects.select_for_update().get(pk=self.pk)
        if locked.status == self.Status.POSTED:
            raise ValidationError('This entry has already been posted.')
        if locked.status == self.Status.VOID:
            raise ValidationError('Cannot post a voided entry.')
        if locked.reverses_id:
            JournalEntry.objects.select_for_update().get(pk=locked.reverses_id)
        locked._require_postable()

        locked.status = self.Status.POSTED
        locked.posted_at = timezone.now()
        locked.save()
        self.status = locked.status
        self.posted_at = locked.posted_at
        self.reference = locked.reference


class JournalLine(models.Model):
    """
    A single debit or credit line within a Journal Entry.
    Each line belongs to exactly one Account.
    Either debit > 0 OR credit > 0, never both.
    """
    entry       = models.ForeignKey(JournalEntry, on_delete=models.CASCADE, related_name='lines')
    account     = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='journal_lines')
    description = models.CharField(max_length=255, blank=True)
    debit       = models.DecimalField(max_digits=15, decimal_places=2, default=Decimal('0.00'))
    credit      = models.DecimalField(max_digits=15, decimal_places=2, default=Decimal('0.00'))

    objects = JournalLineQuerySet.as_manager()

    class Meta:
        ordering = ['id']

    def __str__(self):
        if self.debit > 0:
            return f'DR {self.account.code} {self.debit}'
        return f'CR {self.account.code} {self.credit}'

    def clean(self):
        if self.debit < 0 or self.credit < 0:
            raise ValidationError('Debit and credit values cannot be negative.')
        if self.debit > 0 and self.credit > 0:
            raise ValidationError('A line cannot have both a debit and a credit.')
        if self.debit == 0 and self.credit == 0:
            raise ValidationError('A line must have either a debit or a credit value.')

    def _locked_entry_ids(self):
        entry_ids = [self.entry_id]
        if self.pk:
            previous_entry_id = (
                JournalLine.objects.filter(pk=self.pk)
                .values_list('entry_id', flat=True)
                .first()
            )
            if previous_entry_id is not None:
                entry_ids.append(previous_entry_id)
        return entry_ids

    def save(self, *args, **kwargs):
        self.clean()
        if self.pk:
            previous = JournalLine.objects.filter(pk=self.pk).values(
                'entry_id', 'account_id', 'description', 'debit', 'credit',
            ).first()
            if previous is not None:
                current = {
                    'entry_id': self.entry_id,
                    'account_id': self.account_id,
                    'description': self.description,
                    'debit': self.debit,
                    'credit': self.credit,
                }
                if all(current[name] == previous[name] for name in previous):
                    super().save(*args, **kwargs)
                    return
        _reject_line_changes(self._locked_entry_ids())
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        _reject_line_changes(self._locked_entry_ids())
        return super().delete(*args, **kwargs)