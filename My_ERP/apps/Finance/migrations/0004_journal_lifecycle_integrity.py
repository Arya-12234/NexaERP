# Prepared for a later, explicit migrate. Do not apply this to erp_db
# until that migration is approved. The test database applies it on its own.
#
# 0002 and 0003 stay as written. This migration replaces the journal-entry
# trigger function and adds constraints the earlier guards do not cover.

from django.db import migrations


JOURNAL_FUNCTION = r"""
CREATE OR REPLACE FUNCTION finance_guard_journal_entry()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    line_count integer;
    total_debit numeric(15, 2);
    total_credit numeric(15, 2);
    target_status text;
    target_reverses integer;
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status IN ('Posted', 'Void') THEN
            RAISE EXCEPTION 'A posted or voided journal cannot be deleted.';
        END IF;
        IF OLD.reverses_id IS NOT NULL THEN
            SELECT status
              INTO target_status
              FROM "Finance_journalentry"
             WHERE id = OLD.reverses_id
               FOR UPDATE;
            IF target_status = 'Void' THEN
                RAISE EXCEPTION 'Cannot delete a reversal of a voided journal.';
            END IF;
        END IF;
        RETURN OLD;
    END IF;

    IF NEW.reverses_id IS NOT NULL AND NEW.id IS NOT NULL AND NEW.reverses_id = NEW.id THEN
        RAISE EXCEPTION 'A journal cannot reverse itself.';
    END IF;

    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'Draft' THEN
            RAISE EXCEPTION 'Journals must be created as drafts.';
        END IF;
        RETURN NEW;
    END IF;

    IF OLD.reverses_id IS DISTINCT FROM NEW.reverses_id THEN
        IF OLD.status IN ('Posted', 'Void') THEN
            RAISE EXCEPTION 'A posted or voided journal cannot be modified.';
        END IF;
        IF OLD.reverses_id IS NOT NULL THEN
            SELECT status
              INTO target_status
              FROM "Finance_journalentry"
             WHERE id = OLD.reverses_id
               FOR UPDATE;
            IF target_status = 'Void' THEN
                RAISE EXCEPTION 'Reversal links cannot be changed after the original is voided.';
            END IF;
        END IF;
    END IF;

    IF OLD.status = 'Posted' AND NEW.status = 'Void'
       AND (OLD.reverses_id IS NOT NULL OR NEW.reverses_id IS NOT NULL) THEN
        RAISE EXCEPTION 'A reversal journal cannot be voided.';
    END IF;

    IF OLD.status IS DISTINCT FROM NEW.status THEN
        IF OLD.status = 'Draft' AND NEW.status IN ('Pending', 'Posted') THEN
            NULL;
        ELSIF OLD.status = 'Pending' AND NEW.status IN ('Draft', 'Pending', 'Posted') THEN
            NULL;
        ELSIF OLD.status = 'Posted' AND NEW.status = 'Void' THEN
            NULL;
        ELSE
            RAISE EXCEPTION 'Invalid journal status transition from % to %.', OLD.status, NEW.status;
        END IF;
    END IF;

    IF OLD.status IN ('Posted', 'Void') THEN
        IF OLD.status = 'Posted'
           AND NEW.status = 'Void'
           AND NEW.reverses_id IS NULL
           AND OLD.reverses_id IS NULL
           AND NEW.reference IS NOT DISTINCT FROM OLD.reference
           AND NEW.date IS NOT DISTINCT FROM OLD.date
           AND NEW.description IS NOT DISTINCT FROM OLD.description
           AND NEW.source IS NOT DISTINCT FROM OLD.source
           AND NEW.notes IS NOT DISTINCT FROM OLD.notes
           AND NEW.created_by_id IS NOT DISTINCT FROM OLD.created_by_id
           AND NEW.created_at IS NOT DISTINCT FROM OLD.created_at
           AND NEW.posted_at IS NOT DISTINCT FROM OLD.posted_at
        THEN
            RETURN NEW;
        END IF;
        IF NEW.status IS NOT DISTINCT FROM OLD.status
           AND NEW.reference IS NOT DISTINCT FROM OLD.reference
           AND NEW.date IS NOT DISTINCT FROM OLD.date
           AND NEW.description IS NOT DISTINCT FROM OLD.description
           AND NEW.source IS NOT DISTINCT FROM OLD.source
           AND NEW.notes IS NOT DISTINCT FROM OLD.notes
           AND NEW.reverses_id IS NOT DISTINCT FROM OLD.reverses_id
           AND NEW.created_by_id IS NOT DISTINCT FROM OLD.created_by_id
           AND NEW.created_at IS NOT DISTINCT FROM OLD.created_at
           AND NEW.posted_at IS NOT DISTINCT FROM OLD.posted_at
        THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'A posted or voided journal cannot be modified.';
    END IF;

    IF NEW.status = 'Posted' AND OLD.status IS DISTINCT FROM 'Posted' THEN
        IF NEW.posted_at IS NULL THEN
            RAISE EXCEPTION 'A posted journal must have a posting timestamp.';
        END IF;
        SELECT COUNT(*), COALESCE(SUM(debit), 0), COALESCE(SUM(credit), 0)
          INTO line_count, total_debit, total_credit
          FROM "Finance_journalline"
         WHERE entry_id = NEW.id;
        IF line_count < 2 THEN
            RAISE EXCEPTION 'A journal entry must have at least 2 lines.';
        END IF;
        IF total_debit <> total_credit THEN
            RAISE EXCEPTION 'Entry is not balanced.';
        END IF;
        IF EXISTS (
            SELECT 1
              FROM "Finance_journalline" AS line
              JOIN "Finance_account" AS account ON account.id = line.account_id
             WHERE line.entry_id = NEW.id
               AND NOT account.is_active
        ) THEN
            RAISE EXCEPTION 'Cannot post a journal that uses an inactive account.';
        END IF;
        IF NEW.reverses_id IS NOT NULL THEN
            SELECT status, reverses_id
              INTO target_status, target_reverses
              FROM "Finance_journalentry"
             WHERE id = NEW.reverses_id
               FOR UPDATE;
            IF target_status IS DISTINCT FROM 'Void' OR target_reverses IS NOT NULL THEN
                RAISE EXCEPTION 'A reversal can only be posted against a voided journal.';
            END IF;
        END IF;
    END IF;

    RETURN NEW;
END;
$$;
"""

RESTORE_JOURNAL_FUNCTION = r"""
CREATE OR REPLACE FUNCTION finance_guard_journal_entry()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    line_count integer;
    total_debit numeric(15, 2);
    total_credit numeric(15, 2);
    target_status text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status IN ('Posted', 'Void') THEN
            RAISE EXCEPTION 'A posted or voided journal cannot be deleted.';
        END IF;
        RETURN OLD;
    END IF;

    IF TG_OP = 'INSERT' AND NEW.status IN ('Posted', 'Void') THEN
        RAISE EXCEPTION 'Journals must be created as drafts.';
    END IF;

    IF TG_OP = 'UPDATE' AND OLD.status IN ('Posted', 'Void') THEN
        IF OLD.status = 'Posted'
           AND NEW.status = 'Void'
           AND NEW.reference IS NOT DISTINCT FROM OLD.reference
           AND NEW.date IS NOT DISTINCT FROM OLD.date
           AND NEW.description IS NOT DISTINCT FROM OLD.description
           AND NEW.source IS NOT DISTINCT FROM OLD.source
           AND NEW.notes IS NOT DISTINCT FROM OLD.notes
           AND NEW.reverses_id IS NOT DISTINCT FROM OLD.reverses_id
           AND NEW.created_by_id IS NOT DISTINCT FROM OLD.created_by_id
           AND NEW.created_at IS NOT DISTINCT FROM OLD.created_at
           AND NEW.posted_at IS NOT DISTINCT FROM OLD.posted_at
        THEN
            RETURN NEW;
        END IF;
        IF NEW.status IS NOT DISTINCT FROM OLD.status
           AND NEW.reference IS NOT DISTINCT FROM OLD.reference
           AND NEW.date IS NOT DISTINCT FROM OLD.date
           AND NEW.description IS NOT DISTINCT FROM OLD.description
           AND NEW.source IS NOT DISTINCT FROM OLD.source
           AND NEW.notes IS NOT DISTINCT FROM OLD.notes
           AND NEW.reverses_id IS NOT DISTINCT FROM OLD.reverses_id
           AND NEW.created_by_id IS NOT DISTINCT FROM OLD.created_by_id
           AND NEW.created_at IS NOT DISTINCT FROM OLD.created_at
           AND NEW.posted_at IS NOT DISTINCT FROM OLD.posted_at
        THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'A posted or voided journal cannot be modified.';
    END IF;

    IF TG_OP = 'UPDATE'
       AND NEW.status = 'Posted'
       AND OLD.status IS DISTINCT FROM 'Posted'
    THEN
        SELECT COUNT(*), COALESCE(SUM(debit), 0), COALESCE(SUM(credit), 0)
          INTO line_count, total_debit, total_credit
          FROM "Finance_journalline"
         WHERE entry_id = NEW.id;
        IF line_count < 2 OR total_debit <> total_credit THEN
            RAISE EXCEPTION 'Entry is not balanced.';
        END IF;
        IF EXISTS (
            SELECT 1
              FROM "Finance_journalline" AS line
              JOIN "Finance_account" AS account ON account.id = line.account_id
             WHERE line.entry_id = NEW.id
               AND NOT account.is_active
        ) THEN
            RAISE EXCEPTION 'Cannot post a journal that uses an inactive account.';
        END IF;
        IF NEW.reverses_id IS NOT NULL THEN
            SELECT status
              INTO target_status
              FROM "Finance_journalentry"
             WHERE id = NEW.reverses_id;
            IF target_status IS DISTINCT FROM 'Void' THEN
                RAISE EXCEPTION 'A reversal can only be posted against a voided journal.';
            END IF;
        END IF;
    END IF;

    RETURN NEW;
END;
$$;
"""

VOID_REVERSAL_FUNCTION = r"""
CREATE OR REPLACE FUNCTION finance_guard_void_has_reversal()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.status = 'Void' AND NOT EXISTS (
        SELECT 1
          FROM "Finance_journalentry" AS reversal
         WHERE reversal.reverses_id = NEW.id
    ) THEN
        RAISE EXCEPTION 'A voided journal must have a reversal.';
    END IF;
    RETURN NEW;
END;
$$;
"""

VOID_REVERSAL_TRIGGER = r"""
CREATE CONSTRAINT TRIGGER finance_guard_void_has_reversal
AFTER INSERT OR UPDATE OF status ON "Finance_journalentry"
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW
WHEN (NEW.status = 'Void')
EXECUTE PROCEDURE finance_guard_void_has_reversal();
"""

STATUS_CHECK = r"""
ALTER TABLE "Finance_journalentry"
    ADD CONSTRAINT finance_journalentry_status_valid
    CHECK (status IN ('Draft', 'Pending', 'Posted', 'Void'));
"""

SELF_REVERSAL_CHECK = r"""
ALTER TABLE "Finance_journalentry"
    ADD CONSTRAINT finance_journalentry_no_self_reversal
    CHECK (reverses_id IS NULL OR reverses_id <> id);
"""

LINE_SHAPE_CHECK = r"""
ALTER TABLE "Finance_journalline"
    ADD CONSTRAINT finance_journalline_debit_xor_credit
    CHECK (
        debit >= 0
        AND credit >= 0
        AND (
            (debit > 0 AND credit = 0)
            OR (credit > 0 AND debit = 0)
        )
    );
"""


class Migration(migrations.Migration):
    """DB-level journal lifecycle: transitions, posting, reversals.

    Trigger order on a posting UPDATE: finance_guard_journal_entry (BEFORE ROW)
    reads existing lines in the same statement. Line writes lock the parent
    with finance_guard_journal_line (BEFORE ROW, FOR UPDATE). The deferred
    constraint trigger finance_guard_void_has_reversal runs at COMMIT so the
    void view can mark the original Void, then insert and post the reversal
    in one transaction. CHECK constraints enforce status values, no
    self-reversal, and line debit XOR credit. Unique reverses_id from 0002
    remains the one-reversal-per-original guarantee. RAISE EXCEPTION rolls
    the statement back. Historical illegal shapes still load only by skipping
    triggers (session_replication_role = replica).
    """

    dependencies = [
        ('Finance', '0003_journal_lifecycle_guards'),
    ]

    operations = [
        migrations.RunSQL(JOURNAL_FUNCTION, RESTORE_JOURNAL_FUNCTION),
        migrations.RunSQL(STATUS_CHECK, 'ALTER TABLE "Finance_journalentry" DROP CONSTRAINT IF EXISTS finance_journalentry_status_valid;'),
        migrations.RunSQL(SELF_REVERSAL_CHECK, 'ALTER TABLE "Finance_journalentry" DROP CONSTRAINT IF EXISTS finance_journalentry_no_self_reversal;'),
        migrations.RunSQL(LINE_SHAPE_CHECK, 'ALTER TABLE "Finance_journalline" DROP CONSTRAINT IF EXISTS finance_journalline_debit_xor_credit;'),
        migrations.RunSQL(VOID_REVERSAL_FUNCTION, 'DROP FUNCTION IF EXISTS finance_guard_void_has_reversal();'),
        migrations.RunSQL(
            VOID_REVERSAL_TRIGGER,
            'DROP TRIGGER IF EXISTS finance_guard_void_has_reversal ON "Finance_journalentry";',
        ),
    ]
