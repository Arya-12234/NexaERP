# Prepared for a later, explicit migrate. Do not apply this to erp_db
# until that migration is approved. The test database applies it on its own.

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

LINE_FUNCTION = r"""
CREATE OR REPLACE FUNCTION finance_guard_journal_line()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    parent_status text;
    previous_status text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        SELECT status
          INTO parent_status
          FROM "Finance_journalentry"
         WHERE id = OLD.entry_id
           FOR UPDATE;
        IF parent_status IN ('Posted', 'Void') THEN
            RAISE EXCEPTION 'Lines on a posted or voided journal cannot be changed.';
        END IF;
        RETURN OLD;
    END IF;

    SELECT status
      INTO parent_status
      FROM "Finance_journalentry"
     WHERE id = NEW.entry_id
       FOR UPDATE;
    IF parent_status IN ('Posted', 'Void') THEN
        IF TG_OP = 'UPDATE'
           AND OLD.entry_id IS NOT DISTINCT FROM NEW.entry_id
           AND OLD.account_id IS NOT DISTINCT FROM NEW.account_id
           AND OLD.description IS NOT DISTINCT FROM NEW.description
           AND OLD.debit IS NOT DISTINCT FROM NEW.debit
           AND OLD.credit IS NOT DISTINCT FROM NEW.credit
        THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'Lines on a posted or voided journal cannot be changed.';
    END IF;

    IF TG_OP = 'UPDATE' AND OLD.entry_id IS DISTINCT FROM NEW.entry_id THEN
        SELECT status
          INTO previous_status
          FROM "Finance_journalentry"
         WHERE id = OLD.entry_id
           FOR UPDATE;
        IF previous_status IN ('Posted', 'Void') THEN
            RAISE EXCEPTION 'Lines on a posted or voided journal cannot be changed.';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;
"""

JOURNAL_TRIGGER = r"""
CREATE TRIGGER finance_guard_journal_entry
BEFORE INSERT OR UPDATE OR DELETE ON "Finance_journalentry"
FOR EACH ROW EXECUTE PROCEDURE finance_guard_journal_entry();
"""

LINE_TRIGGER = r"""
CREATE TRIGGER finance_guard_journal_line
BEFORE INSERT OR UPDATE OR DELETE ON "Finance_journalline"
FOR EACH ROW EXECUTE PROCEDURE finance_guard_journal_line();
"""

REVERSE_JOURNAL_TRIGGER = r"""
DROP TRIGGER IF EXISTS finance_guard_journal_entry ON "Finance_journalentry";
"""

REVERSE_LINE_TRIGGER = r"""
DROP TRIGGER IF EXISTS finance_guard_journal_line ON "Finance_journalline";
"""

REVERSE_JOURNAL_FUNCTION = r"""
DROP FUNCTION IF EXISTS finance_guard_journal_entry();
"""

REVERSE_LINE_FUNCTION = r"""
DROP FUNCTION IF EXISTS finance_guard_journal_line();
"""


class Migration(migrations.Migration):
    """Block posted and void journal mutations that bypass the ORM.

    Model.save and the query-set methods reject ordinary writes. bulk_create,
    QuerySet.update, QuerySet.delete, and raw SQL do not call those methods.
    These triggers lock the parent journal row in the same statement as the
    line write, so a post and a line insert cannot pass each other.
    """

    dependencies = [
        ('Finance', '0002_journalentry_reverses'),
    ]

    operations = [
        migrations.RunSQL(JOURNAL_FUNCTION, REVERSE_JOURNAL_FUNCTION),
        migrations.RunSQL(LINE_FUNCTION, REVERSE_LINE_FUNCTION),
        migrations.RunSQL(JOURNAL_TRIGGER, REVERSE_JOURNAL_TRIGGER),
        migrations.RunSQL(LINE_TRIGGER, REVERSE_LINE_TRIGGER),
    ]
