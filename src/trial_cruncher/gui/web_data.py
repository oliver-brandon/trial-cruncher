"""Read-only projections of the desktop models for the embedded frontend.

The existing Qt models remain responsible for sorting, filtering, formatting,
and the distinction between unavailable and zero-valued observations.
"""

import math
from itertools import islice
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt

from trial_cruncher.compact_results import (
    COLUMN_GUIDE,
    DATA_COLUMNS,
    PRL_DATA_COLUMNS,
    data_reasons,
    trial_values,
)
from trial_cruncher.gui.window import MainWindow
from trial_cruncher.mat_animals import effective_task
from trial_cruncher.mat_names import phase_task_hint
from trial_cruncher.medpc_session import display_cards, paired_paths
from trial_cruncher.processing import ImportResult

MAX_PAGE_SIZE = 500


# Logical columns of PhaseModel keyed by the recording export's display labels.
# The model supplies phase-specific status and accuracy for this view.
_PHASE_COLUMNS = {
    "ID": 1,
    "Phase": 2,
    "Treatment": 31,
    "Proportion correct": 5,
    "Perseverative errors": 6,
    "Regressive errors": 7,
    "Adjusted regressive proportion": 8,
    "Win-stay correct": 13,
    "Lose-shift correct": 19,
    "Win-stay incorrect": 16,
    "Lose-shift incorrect": 22,
    "Trials to criterion": 11,
    "Trials/min": 29,
}
_PHASE_LEADING = (0, 3, *(_PHASE_COLUMNS[key] for key in PRL_DATA_COLUMNS))


def _animal_editor(window: MainWindow, path: Path) -> dict | None:
    labels = window.mat_animals.get(path)
    if labels is None:
        return None
    file_task = window.mat_task
    rows = []
    for index, label in enumerate(labels.labels):
        chosen = effective_task(file_task, labels, index)
        rows.append(
            {
                "subject_id": label.subject_id or "",
                "phase": label.phase or "",
                "treatment": label.treatment or "",
                "task": label.task or "",
                "hint": phase_task_hint(label.phase, chosen) or "",
            }
        )
    return {"count": labels.count, "file_task": file_task or "", "labels": rows}


def _bounds(offset: int, limit: int) -> tuple[int, int]:
    if type(offset) is not int or type(limit) is not int:
        raise ValueError("Page offset and limit must be integers.")
    if offset < 0 or limit < 1 or limit > MAX_PAGE_SIZE:
        raise ValueError(
            f"Page offset must be nonnegative and limit between 1 and {MAX_PAGE_SIZE}."
        )
    return offset, limit


def batch(window: MainWindow, view: str, offset: int = 0, limit: int = 100) -> dict:
    """Return one page from the filtered, sorted session or phase proxy."""
    offset, limit = _bounds(offset, limit)
    if view == "data":
        return compact_batch(window, offset, limit)
    if view == "sessions":
        overview = window.overview
    elif view == "phases":
        overview = window.phase_overview
    else:
        raise ValueError("Unknown batch view.")
    proxy = overview.proxy
    header = overview.table.horizontalHeader()
    columns = [
        header.logicalIndex(i)
        for i in range(proxy.columnCount())
        if not overview.table.isColumnHidden(header.logicalIndex(i))
    ]
    if view == "phases":
        # Core results stay together in the same order as the recording export.
        columns = [*_PHASE_LEADING, *(col for col in columns if col not in _PHASE_LEADING)]
    headers = [str(proxy.headerData(i, Qt.Orientation.Horizontal) or "") for i in columns]
    if view == "phases":
        headers[: len(_PHASE_LEADING)] = [
            "File",
            "Phase status",
            *(
                "Phase proportion correct" if key == "Proportion correct" else key
                for key in PRL_DATA_COLUMNS
            ),
        ]
        operant = [key for key in DATA_COLUMNS if key not in PRL_DATA_COLUMNS]
        headers[len(_PHASE_LEADING) : len(_PHASE_LEADING)] = operant
        columns[len(_PHASE_LEADING) : len(_PHASE_LEADING)] = [-1] * len(operant)
    numeric = [
        (5 <= i <= 13) if view == "sessions" else (4 <= i <= 24 or 27 <= i <= 29 or i < 0)
        for i in columns
    ]
    rows = []
    for position in range(offset, min(offset + limit, proxy.rowCount())):
        index = proxy.index(position, 0)
        source_row = proxy.mapToSource(index).row()
        entry = proxy.sourceModel().row(source_row)
        path = entry.path
        result = window.import_results.get(path)
        imported_phase = result.imported_phase if result and result.session else None
        assigned_phase = window.phase_assignments.get(path)
        rows.append(
            {
                "path": str(path),
                "cells": [
                    "—" if col < 0 else str(proxy.index(position, col).data() or "")
                    for col in columns
                ],
                "pending_phase": bool(
                    result and result.session and assigned_phase != imported_phase
                ),
                "imported_phase": imported_phase,
                "assigned_phase": assigned_phase,
            }
        )
    current = overview.table.currentIndex()
    selected = overview.current_path()
    return {
        "headers": headers,
        "columns": columns,
        "numeric": numeric,
        "rows": rows,
        "total": proxy.rowCount(),
        "batch_total": proxy.sourceModel().rowCount(),
        "offset": offset,
        "selected": str(selected) if selected is not None else None,
        "selected_position": current.row() if current.isValid() else None,
        "sort_column": proxy.sortColumn(),
        "sort_descending": proxy.sortOrder() == Qt.SortOrder.DescendingOrder,
    }


def compact_batch(window: MainWindow, offset: int, limit: int) -> dict:
    proxy = window.overview.proxy
    records = []
    for position in range(proxy.rowCount()):
        entry = proxy.sourceModel().row(proxy.mapToSource(proxy.index(position, 0)).row())
        result = entry.result
        usable = result is not None and result.session is not None and not entry.source_issue
        if usable:
            values = entry.compact_values
        else:
            subject = result.raw["headers"].get("Subject") if result and result.raw else None
            values = (subject, window.phase_assignments.get(entry.path), entry.annotation.condition)
            values += (None,) * (len(DATA_COLUMNS) - len(values))
        values = (entry.path.name, entry.quality, *values)
        records.append((entry, values, usable))
    column, descending = getattr(window, "_compact_sort", (0, False))

    def sort_key(record):
        value = record[1][column]
        return value.casefold() if isinstance(value, str) else value

    present = sorted(
        (r for r in records if r[1][column] is not None), key=sort_key, reverse=descending
    )
    missing = [r for r in records if r[1][column] is None]
    records = present + missing
    pairs = paired_paths(window.import_results)
    rows = []
    for entry, values, usable in records[offset : offset + limit]:
        reasons = data_reasons(entry.result) if usable else {}
        cells = []
        for i, value in enumerate(values):
            if value is None:
                if i == 2:
                    cells.append("Unavailable")
                elif i in (3, 4):
                    cells.append("Unassigned")
                else:
                    cells.append("Withheld" if entry.withheld else "Unavailable" if usable else "—")
            elif isinstance(value, float):
                cells.append(f"{value:.4f}")
            else:
                cells.append(str(value))
        rows.append(
            {
                "path": str(entry.path),
                "cells": cells,
                "state_detail": entry.source_issue
                or (entry.result.error if entry.result else "")
                or _pairing_note(entry.result, pairs.get(entry.path, ())),
                "tooltips": [
                    str(entry.path),
                    entry.tooltip(1),
                    *(
                        reasons.get(name) or (str(value) if value is not None else "")
                        for name, value in zip(DATA_COLUMNS, values[2:], strict=True)
                    ),
                ],
                "pending_phase": bool(
                    entry.result
                    and entry.result.session
                    and window.phase_assignments.get(entry.path) != entry.result.imported_phase
                ),
                "imported_phase": entry.result.imported_phase
                if entry.result and entry.result.session
                else None,
                "assigned_phase": window.phase_assignments.get(entry.path),
                "animal_editor": _animal_editor(window, entry.path),
            }
        )
    selected = window.overview.current_path()
    return {
        "headers": ("File", "Quality", *DATA_COLUMNS),
        "descriptions": ("Source file name.", "Import and metric quality.", *COLUMN_GUIDE.values()),
        "columns": list(range(len(DATA_COLUMNS) + 2)),
        "numeric": [i >= 5 for i in range(len(DATA_COLUMNS) + 2)],
        "rows": rows,
        "total": len(records),
        "batch_total": proxy.sourceModel().rowCount(),
        "offset": offset,
        "selected": str(selected) if selected else None,
        "sort_column": column,
        "sort_descending": descending,
    }


def batch_tooltip(window: MainWindow, view: str, path: str, column: int) -> str:
    """Return detailed provenance for a visible row and its original model column."""
    if view == "sessions":
        overview = window.overview
    elif view == "phases":
        overview = window.phase_overview
    else:
        raise ValueError("Unknown batch view.")
    if type(column) is not int or not 0 <= column < overview.proxy.columnCount():
        raise ValueError("Unknown table column.")
    candidate = Path(path)
    source = overview.model.source if view == "phases" else overview.model
    index = source.index_for_path(candidate)
    if not index.isValid():
        raise ValueError("Unknown selected source.")
    if view == "phases":
        index = overview.model.index(index.row(), 0)
    if not overview.proxy.mapFromSource(index).isValid():
        raise ValueError("Source is hidden by the current filters.")
    return overview.proxy.sourceModel().row(index.row()).tooltip(column)


def _widget_table(table) -> dict:
    headers = [
        table.horizontalHeaderItem(i).text() if table.horizontalHeaderItem(i) else ""
        for i in range(table.columnCount())
    ]
    rows = []
    for row in range(table.rowCount()):
        rows.append(
            [
                table.item(row, col).text() if table.item(row, col) else ""
                for col in range(table.columnCount())
            ]
        )
    return {"headers": headers, "rows": rows}


def _mat_section(window: MainWindow, section: str, offset: int, limit: int) -> dict:
    """Page one raw epoc array without treating its elements as behavioral trials."""
    path = window._reviewed_path
    result = window.import_results.get(path)
    recording = (
        result.mat_recording
        if result and not result.error and path not in window._source_issues
        else None
    )
    if recording is None:
        return {"available": False, "message": "No imported MATLAB recording for this session."}

    if not recording.epocs:
        return {
            "available": True,
            "source": recording.record(),
            "message": "The MATLAB recording has no event stores.",
        }

    parts = section.split(":", 2)
    requested_store = parts[1] if len(parts) > 1 else ""
    store = requested_store if requested_store in recording.epocs else next(iter(recording.epocs))
    vector = parts[2] if len(parts) > 2 else "onsets"
    if vector not in ("onsets", "offsets", "values"):
        raise ValueError("Unknown MATLAB event store or array.")
    epoc = recording.epocs[store]
    values = getattr(epoc, vector)
    total = values.size if values is not None else 0

    def text_value(value):
        value = value.item()
        if isinstance(value, float) and not math.isfinite(value):
            return "NaN" if math.isnan(value) else "+Inf" if value > 0 else "-Inf"
        if type(value) is int and abs(value) > 2**53 - 1:
            return str(value)
        return value

    # MATLAB arrays are indexed column-major. Array views do not imply event alignment.
    rows = [
        [index + 1, text_value(values[np.unravel_index(index, values.shape, order="F")])]
        for index in range(offset, min(offset + limit, total))
    ]
    return {
        "available": True,
        "source": recording.record(),
        "store": store,
        "vector": vector,
        "array_present": values is not None,
        "shape": list(values.shape) if values is not None else None,
        "headers": ["Array index (one-based)", "Raw value"],
        "rows": rows,
        "offset": offset,
        "total": int(total),
    }


def _pairing_note(result: ImportResult | None, mates: tuple[Path, ...]) -> str:
    if result is None:
        return ""
    if result.display_only:
        if not mates:
            return "No MAT session shares this subject and date."
        names = ", ".join(item.name for item in mates)
        return f"MAT files matching subject and date: {names}."
    if result.mat_recording is not None and mates:
        names = ", ".join(item.name for item in mates)
        return f"Med-PC files matching subject and date: {names}."
    return ""


def detail_section(window: MainWindow, section: str, offset: int = 0, limit: int = 100) -> dict:
    """Read only the active inspector section, with bounded choice pages."""
    offset, limit = _bounds(offset, limit)
    review = window.review
    if section == "MAT events" or section.startswith("MAT events:"):
        content = _mat_section(window, section, offset, limit)
    elif section == "Trials":
        path = window._reviewed_path
        result = window.import_results.get(path)
        session = (
            result.session
            if result and not result.error and path not in window._source_issues
            else None
        )
        total = review.choice_model.rowCount() if session else 0
        content = {
            "headers": ["Trial", "Choice", "Outcome"],
            "rows": list(islice(trial_values(session), offset, offset + limit)) if session else [],
            "total": total,
            "offset": offset,
            "note": (
                "Choice: 1 = correct, 0 = incorrect. Outcome: 1 = rewarded, "
                "0 = unrewarded. — = unavailable."
            ),
        }
    elif section == "Session metrics":
        content = {
            "note": review.metric_note.text(),
            "table": _widget_table(review.metric_table),
            "diagnostics": review.metric_diagnostics.toPlainText(),
        }
    elif section == "Phase metrics":
        content = {
            "note": review.phase_label.text(),
            "table": _widget_table(review.phase_table),
            "diagnostics": review.phase_diagnostics.toPlainText(),
        }
    elif section == "Med-PC session info":
        content = {
            "note": (
                "Counters as Med-PC reported them. Shown for cross-checking only; "
                "not used in calculations or the compact export."
            )
        }
    elif section == "Decoded choices":
        model = review.choice_model
        content = {
            "headers": list(model.HEADERS),
            "rows": [
                [model.index(row, col).data() for col in range(model.columnCount())]
                for row in range(offset, min(offset + limit, model.rowCount()))
            ],
            "total": model.rowCount(),
            "offset": offset,
        }
    else:
        fields = {
            "Session details": review.details,
            "Analysis metadata": review.analysis_details,
            "Warnings and checks": review.warnings,
            "Source text": review.source,
        }
        if section not in fields:
            raise ValueError("Unknown inspector section.")
        content = fields[section].toPlainText()
    summary = review.summary.text()
    path = window._reviewed_path
    index = window.overview.model.index_for_path(path)
    if index.isValid():
        row = window.overview.model.row(index.row())
        if row.withheld:
            summary += " · Metrics withheld"
        result = row.result
        if result and result.session:
            imported = result.imported_phase
            pending = window.phase_assignments.get(path)
            if pending != imported:
                summary += (
                    f" · Imported phase: {imported or 'Unassigned'}. "
                    f"Re-import to apply: {pending or 'Unassigned'}."
                )
    result = window.import_results.get(path)
    source_format = (
        "medpc_display"
        if result and result.display_only
        else "tdt_mat"
        if result and result.session and result.session.metadata.get("format") == "tdt_mat"
        else "medpc"
    )
    mat_task = (
        result.session.metadata.get("mat_task")
        if result and result.session and source_format == "tdt_mat"
        else None
    )
    return {
        "summary": summary,
        "content": content,
        "source_format": source_format,
        "mat_task": mat_task,
        "medpc_cards": display_cards(window.import_results, path),
    }
