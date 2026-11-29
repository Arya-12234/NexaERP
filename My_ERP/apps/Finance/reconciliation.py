"""Read-only classification of historical journal reversals.

The old void writer stored a reversal as a Posted journal with notes
``Auto-reversing entry for {reference}``, description ``VOID: {description}``,
source System, null ``posted_at``, and swapped lines. A note prefix alone is
not enough. ``high_confidence`` requires every check below. This module never
inserts, updates, deletes, or links journal rows.
"""

import hashlib
import json
from decimal import Decimal

from django.db import connection

from apps.Finance.models import Account, JournalEntry, JournalLine

HIGH_CONFIDENCE = "high_confidence"
AMBIGUOUS = "ambiguous"
UNMATCHED = "unmatched"
ALREADY_LINKED = "already_linked"

NOTE_PREFIX = JournalEntry.VOID_REVERSAL_NOTE_PREFIX
DESCRIPTION_PREFIX = "VOID: "
MONEY = Decimal("0.01")


class ProductionDatabaseRefused(Exception):
    """Raised before any journal query when the database is production."""


def assert_database_allowed(name=None):
    """Return the database name, or refuse production ``erp_db``."""
    if name is None:
        name = connection.settings_dict.get("NAME")
    if name == "erp_db":
        raise ProductionDatabaseRefused("Refusing to read production database erp_db.")
    return name


def extracted_reference(notes):
    """Return the exact text after the historical note prefix.

    ``None`` means the notes do not use that prefix. An empty string means
    the prefix is present and nothing follows it.
    """
    if not isinstance(notes, str) or not notes.startswith(NOTE_PREFIX):
        return None
    return notes[len(NOTE_PREFIX):]


def build_report():
    """Classify historical reversal candidates without writing."""
    database_name = assert_database_allowed()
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
    account_codes = {
        row["id"]: row["code"]
        for row in Account.objects.order_by("id").values("id", "code")
    }
    return _assemble(database_name, entries, lines, account_codes)


def _assemble(database_name, entries, lines, account_codes):
    by_id = {entry["id"]: entry for entry in entries}
    by_reference = {entry["reference"]: entry for entry in entries}
    lines_by_entry = {}
    for line in lines:
        lines_by_entry.setdefault(line["entry_id"], []).append(line)

    reversals_by_target = {}
    note_children = {}
    for entry in entries:
        if entry["reverses_id"] is not None:
            reversals_by_target.setdefault(entry["reverses_id"], []).append(entry)
        remainder = extracted_reference(entry["notes"])
        if remainder:
            target = by_reference.get(remainder)
            if target is not None:
                note_children.setdefault(target["reference"], []).append(entry)

    candidates = [
        entry for entry in entries
        if extracted_reference(entry["notes"]) is not None
    ]
    rows = [
        _candidate_row(
            entry,
            by_id=by_id,
            by_reference=by_reference,
            lines_by_entry=lines_by_entry,
            reversals_by_target=reversals_by_target,
            note_children=note_children,
            candidates=candidates,
            account_codes=account_codes,
        )
        for entry in candidates
    ]
    rows.sort(key=lambda row: row["candidate_id"])

    exact_original_ids = {
        row["original_id"] for row in rows if row["original_id"] is not None
    }
    orphans = _orphans(
        entries,
        lines_by_entry,
        reversals_by_target,
        exact_original_ids,
        candidates,
    )
    proposed = _proposed_effect(rows)
    report_checksum = _checksum(
        {
            "candidates": [row["report_checksum"] for row in rows],
            "orphaned_void_originals": [row["report_checksum"] for row in orphans],
        }
    )
    summary = {
        HIGH_CONFIDENCE: sum(row["classification"] == HIGH_CONFIDENCE for row in rows),
        AMBIGUOUS: sum(row["classification"] == AMBIGUOUS for row in rows),
        UNMATCHED: sum(row["classification"] == UNMATCHED for row in rows),
        ALREADY_LINKED: sum(row["classification"] == ALREADY_LINKED for row in rows),
        "orphaned_void_originals": len(orphans),
    }
    return {
        "read_only": True,
        "links_applied": 0,
        "database_name": database_name,
        "candidates": rows,
        "orphaned_void_originals": orphans,
        "summary": summary,
        "proposed_balance_effect": proposed,
        "report_checksum": report_checksum,
    }


def _candidate_row(
    entry,
    *,
    by_id,
    by_reference,
    lines_by_entry,
    reversals_by_target,
    note_children,
    candidates,
    account_codes,
):
    remainder = extracted_reference(entry["notes"])
    note_target = by_reference.get(remainder) if remainder else None
    if note_target is not None and note_target["id"] == entry["id"]:
        note_target = None
        self_reference = True
    else:
        self_reference = remainder == entry["reference"]

    linked = by_id.get(entry["reverses_id"]) if entry["reverses_id"] else None
    siblings = [
        other["id"]
        for other in candidates
        if other["id"] != entry["id"] and extracted_reference(other["notes"]) == remainder
    ]
    children = [
        child["id"]
        for child in note_children.get(entry["reference"], [])
        if child["id"] != entry["id"]
    ]
    near_original_ids = _near_ids(remainder, by_reference, exclude_id=entry["id"])

    if entry["reverses_id"] is not None and linked is not None and remainder and linked["reference"] == remainder:
        classification = ALREADY_LINKED
        reasons = ["already_linked"]
        original = linked
    elif entry["reverses_id"] is not None:
        classification = AMBIGUOUS
        reasons = ["reverses_mismatch"]
        original = note_target
    elif self_reference:
        classification = UNMATCHED
        reasons = ["self_reference"]
        original = None
    elif remainder == "":
        classification = UNMATCHED
        reasons = ["empty_reference"]
        original = None
    elif note_target is None:
        if near_original_ids:
            classification = AMBIGUOUS
            reasons = ["reference_near_match"]
        else:
            classification = UNMATCHED
            reasons = ["reference_not_found"]
        original = None
    else:
        original = note_target
        classification, reasons = _match_original(
            entry,
            original,
            lines_by_entry=lines_by_entry,
            reversals_by_target=reversals_by_target,
            siblings=siblings,
            children=children,
            chain_ids=_chain_ids(
                [entry["id"], original["id"]],
                by_id,
                by_reference,
                reversals_by_target,
                note_children,
            ),
        )

    if original is not None:
        chain_ids = _chain_ids(
            [entry["id"], original["id"]],
            by_id,
            by_reference,
            reversals_by_target,
            note_children,
        )
    else:
        chain_ids = _chain_ids(
            [entry["id"]],
            by_id,
            by_reference,
            reversals_by_target,
            note_children,
        )

    original_lines = lines_by_entry.get(original["id"], []) if original else []
    candidate_lines = lines_by_entry.get(entry["id"], [])
    lines_exact, pairs = _compare_lines(original_lines, candidate_lines)
    existing = reversals_by_target.get(original["id"], []) if original else []
    existing_reversal_id = min((item["id"] for item in existing), default=None)
    if (
        classification == HIGH_CONFIDENCE
        and not _high_confidence_holds(
            entry,
            original,
            lines_exact=lines_exact,
            siblings=siblings,
            children=children,
            chain_ids=chain_ids,
            existing=existing,
        )
    ):
        raise RuntimeError(
            "Refusing to classify a text-prefix match as high confidence."
        )

    payload = {
        "candidate": _identity(entry, candidate_lines),
        "original": _identity(original, original_lines) if original else None,
    }
    return {
        "candidate_id": entry["id"],
        "candidate_reference": entry["reference"],
        "candidate_status": entry["status"],
        "candidate_source": entry["source"],
        "candidate_date": _iso(entry["date"]),
        "candidate_created_at": _iso(entry["created_at"]),
        "candidate_posted_at": _iso(entry["posted_at"]),
        "candidate_notes": entry["notes"],
        "candidate_description": entry["description"],
        "candidate_reverses_id": entry["reverses_id"],
        "extracted_reference": remainder,
        "original_id": original["id"] if original else None,
        "original_reference": original["reference"] if original else None,
        "original_status": original["status"] if original else None,
        "original_date": _iso(original["date"]) if original else None,
        "original_created_at": _iso(original["created_at"]) if original else None,
        "original_description": original["description"] if original else None,
        "original_notes": original["notes"] if original else None,
        "original_reverses_id": original["reverses_id"] if original else None,
        "existing_reversal_id": existing_reversal_id,
        "near_original_ids": near_original_ids if original is None else [],
        "candidate_line_count": len(candidate_lines),
        "original_line_count": len(original_lines),
        "lines_exact_swap": lines_exact,
        "line_pairs": pairs,
        "child_candidate_ids": sorted(children),
        "sibling_candidate_ids": sorted(siblings),
        "chain_ids": chain_ids,
        "classification": classification,
        "reasons": reasons,
        "balance_effect_if_linked": _effect(entry, candidate_lines, account_codes),
        "report_checksum": _checksum(payload),
    }


def _match_original(entry, original, *, lines_by_entry, reversals_by_target, siblings, children, chain_ids):
    reasons = []
    if entry["status"] != JournalEntry.Status.POSTED:
        reasons.append("status_not_posted")
    if entry["source"] != JournalEntry.Source.SYSTEM:
        reasons.append("source_not_system")
    if entry["posted_at"] is not None:
        reasons.append("posted_at_populated")
    if original["status"] != JournalEntry.Status.VOID:
        reasons.append("original_not_void")
    if original["reverses_id"] is not None:
        reasons.append("original_is_reversal")
    if (original["notes"] or "").startswith(NOTE_PREFIX):
        reasons.append("original_notes_use_prefix")
    if reversals_by_target.get(original["id"]):
        reasons.append("existing_reversal")
    if siblings:
        reasons.append("duplicate_candidates")
    if children:
        reasons.append("child_reversal")
    if set(chain_ids) != {entry["id"], original["id"]}:
        reasons.append("reversal_chain")
    if entry["date"] != original["date"]:
        reasons.append("date_mismatch")
    if entry["created_at"] < original["created_at"]:
        reasons.append("created_before_original")
    if entry["description"] != f"{DESCRIPTION_PREFIX}{original['description']}":
        reasons.append("description_mismatch")
    exact, _pairs = _compare_lines(
        lines_by_entry.get(original["id"], []),
        lines_by_entry.get(entry["id"], []),
    )
    if not exact:
        reasons.append("lines_not_exact_swap")
    if reasons:
        return AMBIGUOUS, sorted(set(reasons))
    return HIGH_CONFIDENCE, []


def _high_confidence_holds(entry, original, *, lines_exact, siblings, children, chain_ids, existing):
    return (
        original is not None
        and entry["reverses_id"] is None
        and entry["status"] == JournalEntry.Status.POSTED
        and entry["source"] == JournalEntry.Source.SYSTEM
        and entry["posted_at"] is None
        and extracted_reference(entry["notes"]) == original["reference"]
        and original["status"] == JournalEntry.Status.VOID
        and original["reverses_id"] is None
        and not (original["notes"] or "").startswith(NOTE_PREFIX)
        and not existing
        and not siblings
        and not children
        and set(chain_ids) == {entry["id"], original["id"]}
        and entry["date"] == original["date"]
        and entry["created_at"] >= original["created_at"]
        and entry["description"] == f"{DESCRIPTION_PREFIX}{original['description']}"
        and lines_exact
    )


def _compare_lines(original_lines, candidate_lines):
    count = max(len(original_lines), len(candidate_lines))
    exact = count > 0 and len(original_lines) == len(candidate_lines)
    pairs = []
    for index in range(count):
        original = original_lines[index] if index < len(original_lines) else None
        candidate = candidate_lines[index] if index < len(candidate_lines) else None
        matched = (
            original is not None
            and candidate is not None
            and candidate["account_id"] == original["account_id"]
            and candidate["debit"] == original["credit"]
            and candidate["credit"] == original["debit"]
            and candidate["description"] == ""
        )
        if not matched:
            exact = False
        pairs.append(
            {
                "candidate_line_id": candidate["id"] if candidate else None,
                "original_line_id": original["id"] if original else None,
                "candidate_account_id": candidate["account_id"] if candidate else None,
                "original_account_id": original["account_id"] if original else None,
                "candidate_debit": _money(candidate["debit"]) if candidate else None,
                "candidate_credit": _money(candidate["credit"]) if candidate else None,
                "original_debit": _money(original["debit"]) if original else None,
                "original_credit": _money(original["credit"]) if original else None,
                "candidate_line_description": candidate["description"] if candidate else None,
                "original_line_description": original["description"] if original else None,
            }
        )
    return exact, pairs


def _chain_ids(start_ids, by_id, by_reference, reversals_by_target, note_children):
    seen = set()
    stack = list(start_ids)
    while stack:
        current_id = stack.pop()
        if current_id in seen or current_id not in by_id:
            continue
        seen.add(current_id)
        current = by_id[current_id]
        if current["reverses_id"]:
            stack.append(current["reverses_id"])
        for child in reversals_by_target.get(current_id, []):
            stack.append(child["id"])
        remainder = extracted_reference(current["notes"])
        target = by_reference.get(remainder) if remainder else None
        if target is not None:
            stack.append(target["id"])
        for child in note_children.get(current["reference"], []):
            stack.append(child["id"])
    return sorted(seen)


def _near_candidate_ids(reference, candidates):
    found = []
    for candidate in candidates:
        remainder = extracted_reference(candidate["notes"])
        if not remainder or remainder == reference:
            continue
        if remainder.startswith(reference) or reference.startswith(remainder):
            found.append(candidate["id"])
    return sorted(found)


def _near_ids(remainder, by_reference, *, exclude_id):
    if not remainder:
        return []
    found = []
    for reference, entry in by_reference.items():
        if entry["id"] == exclude_id or reference == remainder:
            continue
        if reference.startswith(remainder) or remainder.startswith(reference):
            found.append(entry["id"])
    return sorted(found)


def _orphans(entries, lines_by_entry, reversals_by_target, exact_original_ids, candidates):
    orphans = []
    for entry in entries:
        if entry["status"] != JournalEntry.Status.VOID:
            continue
        if entry["reverses_id"] is not None:
            continue
        if extracted_reference(entry["notes"]) is not None:
            continue
        if entry["id"] in reversals_by_target or entry["id"] in exact_original_ids:
            continue
        entry_lines = lines_by_entry.get(entry["id"], [])
        near_candidate_ids = _near_candidate_ids(entry["reference"], candidates)
        payload = {"original": _identity(entry, entry_lines)}
        orphans.append(
            {
                "id": entry["id"],
                "reference": entry["reference"],
                "date": _iso(entry["date"]),
                "description": entry["description"],
                "source": entry["source"],
                "status": entry["status"],
                "notes": entry["notes"],
                "reverses_id": entry["reverses_id"],
                "created_at": _iso(entry["created_at"]),
                "posted_at": _iso(entry["posted_at"]),
                "near_candidate_ids": near_candidate_ids,
                "reasons": ["no_exact_candidate"],
                "report_checksum": _checksum(payload),
            }
        )
    return orphans


def _effect(entry, entry_lines, account_codes):
    if entry["status"] != JournalEntry.Status.POSTED or entry["reverses_id"] is not None:
        return []
    totals = {}
    for line in entry_lines:
        debit, credit = totals.setdefault(line["account_id"], (Decimal("0.00"), Decimal("0.00")))
        totals[line["account_id"]] = (debit + line["debit"], credit + line["credit"])
    return [
        {
            "account_id": account_id,
            "account_code": account_codes.get(account_id),
            "debit": _money(debit),
            "credit": _money(credit),
        }
        for account_id, (debit, credit) in sorted(totals.items())
    ]


def _proposed_effect(rows):
    totals = {}
    codes = {}
    grand_debit = Decimal("0.00")
    grand_credit = Decimal("0.00")
    for row in rows:
        if row["classification"] != HIGH_CONFIDENCE:
            continue
        for item in row["balance_effect_if_linked"]:
            debit = Decimal(item["debit"])
            credit = Decimal(item["credit"])
            current = totals.setdefault(item["account_id"], (Decimal("0.00"), Decimal("0.00")))
            totals[item["account_id"]] = (current[0] + debit, current[1] + credit)
            codes[item["account_id"]] = item["account_code"]
            grand_debit += debit
            grand_credit += credit
    return {
        "accounts": [
            {
                "account_id": account_id,
                "account_code": codes[account_id],
                "debit": _money(debit),
                "credit": _money(credit),
            }
            for account_id, (debit, credit) in sorted(totals.items())
        ],
        "total_debit": _money(grand_debit),
        "total_credit": _money(grand_credit),
    }


def _identity(entry, entry_lines):
    return {
        "id": entry["id"],
        "reference": entry["reference"],
        "status": entry["status"],
        "notes": entry["notes"],
        "description": entry["description"],
        "date": _iso(entry["date"]),
        "source": entry["source"],
        "created_at": _iso(entry["created_at"]),
        "posted_at": _iso(entry["posted_at"]),
        "reverses_id": entry["reverses_id"],
        "lines": [
            {
                "id": line["id"],
                "account_id": line["account_id"],
                "debit": _money(line["debit"]),
                "credit": _money(line["credit"]),
                "description": line["description"],
            }
            for line in entry_lines
        ],
    }


def _checksum(payload):
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _iso(value):
    if value is None:
        return None
    return value.isoformat()


def _money(value):
    return format(Decimal(value).quantize(MONEY), "f")
