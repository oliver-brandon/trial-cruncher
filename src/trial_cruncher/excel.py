"""Excel serialization of reviewed tables, with literal text and lossless overflow."""

import json
import math
import re
from collections.abc import Sequence
from decimal import Decimal
from itertools import chain
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from trial_cruncher.aggregation import SHEETS
from trial_cruncher.analysis_metadata import ANNOTATION_COLUMNS, analysis_metadata_from_dict
from trial_cruncher.compact_results import SOURCE_FILE
from trial_cruncher.exclusive_file import open_exclusive
from trial_cruncher.mat_prl import CHOOSE_TASK
from trial_cruncher.tables import json_text

MAX_ROWS = 1_048_576
MAX_COLUMNS = 16_384
# Below Excel's 32,767-character and 253-line-feed cell limits, also for UTF-16.
TEXT_UNITS = 30_000
LINE_FEEDS = 250
INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
PROVENANCE_COLUMNS = ("kind", "sheet", "cell", "part", "parts", "text")
QUALITY_COLUMNS = (
    "record_type",
    SOURCE_FILE,
    "input_status",
    "source_sha256",
    "error",
    "warnings_json",
    "metric",
    "value",
    "unit",
    "metric_status",
    "reasons_json",
    "definition_version",
    "policy",
) + ANNOTATION_COLUMNS


def _text_parts(text: str) -> list[str]:
    """Split without changing any character, including supplementary Unicode."""
    if INVALID_XML.search(text):
        raise ValueError("Text contains characters Excel cannot represent; use CSV export.")
    # Most cells fit as-is. Every Unicode code point uses at most two UTF-16 units.
    if len(text) <= TEXT_UNITS // 2 and text.count("\n") <= LINE_FEEDS:
        return [text]
    if text.isascii() and text.count("\n") <= LINE_FEEDS:
        return [text[i : i + TEXT_UNITS] for i in range(0, len(text), TEXT_UNITS)] or [""]
    parts = []
    start = units = feeds = 0
    for index, char in enumerate(text):
        size = 2 if ord(char) > 0xFFFF else 1
        if units + size > TEXT_UNITS or feeds + (char == "\n") > LINE_FEEDS:
            parts.append(text[start:index])
            start, units, feeds = index, 0, 0
        units += size
        feeds += char == "\n"
    parts.append(text[start:])
    return parts


def _cell_value(value: Any) -> str | int | float | bool | None:
    if value is None or value is pd.NA:
        return None
    if isinstance(value, str | bool):
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Nonfinite decimal cannot be exported to Excel.")
        return str(value)  # Raw acquisition decimals retain precision and trailing zeros.
    if isinstance(value, int):
        return str(value) if len(str(abs(value))) > 15 else value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Nonfinite number cannot be exported to Excel.")
        return value
    raise TypeError(f"Cannot export {type(value).__name__} to Excel.")


def _write_table(sheet: Worksheet, table: pd.DataFrame, overflow: list[tuple] | None) -> None:
    if len(table) + 1 > MAX_ROWS or len(table.columns) > MAX_COLUMNS:
        raise ValueError(f"{sheet.title} exceeds Excel's worksheet limits; use CSV export.")
    headers = tuple(table.columns)
    float_formats = tuple(
        "0.0000"
        if name == "Proportion correct" or name.endswith("proportion_correct")
        else "0.###############"
        for name in headers
    )
    # Chain the header and body without making another copy of the table.
    for row_number, row in enumerate(
        chain((headers,), table.itertuples(index=False, name=None)), 1
    ):
        for column, original in enumerate(row, 1):
            value = _cell_value(original)
            if value is None:
                continue
            cell = sheet.cell(row_number, column)
            if isinstance(value, str):
                try:
                    parts = _text_parts(value)
                except ValueError as exc:
                    raise ValueError(f"{sheet.title}!{cell.coordinate}: {exc}") from exc
                if len(parts) > 1:
                    if overflow is None:
                        raise ValueError("Provenance chunk exceeds Excel's text limits.")
                    first = len(overflow) + 2
                    overflow.extend(
                        ("overflow", sheet.title, cell.coordinate, i, len(parts), part)
                        for i, part in enumerate(parts, 1)
                    )
                    value = f"[Full text: Provenance rows {first}-{len(overflow) + 1}]"
                cell.value = value
                # openpyxl infers formulas and errors from strings unless overridden.
                cell.data_type = "s"
                cell.number_format = "@"
            else:
                cell.value = value
                if isinstance(value, int) and not isinstance(value, bool):
                    cell.number_format = "0"
                elif isinstance(value, float):
                    cell.number_format = float_formats[column - 1]
    # Preserve the declared extent even if the final row has only missing values.
    sheet.cell(len(table) + 1, len(headers))
    sheet.freeze_panes = "C2" if sheet.title in ("Quality", "Provenance") else "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(table) + 1}"
    sheet.row_dimensions[1].height = 48
    font = Font(bold=True, color="FFFFFF")
    fill = PatternFill("solid", fgColor="244761")
    alignment = Alignment(wrap_text=True, vertical="center")
    for column, label in enumerate(headers, 1):
        cell = sheet.cell(1, column)
        cell.font, cell.fill, cell.alignment = font, fill, alignment
        width = 48 if label in (SOURCE_FILE, "text", "error") or label.endswith("_json") else 24
        sheet.column_dimensions[get_column_letter(column)].width = width


def _quality_rows(common, metrics_json, policy, record_type):
    for metric in json.loads(metrics_json):
        yield {
            **common,
            "record_type": record_type,
            "metric": metric["name"],
            "value": metric["value"],
            "unit": metric["unit"],
            "metric_status": metric["status"],
            "reasons_json": json_text(metric["reasons"]),
            "definition_version": metric["definition_version"],
            "policy": policy,
        }


def build_workbook(
    sessions: pd.DataFrame,
    choices: pd.DataFrame,
    manifest: dict[str, Any],
    phases: pd.DataFrame,
    derived: dict[str, pd.DataFrame] | None = None,
    mat_events: pd.DataFrame | None = None,
    mat_arrays: pd.DataFrame | None = None,
    medpc_info: pd.DataFrame | None = None,
) -> Workbook:
    """Prepare five sheets before reserving output; add Excel rules to the manifest."""
    quality = []
    by_source: dict[str, list[tuple]] = {}
    if not sessions.empty:
        for source, subject, metrics, policy in sessions[
            [SOURCE_FILE, "ID", "metric_results_json", "metric_policy"]
        ].itertuples(index=False, name=None):
            by_source.setdefault(source, []).append((subject, metrics, policy))
    for item in manifest["inputs"]:
        common = {
            SOURCE_FILE: item["source_file"],
            "input_status": item["status"],
            "source_sha256": item["source_sha256"],
            "error": item["error"],
            "warnings_json": json_text(item["warnings"]),
            **analysis_metadata_from_dict(item["analysis_metadata"]).export_fields(),
        }
        quality.append({**common, "record_type": "input"})
        if item.get("format") == "tdt_mat" and item.get("mat_task") not in (
            "prl",
            "fr",
            "ext",
            "pr",
        ):
            quality.append(
                {
                    **common,
                    "record_type": "format_capability",
                    "metric": "behavioral metrics",
                    "metric_status": "unavailable",
                    "reasons_json": json_text([CHOOSE_TASK]),
                }
            )
        rows = by_source.get(item["source_file"], [])
        for subject, metrics_json, policy in rows:
            if metrics_json is None:
                continue
            quality.extend(
                {
                    **row,
                    "metric": (
                        f"{subject} · {row['metric']}"
                        if len(rows) > 1 and subject
                        else row["metric"]
                    ),
                }
                for row in _quality_rows(common, metrics_json, policy, "metric")
            )
    for row in phases[
        [
            *ANNOTATION_COLUMNS,
            SOURCE_FILE,
            "source_sha256",
            "warnings_json",
            "metric_results_json",
            "phase_policy",
        ]
    ].to_dict("records"):
        metrics_json = row.pop("metric_results_json")
        policy = row.pop("phase_policy")
        quality.extend(
            _quality_rows({**row, "input_status": "exported"}, metrics_json, policy, "phase_metric")
        )
    quality_table = pd.DataFrame(
        [[row.get(column) for column in QUALITY_COLUMNS] for row in quality],
        columns=QUALITY_COLUMNS,
        dtype=object,
    )
    tables = {
        "Sessions": sessions,
        "Choices": choices,
        "Phase metrics": phases,
        "Quality": quality_table,
    }
    if mat_events is not None:
        tables["MAT event stores"] = mat_events
    if mat_arrays is not None:
        tables["MAT arrays"] = mat_arrays
    if medpc_info is not None:
        tables["Med-PC session info"] = medpc_info
    tables.update({SHEETS[name]: table for name, table in (derived or {}).items()})
    manifest["format"] = "xlsx"
    manifest["workbook_schema_version"] = "8"
    manifest["workbook"] = "results.xlsx"
    manifest["sheets"] = [*tables, "Provenance"]
    manifest["tables"] = {
        name: {"rows": len(table), "columns": list(table.columns)} for name, table in tables.items()
    }
    manifest["serialization"] = {
        "missing_excel": "blank cell; metric status and reasons retained",
        "empty_text": "blank cell; original values retained in raw JSON when present",
        "booleans": "native Excel booleans",
        "strings": "literal text, never formulas, links, dates, or error cells",
        "decimals": "exact text, including raw acquisition values",
        "large_integers": "more than 15 digits stored as exact text",
        "floats": "native Excel numbers; Excel numeric precision applies; raw JSON retained",
        "proportion_correct": "0 to 1 numeric proportion; no percent formatting",
        "missing_json": "null",
        "decimals_json": "strings",
        "array_indices_json": "object keys as strings",
        "overflow": (
            "Provenance rows keyed by original sheet and cell; concatenate text in part order"
        ),
        "provenance_manifest": (
            "Concatenate kind=manifest text in part order to recover manifest.json"
        ),
    }
    workbook = Workbook()
    workbook.remove(workbook.active)
    workbook.properties.creator = "Trial Cruncher"
    overflow: list[tuple] = []
    for name, table in tables.items():
        _write_table(workbook.create_sheet(name), table, overflow)
    parts = _text_parts(json_text(manifest))
    overflow.extend(
        ("manifest", None, None, i, len(parts), part) for i, part in enumerate(parts, 1)
    )
    _write_table(
        workbook.create_sheet("Provenance"),
        pd.DataFrame(overflow, columns=PROVENANCE_COLUMNS, dtype=object),
        None,
    )
    return workbook


def save_workbook(workbook: Workbook, destination: Path, source_paths: Sequence[Path] = ()) -> Path:
    """Exclusively create a workbook and remove only this file if writing fails."""
    if destination.resolve() in {path.resolve() for path in source_paths}:
        raise ValueError("An export cannot use an input file's path.")
    stream = open_exclusive(destination, binary=True)
    try:
        with stream:
            workbook.save(stream)
    except Exception:
        destination.unlink()
        raise
    return destination
