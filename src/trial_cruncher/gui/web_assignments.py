"""Assignment editor transactions over the current batch of discovered source IDs."""

from dataclasses import asdict
from pathlib import Path

from trial_cruncher.analysis_metadata import AnalysisMetadata, analysis_metadata_from_dict
from trial_cruncher.bulk_assignments import parse_bulk_assignments
from trial_cruncher.gui.window import MainWindow
from trial_cruncher.processing import exported_mat_source


def assignment_page(window: MainWindow, offset: int, limit: int) -> dict:
    if offset < 0 or not 1 <= limit <= 250:
        raise ValueError("Invalid assignment page.")
    # The overview model contains the entire batch in stable path order.
    rows = window.overview.model.rows
    return {
        "total": len(rows),
        "rows": [
            {
                "id": str(row.path),
                "phase": window.phase_assignments.get(row.path, ""),
                "source_subject": row.result.source_subject_id if row.result else None,
                "metadata": asdict(window.metadata_assignments.get(row.path, AnalysisMetadata())),
            }
            for row in rows[offset : offset + limit]
        ],
    }


def bulk_import_assignments(window: MainWindow, text: str) -> dict:
    """Parse CSV/TSV text against the current batch without mutating saved state."""
    if window._is_working() or window._closing:
        raise ValueError("Wait for the current operation to finish.")
    paths = tuple(sorted(window.selected_files, key=str))
    source_subjects = {}
    effective_subjects = {}
    resolved_paths = {}
    for path in paths:
        result = window.import_results.get(path)
        annotation = window.metadata_assignments.get(
            path, result.analysis_metadata if result else AnalysisMetadata()
        )
        source_sub = result.source_subject_id if result else None
        source_subjects[path] = source_sub
        effective_subjects[path] = (
            annotation.subject_id if annotation.subject_id is not None else source_sub
        )
        resolved_paths[path] = exported_mat_source(path, result)
    return parse_bulk_assignments(
        text,
        paths,
        source_subjects=source_subjects,
        effective_subjects=effective_subjects,
        resolved_paths=resolved_paths,
    )


def _validate_phase_changes(window: MainWindow, changes: list, phases: dict[Path, str]) -> bool:
    if not isinstance(changes, list):
        raise ValueError("Invalid phase assignment fields.")
    seen = set()
    for item in changes:
        if not isinstance(item, dict) or set(item) != {"id", "before", "value"}:
            raise ValueError("Invalid assignment row.")
        if not isinstance(item["id"], str):
            raise ValueError("Invalid source identifier.")
        path = Path(item["id"])
        if path not in window.selected_files or path in seen:
            raise ValueError("Recording selection changed. Reopen the editor.")
        seen.add(path)
        if phases.get(path, "") != item["before"] or not isinstance(item["value"], str):
            raise ValueError(f"Phase assignment changed or is invalid for {path}.")
        label = item["value"].strip()
        if label:
            phases[path] = label
        else:
            phases.pop(path, None)
    return bool(changes)


def _validate_metadata_changes(
    window: MainWindow, changes: list, metadata: dict[Path, AnalysisMetadata]
) -> bool:
    if not isinstance(changes, list):
        raise ValueError("Invalid metadata assignment fields.")
    seen = set()
    for item in changes:
        if not isinstance(item, dict) or set(item) != {"id", "before", "value"}:
            raise ValueError("Invalid assignment row.")
        if not isinstance(item["id"], str):
            raise ValueError("Invalid source identifier.")
        path = Path(item["id"])
        if path not in window.selected_files or path in seen:
            raise ValueError("Recording selection changed. Reopen the editor.")
        seen.add(path)
        current = metadata.get(path, AnalysisMetadata())
        if analysis_metadata_from_dict(item["before"]) != current:
            raise ValueError(f"Metadata changed for {path}. Reopen the editor.")
        try:
            value = analysis_metadata_from_dict(item["value"])
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc
        if value.is_assigned:
            metadata[path] = value
        else:
            metadata.pop(path, None)
    return bool(changes)


def save_assignments(window: MainWindow, payload: dict) -> None:
    """Validate all edits, including their original values, before applying any."""
    if window._is_working() or window._closing:
        raise ValueError("Wait for the current operation to finish.")
    if not isinstance(payload, dict):
        raise ValueError("Invalid assignment request.")
    phases = window.phase_assignments.copy()
    metadata = window.metadata_assignments.copy()
    if payload.get("kind") == "both":
        if set(payload) != {"kind", "phase_changes", "metadata_changes"}:
            raise ValueError("Invalid assignment request.")
        did_phase = _validate_phase_changes(window, payload["phase_changes"], phases)
        did_meta = _validate_metadata_changes(window, payload["metadata_changes"], metadata)
        if did_phase:
            window.apply_phase_assignments(phases)
        if did_meta:
            window.apply_metadata_assignments(metadata)
        return
    if set(payload) != {"kind", "changes"}:
        raise ValueError("Invalid assignment request.")
    kind, changes = payload["kind"], payload["changes"]
    if kind == "phase":
        if _validate_phase_changes(window, changes, phases):
            window.apply_phase_assignments(phases)
    elif kind == "metadata":
        if _validate_metadata_changes(window, changes, metadata):
            window.apply_metadata_assignments(metadata)
    else:
        raise ValueError("Invalid assignment fields.")
