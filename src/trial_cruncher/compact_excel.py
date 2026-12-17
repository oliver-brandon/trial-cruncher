"""Readable compact workbook from the reviewed session snapshots."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.compact_export import compact_data, compact_metadata, compact_trials
from trial_cruncher.compact_results import COLUMN_GUIDE
from trial_cruncher.excel import (
    MAX_COLUMNS,
    MAX_ROWS,
    PROVENANCE_COLUMNS,
    _cell_value,
    _text_parts,
)
from trial_cruncher.processing import ImportResult


def _write_literal(sheet, row: int, col: int, value, overflow: list[tuple]) -> None:
    value = _cell_value(value)
    if value is None:
        return
    cell = sheet.cell(row, col)
    if isinstance(value, str):
        parts = _text_parts(value)
        if len(parts) > 1:
            overflow.extend(
                ("overflow", sheet.title, cell.coordinate, i, len(parts), part)
                for i, part in enumerate(parts, 1)
            )
            value = "[Full text in Metadata]"
        cell.value = value
        cell.data_type = "s"
        cell.number_format = "@"
    else:
        cell.value = value


def _write_frame(sheet, frame: pd.DataFrame, overflow: list[tuple]) -> None:
    if len(frame) + 1 > MAX_ROWS or len(frame.columns) > MAX_COLUMNS:
        raise ValueError(f"{sheet.title} exceeds Excel worksheet limits; use CSV export.")
    for col, label in enumerate(frame.columns, 1):
        cell = sheet.cell(1, col, label)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="244761")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        width = min(42, max(14, len(label) + 3))
        if sheet.title == "Data":
            width = min(17, max(12, len(label) + 3))
        if label in ("Source file", "Error", "Warnings", "Metric unavailability"):
            width = 45
        sheet.column_dimensions[get_column_letter(col)].width = width
    sheet.row_dimensions[1].height = 32
    for row_index, values in enumerate(frame.itertuples(index=False, name=None), 2):
        for col, value in enumerate(values, 1):
            _write_literal(sheet, row_index, col, value, overflow)
            if isinstance(value, float) and sheet.title == "Data":
                sheet.cell(row_index, col).number_format = "0.0000"
            elif frame.columns[col - 1] in ("Metric unavailability", "Warnings", "Error") and value:
                sheet.cell(row_index, col).alignment = Alignment(wrap_text=True, vertical="top")
    sheet.freeze_panes = "B2" if sheet.title == "Data" else "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(frame.columns))}{len(frame) + 1}"


def build_compact_workbook(
    results: Mapping[Path, ImportResult],
    paths: Sequence[Path],
    manifest: dict,
    assignments: Mapping[Path, AnalysisMetadata] | None = None,
    derived: Mapping[str, pd.DataFrame] | None = None,
) -> Workbook:
    """Build Data, Trials, Metadata and the optional Animal Comparison sheet."""
    data = compact_data(results, paths)
    trials = compact_trials(results, paths)
    workbook = Workbook()
    workbook.remove(workbook.active)
    workbook.properties.creator = "Trial Cruncher"
    overflow: list[tuple] = []
    _write_frame(workbook.create_sheet("Data"), data, overflow)
    _write_frame(workbook.create_sheet("Trials"), trials, overflow)
    metadata = compact_metadata(results, paths, assignments, manifest)
    sheet = workbook.create_sheet("Metadata")
    _write_frame(sheet, metadata, overflow)
    guide_start = len(metadata) + 4
    guide = {
        "Choice": "1 = correct lever, 0 = incorrect lever.",
        "Outcome": "1 = rewarded, 0 = unrewarded.",
        "Blank cells": "Missing or unavailable. See the reason beside the source recording above.",
        **COLUMN_GUIDE,
    }
    if guide_start + len(guide) > MAX_ROWS:
        raise ValueError("Metadata exceeds Excel's worksheet row limit; use CSV export.")
    sheet.cell(guide_start, 1, "Column guide").font = Font(bold=True)
    for row, (name, meaning) in enumerate(guide.items(), guide_start + 1):
        sheet.cell(row, 1, name)
        sheet.merge_cells(start_row=row, start_column=2, end_row=row, end_column=5)
        cell = sheet.cell(row, 2, meaning)
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        sheet.row_dimensions[row].height = 29
    tables = {"Data": data, "Trials": trials, "Metadata": metadata}
    analysis_sheets = []
    if derived:
        comparison = workbook.create_sheet("Animal Comparison")
        tables[comparison.title] = derived["condition_comparison.csv"]
        _write_frame(comparison, tables[comparison.title], overflow)
        analysis_sheets.append(comparison.title)
    if "aggregation" in manifest:
        manifest["aggregation"]["tables"] = analysis_sheets
    manifest["format"] = "xlsx"
    manifest["workbook"] = "results.xlsx"
    manifest["sheets"] = workbook.sheetnames
    manifest["choice_encoding"] = (
        "Choice: 1 correct, 0 incorrect; Outcome: 1 rewarded, 0 unrewarded; blank unavailable."
    )
    manifest["tables"] = {
        title: {"rows": len(frame), "columns": list(frame.columns)}
        for title, frame in tables.items()
    }
    manifest["serialization"] = {
        "missing": "blank cell; see Metadata for metric reasons",
        "text": "literal text, with overflow chunks in Metadata",
        "numbers": "native Excel numbers; displayed decimals do not change stored precision",
    }
    if overflow:
        start = sheet.max_row + 3
        if start + len(overflow) > MAX_ROWS:
            raise ValueError("Metadata exceeds Excel's worksheet row limit; use CSV export.")
        for i, label in enumerate(PROVENANCE_COLUMNS, 1):
            sheet.cell(start, i, label)
        for index, entry in enumerate(overflow, start + 1):
            kind, sheet_name, coordinate, part, parts, _ = entry
            if part == 1:
                cell = workbook[sheet_name][coordinate]
                cell.value = f"[Full text: Metadata rows {index}-{index + parts - 1}]"
                cell.data_type = "s"
            for col, value in enumerate(entry, 1):
                if value is not None:
                    cell = sheet.cell(index, col)
                    cell.value = value
                    if isinstance(value, str):
                        cell.data_type = "s"
    return workbook
