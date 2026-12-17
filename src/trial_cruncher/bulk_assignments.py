"""Deterministic CSV/TSV bulk assignment parsing for phases and session metadata."""

import csv
import io
import re
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from trial_cruncher import phase_metrics

MAX_BULK_TEXT_BYTES = 4 * 1024 * 1024

_FILE_HEADERS = frozenset(
    {
        "source_file",
        "source",
        "file",
        "filename",
        "file_name",
        "path",
        "recording",
        "recording_file",
    }
)
_EXPLICIT_SUBJECT_OVERRIDE_HEADERS = frozenset(
    {
        "subject_id_override",
        "subject_override",
        "id_override",
        "override_id",
        "override_subject",
    }
)
_SUBJECT_HEADERS = frozenset({"id", "subject", "subject_id", "animal", "animal_id"})
_PHASE_HEADERS = frozenset({"phase", "imported_phase", "task_phase"})
_CONDITION_HEADERS = frozenset({"treatment", "condition", "condition_treatment", "group_treatment"})
_INCLUSION_HEADERS = frozenset(
    {
        "inclusion",
        "analysis_inclusion",
        "included",
        "analysis_included",
        "analysis_inclusion_status",
    }
)
_REASON_HEADERS = frozenset(
    {"inclusion_reason", "analysis_inclusion_reason", "reason", "exclusion_reason"}
)

_INCLUDED_TRUE = frozenset({"include", "included", "true", "yes", "1", "y"})
_INCLUDED_FALSE = frozenset({"exclude", "excluded", "false", "no", "0", "n"})
_INCLUDED_NONE = frozenset({"", "not reviewed", "not_reviewed", "unreviewed", "none", "null"})


def _normalize_header(text: str) -> str:
    return re.sub(r"[\s/_-]+", "_", text.strip().casefold()).strip("_")


def _detect_delimiter(header_line: str) -> str:
    if "\t" in header_line and header_line.count("\t") >= header_line.count(","):
        return "\t"
    if ";" in header_line and "," not in header_line:
        return ";"
    return ","


def _parse_inclusion(raw: str, line_number: int) -> bool | None:
    cleaned = raw.strip().casefold()
    if cleaned in _INCLUDED_NONE:
        return None
    if cleaned in _INCLUDED_TRUE:
        return True
    if cleaned in _INCLUDED_FALSE:
        return False
    raise ValueError(
        f"Row {line_number}: unrecognized Inclusion value {raw.strip()!r}. "
        "Use Include, Exclude, or Not reviewed."
    )


def _slash_norm(text: str) -> str:
    return text.replace("\\", "/").strip().rstrip("/")


def _mat_date_prefix(path: Path, key: str) -> bool:
    if path.suffix.casefold() != ".mat" or not path.stem.startswith(key + "_"):
        return False
    try:
        date.fromisoformat(key)
    except ValueError:
        return False
    return True


def _match_recording(
    raw_key: str,
    paths: Sequence[Path],
    resolved_paths: Mapping[Path, Path],
    line_number: int,
) -> list[Path]:
    key = _slash_norm(raw_key)
    if not key:
        raise ValueError(f"Row {line_number}: recording file/path cell is blank.")
    key_fold = key.casefold()
    norm_paths = [
        (p, _slash_norm(str(p)), _slash_norm(str(resolved_paths.get(p, p)))) for p in paths
    ]

    # Tier 1: exact full path (selected or resolved)
    exact = [p for p, sel, res in norm_paths if key in (sel, res)]
    if not exact:
        exact = [p for p, sel, res in norm_paths if key_fold in (sel.casefold(), res.casefold())]
    if len(exact) > 1:
        raise ValueError(
            f"Row {line_number}: {raw_key!r} matches multiple selected recordings; "
            "use distinct paths."
        )
    if len(exact) == 1:
        return exact

    # Tier 2: trailing path segments when key includes a folder separator
    if "/" in key:
        parts = tuple(part for part in key.split("/") if part)
        parts_fold = tuple(part.casefold() for part in parts)
        n = len(parts)
        suffix = [
            p
            for p, sel, res in norm_paths
            if tuple(sel.split("/"))[-n:] == parts or tuple(res.split("/"))[-n:] == parts
        ]
        if not suffix:
            suffix = [
                p
                for p, sel, res in norm_paths
                if tuple(s.casefold() for s in sel.split("/"))[-n:] == parts_fold
                or tuple(s.casefold() for s in res.split("/"))[-n:] == parts_fold
            ]
        if len(suffix) > 1:
            names = ", ".join(str(p) for p in suffix[:3])
            raise ValueError(
                f"Row {line_number}: {raw_key!r} matches multiple selected recordings ({names}); "
                "include more folder path segments to disambiguate."
            )
        return suffix

    # Tier 3: exact basename
    by_name = [p for p in paths if p.name == key]
    if not by_name:
        by_name = [p for p in paths if p.name.casefold() == key_fold]
    if len(by_name) > 1:
        names = ", ".join(str(p) for p in by_name[:3])
        raise ValueError(
            f"Row {line_number}: filename {raw_key!r} appears in multiple folders ({names}); "
            "include folder names or full paths to disambiguate."
        )
    if len(by_name) == 1:
        return by_name

    # Tier 4: exact filename stem
    by_stem = [p for p in paths if p.stem == key]
    if not by_stem:
        by_stem = [p for p in paths if p.stem.casefold() == key_fold]
    if len(by_stem) > 1:
        names = ", ".join(p.name for p in by_stem[:3])
        raise ValueError(
            f"Row {line_number}: stem {raw_key!r} matches multiple files ({names}); "
            "include the file extension or path to disambiguate."
        )
    return by_stem


def parse_bulk_assignments(
    text: str,
    paths: Sequence[Path],
    *,
    source_subjects: Mapping[Path, str | None] | None = None,
    effective_subjects: Mapping[Path, str | None] | None = None,
    resolved_paths: Mapping[Path, Path] | None = None,
) -> dict[str, Any]:
    """Parse CSV or TSV text into validated per-recording assignment updates."""
    if not isinstance(text, str):
        raise ValueError("Assignment import text must be a UTF-8 string.")
    if len(text.encode("utf-8")) > MAX_BULK_TEXT_BYTES:
        raise ValueError("Assignment table exceeds the 4 MiB limit.")
    cleaned = text.lstrip("\ufeff").strip(" \r\n")
    if not cleaned.strip():
        raise ValueError("Paste or choose a non-empty CSV or TSV table with a header row.")
    if not paths:
        raise ValueError("Add recordings before importing assignments.")

    first_line = cleaned.splitlines()[0]
    delimiter = _detect_delimiter(first_line)
    reader = csv.reader(io.StringIO(cleaned, newline=""), delimiter=delimiter)
    raw_rows = [
        (line_num, row)
        for line_num, row in enumerate(reader, 1)
        if len(row) > 1 or (row and row[0].strip())
    ]
    if len(raw_rows) < 2:
        raise ValueError("Table must contain a header row and at least one data row.")

    _, raw_headers = raw_rows[0]
    for line_number, row in raw_rows[1:]:
        if len(row) != len(raw_headers):
            raise ValueError(
                f"Row {line_number}: expected {len(raw_headers)} columns, found {len(row)}. "
                "Include a delimiter for each empty cell."
            )
    columns: dict[str, int] = {}
    subject_col_is_explicit_override = False
    for index, raw_header in enumerate(raw_headers):
        norm = _normalize_header(raw_header)
        if not norm:
            continue
        role: str | None = None
        if norm in _FILE_HEADERS:
            role = "file"
        elif norm in _EXPLICIT_SUBJECT_OVERRIDE_HEADERS:
            role = "subject_override"
        elif norm in _SUBJECT_HEADERS:
            role = "subject"
        elif norm in _PHASE_HEADERS:
            role = "phase"
        elif norm in _CONDITION_HEADERS:
            role = "condition"
        elif norm in _INCLUSION_HEADERS:
            role = "included"
        elif norm in _REASON_HEADERS:
            role = "inclusion_reason"
        if role is None:
            continue
        if role in columns:
            label = role.replace("_", " ")
            raise ValueError(f"Duplicate assignment column for {label} ({raw_header.strip()!r}).")
        columns[role] = index

    has_file_matcher = "file" in columns
    if not has_file_matcher and "subject" not in columns:
        raise ValueError(
            "Include a File / Source file column (or an ID / Subject column) to match recordings."
        )

    if has_file_matcher:
        if "subject_override" in columns and "subject" in columns:
            # Prefer explicit subject_id_override when detailed tables have both ID and override.
            columns.pop("subject")
        if "subject_override" in columns:
            columns["subject_id"] = columns.pop("subject_override")
            subject_col_is_explicit_override = True
        elif "subject" in columns:
            columns["subject_id"] = columns.pop("subject")
            subject_col_is_explicit_override = False
        matcher_role = "file"
    else:
        matcher_role = "subject"
        if "subject_override" in columns:
            columns["subject_id"] = columns.pop("subject_override")
            subject_col_is_explicit_override = True

    editable_order = ("phase", "condition", "subject_id", "included", "inclusion_reason")
    present_fields = [name for name in editable_order if name in columns]
    if not present_fields:
        raise ValueError(
            "Include at least one assignment column: Phase, Treatment/Condition, "
            "Subject ID override, Inclusion, or Inclusion reason."
        )

    ordered_paths = tuple(sorted(set(paths), key=str))
    source_map = dict(source_subjects or {})
    effective_map = {**source_map, **(effective_subjects or {})}
    resolved_map = dict(resolved_paths or {})

    updates_by_path: dict[Path, dict[str, Any]] = {}
    unmatched: list[str] = []

    def cell(row_cells: list[str], role_name: str) -> str:
        return row_cells[columns[role_name]].strip()

    if matcher_role == "subject":
        subject_keys = {cell(row, "subject") for _, row in raw_rows[1:]}
        subjects: dict[str, list[Path]] = {}
        raw_aliases: dict[str, list[Path]] = {}
        for path in ordered_paths:
            if subject := effective_map.get(path):
                subjects.setdefault(subject, []).append(path)
            if raw := source_map.get(path):
                raw_aliases.setdefault(raw, []).append(path)
        if not subjects:
            raise ValueError(
                "No Subject IDs are known yet. Import recordings first to match by ID, "
                "or include a File / Source file column."
            )

    for line_number, row in raw_rows[1:]:
        key_value = cell(row, matcher_role)
        if not key_value:
            raise ValueError(f"Row {line_number}: {matcher_role} column is blank.")

        if matcher_role == "file":
            target_paths = _match_recording(key_value, ordered_paths, resolved_map, line_number)
        else:
            # Raw IDs can reveal ambiguity but never add targets to an effective ID.
            target_paths = subjects.get(key_value, [])
            raw_paths = raw_aliases.get(key_value, [])
            raw_owners = {effective_map.get(p) for p in raw_paths}
            shared_date = len(raw_paths) > 1 and any(
                _mat_date_prefix(p, key_value) for p in raw_paths
            )
            if shared_date or (
                not target_paths and (len(raw_owners) > 1 or raw_owners & subject_keys)
            ):
                raise ValueError(
                    f"Row {line_number}: ambiguous source ID {key_value!r}. "
                    "Use a File column with a distinct filename or path for each recording."
                )
        if not target_paths:
            unmatched.append(key_value)
            continue

        parsed_fields: dict[str, Any] = {}
        if "phase" in columns:
            parsed_fields["phase"] = phase_metrics.phase_config(cell(row, "phase")).phase or ""
        if "condition" in columns:
            parsed_fields["condition"] = cell(row, "condition") or None
        if "included" in columns:
            parsed_fields["included"] = _parse_inclusion(cell(row, "included"), line_number)
        if "inclusion_reason" in columns:
            parsed_fields["inclusion_reason"] = cell(row, "inclusion_reason") or None

        for target in target_paths:
            if target in updates_by_path:
                raise ValueError(
                    f"Row {line_number}: multiple rows match the same recording ({target.name}). "
                    "Use a File column with a distinct filename or path for each recording."
                )
            row_fields = dict(parsed_fields)
            if "subject_id" in columns:
                raw_sub = cell(row, "subject_id") or None
                if not subject_col_is_explicit_override and raw_sub is not None:
                    # When re-importing data.csv or metadata.csv, keep raw source ID untouched
                    # unless the user actually changed ID to a different value.
                    known_source = source_map.get(target)
                    if known_source is not None and raw_sub == known_source:
                        raw_sub = None
                row_fields["subject_id"] = raw_sub
            updates_by_path[target] = row_fields

    if not updates_by_path:
        raise ValueError(
            "No rows in the table matched any selected recording. "
            f"Unmatched keys: {', '.join(unmatched[:5])}. Check IDs or use filenames."
        )

    return {
        "matched_count": len(updates_by_path),
        "unmatched_count": len(unmatched),
        "unmatched_examples": unmatched[:5],
        "present_fields": present_fields,
        "updates": [
            {"id": str(path), "fields": updates_by_path[path]}
            for path in ordered_paths
            if path in updates_by_path
        ],
    }
