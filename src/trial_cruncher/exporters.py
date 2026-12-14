"""Exclusive-create writers and complete session/choice export bundles."""

import csv
import logging
import platform
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import asdict, replace
from datetime import UTC, datetime
from importlib.metadata import version
from itertools import count
from pathlib import Path
from typing import Literal, Protocol

import pandas as pd

from trial_cruncher import __version__, phase_metrics
from trial_cruncher.aggregation import AnalysisPlan, build_analysis
from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.exclusive_file import open_exclusive
from trial_cruncher.medpc_session import DISPLAY_ROLE
from trial_cruncher.prl import CHOICE_STORAGE_POLICY
from trial_cruncher.prl_metrics import (
    DEFINITION_SET,
    DEFINITION_VERSION,
    ELIGIBILITY_POLICY,
    MAT_RATE,
    METRIC_UNITS,
)
from trial_cruncher.processing import (
    ImportResult,
    exported_mat_source,
    resolved_mat_source_differs,
    reviewed_source_hashes,
    validate_reviewed_result,
)
from trial_cruncher.source_tracking import require_current_sources
from trial_cruncher.tables import (
    SCHEMA_VERSION,
    build_choice_table,
    build_phase_table,
    build_session_table,
    json_text,
)

logger = logging.getLogger(__name__)
ExportFormat = Literal["csv", "xlsx"]
ExportProfile = Literal["compact", "detailed"]
_DISPLAY_COLUMNS = (
    "Source file",
    "Subject",
    "Start date",
    "Protocol",
    "Response",
    "Reward",
    "Program",
    "Variable",
    "Label",
    "Value",
    "Role",
)


def _medpc_display_rows(results: Mapping[Path, ImportResult], paths: Sequence[Path]) -> list[tuple]:
    rows = []
    for path in paths:
        result = results.get(path)
        if result is None or not result.display_only:
            continue
        info = result.medpc_display
        source = str(path)
        for counter in info.counters:
            rows.append(
                (
                    source,
                    info.subject_id,
                    info.start_date,
                    info.protocol,
                    info.response,
                    info.reward,
                    info.program,
                    counter.variable,
                    counter.label,
                    counter.value,
                    DISPLAY_ROLE,
                )
            )
    return rows


_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAME = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[1-9¹²³])", re.I)


def _fit_name(name: str, byte_limit: int = 255) -> str:
    # UTF-8 bounds also fit Windows' limit of 255 UTF-16 units.
    return name.encode("utf-8")[:byte_limit].decode("utf-8", errors="ignore").rstrip(" .")


def default_export_folder_name(project_name: str = "") -> str:
    project = _INVALID_NAME.sub("-", project_name).strip(" .") or "unsaved"
    return _fit_name(f"{datetime.now():%Y%m%d}-trial-cruncher-export-{project}")


def validate_export_folder_name(name: str) -> str:
    """Accept a portable directory component, before opening the native picker."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Enter a name for the export folder.")
    if len(name.encode("utf-8")) > 255:
        raise ValueError("The folder name exceeds 255 UTF-8 bytes. Choose a shorter name.")
    if (
        name != name.strip()
        or name.endswith(".")
        or _INVALID_NAME.search(name)
        or _RESERVED_NAME.fullmatch(name.partition(".")[0].rstrip(" "))
    ):
        raise ValueError(
            "Choose a folder name without reserved characters, device names, "
            "or trailing spaces or periods."
        )
    return name


def _create_export_folder(parent: Path, name: str) -> Path:
    for number in count(1):
        suffix = "" if number == 1 else f"-{number}"
        destination = parent / (_fit_name(name, 255 - len(suffix)) + suffix)
        try:
            destination.mkdir()
        except FileExistsError:
            continue
        return destination


class Exporter(Protocol):
    def export(self, table: pd.DataFrame, destination: Path) -> Path:
        """Write a provenance-bearing table; refuse source paths and existing files."""
        ...


class CSVExporter:
    def __init__(self, source_paths: Sequence[Path] = ()) -> None:
        self.source_paths = {path.resolve() for path in source_paths}

    def export(self, table: pd.DataFrame, destination: Path) -> Path:
        """Never replace existing files (including symlinks) or a known input path."""
        if destination.resolve() in self.source_paths:
            raise ValueError("An export cannot use an input file's path.")
        # Exclusive creation is the overwrite guard, including concurrent attempts.
        stream = open_exclusive(destination, binary=False)
        try:
            with stream:
                writer = csv.writer(stream)
                writer.writerow(table.columns)
                for row in table.itertuples(index=False, name=None):
                    writer.writerow(
                        ""
                        if value is None or pd.isna(value)
                        else str(value).lower()
                        if isinstance(value, bool)
                        else str(value)
                        for value in row
                    )
        except Exception:
            # The stream is closed even if flush/close failed. Open failures never
            # reach this block, so an existing destination cannot be removed.
            destination.unlink()
            raise
        return destination


def _dependency_versions() -> dict[str, str]:
    return {name: version(name) for name in ("pandas", "numpy", "openpyxl", "PySide6", "scipy")}


def export_import_results(
    results: Mapping[Path, ImportResult],
    selected_paths: Sequence[Path],
    parent: Path,
    export_format: ExportFormat = "csv",
    *,
    assignments: Mapping[Path, AnalysisMetadata] | None = None,
    analysis_plan: AnalysisPlan | None = None,
    profile: ExportProfile = "detailed",
    folder_name: str | None = None,
) -> Path:
    """Export the reviewed snapshot into a fresh folder; record excluded inputs.

    All tables are built before writing. An ordinary write failure removes this
    attempt's folder. The manifest is written last as the completion marker.
    """
    if export_format not in ("csv", "xlsx"):
        raise ValueError("Export format must be csv or xlsx.")
    if profile not in ("compact", "detailed"):
        raise ValueError("Export profile must be compact or detailed.")
    folder_name = validate_export_folder_name(
        default_export_folder_name() if folder_name is None else folder_name
    )
    paths = tuple(sorted(set(selected_paths), key=str))
    if any(not path.is_absolute() for path in paths):
        # Use the selected path for verification, including when it is a symlink.
        absolute = tuple(path.absolute() for path in paths)
        if len(set(absolute)) != len(paths):
            raise ValueError("The same source was selected more than once; remove duplicate paths.")
        results = {
            path.absolute(): replace(result, source_file=result.source_file.absolute())
            for path in paths
            if (result := results.get(path)) is not None
        }
        assignments = {path.absolute(): value for path, value in (assignments or {}).items()}
        paths = tuple(sorted(absolute, key=str))
    sessions = []
    summaries = {}
    phases = {}
    annotations = {}
    inputs = []
    selected_by_source: dict[Path, Path] = {}
    for path in paths:
        result = results.get(path)
        source = exported_mat_source(path, result)
        if source in selected_by_source:
            raise ValueError(
                f"Two selections identify the same recording: {selected_by_source[source]} "
                f"and {path}. Select one path and review its assignments before exporting."
            )
        selected_by_source[source] = path
        annotation = (
            result.analysis_metadata
            if result
            else (assignments or {}).get(path, AnalysisMetadata())
        )
        if not isinstance(annotation, AnalysisMetadata):
            raise ValueError(
                "Invalid manual analysis metadata; review assignments before exporting."
            )
        session = result.session if result and not result.error else None
        display_only = result is not None and result.display_only
        if session is not None:
            if analysis_plan is None or profile == "compact":
                validate_reviewed_result(result)
            scored = result.animal_scores if result.animal_scores else None
            if scored:
                for animal in scored:
                    sessions.append(animal.session)
                    key = (animal.session.source_file, animal.session.session_id)
                    annotations[key] = animal.analysis_metadata
                    summaries[key] = animal.summary or animal.prl_summary
                    if animal.phase_summary is not None:
                        phases[key] = animal.phase_summary
            else:
                sessions.append(session)
                annotations[session.source_file] = annotation
                summaries[session.source_file] = result.summary
                phases[session.source_file] = result.phase_summary
        if (
            result
            and result.mat_recording
            and resolved_mat_source_differs(
                path, result.mat_recording.source_file, result.mat_recording.source_sha256
            )
        ):
            raise ValueError("Selected MAT source differs from the reviewed recording; re-import.")
        raw = result.raw if result else None
        if session is not None:
            warnings = session.warnings
        elif display_only and result is not None and result.medpc_display is not None:
            warnings = result.medpc_display.warnings
        else:
            warnings = raw.get("warnings", ()) if raw else ()
        item = {
            "source_file": str(source),
            "status": "exported"
            if session is not None
            else "display_only"
            if display_only
            else "failed"
            if result is not None
            else "not_imported",
            "error": result.error if result else None,
            "source_sha256": raw.get("source_sha256") if raw else None,
            "warnings": warnings,
            "analysis_metadata": asdict(annotation),
            "analysis_metadata_sha256": annotation.sha256,
            "analysis_metadata_source": "manual" if annotation.is_assigned else "unassigned",
            "analysis_inclusion_status": annotation.inclusion_status,
        }
        if result and result.mat_recording is not None:
            item["source_sha256"] = result.source_sha256
            item["format"] = "tdt_mat"
            recorded = result.session.metadata if result.session else {}
            item["mat_task"] = recorded.get("mat_file_task", recorded.get("mat_task"))
            item["mat_recording"] = result.mat_recording.record()
        inputs.append(item)
    display_rows = _medpc_display_rows(results, paths) if profile == "detailed" else []
    if not sessions and not display_rows:
        raise ValueError("Import at least one supported session before exporting.")
    expected_hashes = reviewed_source_hashes(results, paths)
    if analysis_plan is None or profile == "compact":
        require_current_sources(expected_hashes)
        derived = {}
    else:
        # Analysis checks both review versions and source freshness for the batch.
        derived = build_analysis(analysis_plan, results, paths, assignments)
    tables = {}
    if profile == "detailed":
        tables = {
            "sessions.csv": build_session_table(sessions, summaries, annotations),
            "choices.csv": build_choice_table(sessions, phases, annotations),
            "phase_metrics.csv": build_phase_table(sessions, phases, summaries, annotations),
        }
        mat_recordings = [
            r.mat_recording
            for path in paths
            if (r := results.get(path)) and not r.error and r.mat_recording is not None
        ]
        if mat_recordings:
            from trial_cruncher.compact_export import mat_inventory
            from trial_cruncher.excel import MAX_ROWS
            from trial_cruncher.mat_tables import mat_array_table

            tables["mat_event_stores.csv"] = mat_inventory(inputs)
            tables["mat_arrays.csv"] = mat_array_table(
                mat_recordings, max_rows=MAX_ROWS if export_format == "xlsx" else None
            )
        if display_rows:
            tables["medpc_session_info.csv"] = pd.DataFrame(
                display_rows, columns=_DISPLAY_COLUMNS, dtype=object
            )
        tables.update(derived)
    from trial_cruncher.mat_operant import METRIC_UNITS as OPERANT_UNITS

    metric_versions = {
        metric.name: metric.definition_version
        for summary in summaries.values()
        if summary
        for metric in summary.metrics
    }
    metric_names = dict.fromkeys(metric_versions)
    metric_units = {**METRIC_UNITS, **OPERANT_UNITS}
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "application_version": __version__,
        "created_at_utc": datetime.now(UTC).isoformat(),
        "python_version": platform.python_version(),
        "dependency_versions": _dependency_versions(),
        "snapshot": (
            "Reviewed import results; source hashes checked before export and before completion."
        ),
        "configuration": {
            "row_levels": ["session", "choice", "phase"],
            "session_filter": "Successful imports, including sessions with warnings",
            "analysis_inclusion": (
                "Manual study flags only: all successful recordings are exported, including "
                "Excluded and Not reviewed. Display filters do not change "
                "inclusion or export scope."
            ),
            "choice_filter": "All normalized choice events, including invalid decoded choices",
            "order": "Source path, then normalizer event order (Med-PC C index)",
            "metrics": [
                {
                    "name": name,
                    "definition_version": metric_versions[name],
                    "unit": metric_units[name],
                }
                for name in metric_names
            ],
            "metric_definition_set": DEFINITION_SET,
            "metric_definition_version": DEFINITION_VERSION,
            "metric_eligibility_policy": ELIGIBILITY_POLICY,
            "choice_storage_policy": CHOICE_STORAGE_POLICY,
            "medpc_trials_per_minute": {
                "formula": "60 * validated recorded choices / S",
                "scope": "whole session",
                "duration_source": "S (task-relative seconds)",
                "unit": "choices/min",
                "saved_A3": "raw only; not substituted",
                "column": "Trials/min",
                "phase_table": "not copied; read Trials/min on the session table",
            },
            "choice_encoding": {
                "Choice": "1 = correct, 0 = incorrect, blank = unavailable",
                "Outcome": "1 = rewarded, 0 = unrewarded, blank = unavailable",
            },
            "proportion_correct_denominator": "Recorded choices; no configured target substitution",
            "task_configuration": (
                "User-assigned phase per source; raw acquisition fields in metadata_json"
            ),
            "phase_definition_set": phase_metrics.DEFINITION_SET,
            "phase_definition_version": phase_metrics.DEFINITION_VERSION,
            "phase_policy": phase_metrics.POLICY,
            "phase_metrics": list(phase_metrics.METRIC_LABELS),
            "phase_configurations": [
                {
                    "source_file": str(p),
                    "configuration_sha256": phase.config.sha256,
                    "configuration": asdict(phase.config),
                }
                for p, phase in phases.items()
                if phase is not None
            ],
        },
        "serialization": {
            "encoding": "UTF-8",
            "delimiter": ",",
            "missing_csv": "empty field",
            "booleans": "true/false",
            "missing_json": "null",
            "decimals_json": "strings",
            "array_indices_json": "object keys as strings",
        },
        "tables": {
            name: {"rows": len(table), "columns": list(table.columns)}
            for name, table in tables.items()
        },
        "inputs": inputs,
        **(
            {
                "aggregation": {
                    **analysis_plan.record(),
                    "plan_sha256": analysis_plan.sha256,
                    "analysis_table_version": "2",
                    "tables": list(derived),
                }
            }
            if analysis_plan
            else {}
        ),
    }
    if any("mat_recording" in item for item in inputs):
        manifest["configuration"]["mat_recording"] = {
            "event_stores": "Raw TDT event-store inventory, independent of task selection",
            "behavioral_metrics": (
                "PRL metrics are calculated for user-selected PRL recordings when eligible; "
                "FR and unselected MATLAB tasks have no PRL metrics. Per-input task, "
                "status and warnings are recorded in inputs and session metadata."
            ),
            "trials_per_minute": {
                "name": MAT_RATE,
                "definition_version": DEFINITION_VERSION,
                "formula": "60 * validated recorded choices / (last choice - first cue + 5)",
                "duration_source": (
                    "earliest St1 cue to last deduplicated CL1/IL1 choice, plus 5 seconds"
                ),
                "unit": "choices/min",
                "scope": "whole session",
                "missing_data": "unavailable when cue, valid choice, or valid duration is missing",
                "aggregation": "pooled separately from Med-PC trials per minute",
            },
        }
        if profile == "detailed":
            manifest["configuration"]["mat_recording"]["arrays"] = (
                "Independent onset, offset and data arrays. One-based MATLAB linear index "
                "in column-major order. Onsets and offsets are TDT recording-clock seconds. "
                "Nonfinite elements are literal NaN, +Inf and -Inf."
            )
    if "medpc_session_info.csv" in tables:
        manifest["configuration"]["medpc_session_info"] = {
            "role": "display_only",
            "table": "medpc_session_info.csv",
            "sheet": "Med-PC session info",
            "excluded_from": ["metrics", "aggregation", "compact export"],
        }
    workbook = None
    if profile == "compact":
        from trial_cruncher.compact_export import compact_tables

        if export_format == "csv":
            tables = compact_tables(results, paths, assignments, manifest)
        manifest["profile"] = "compact"
        manifest["compact_profile_version"] = "3"
        manifest["configuration"]["task_configuration"] = "User-assigned phase per source"
        manifest["format"] = export_format
        manifest["configuration"]["row_levels"] = ["recording", "choice"]
        manifest["configuration"]["medpc_trials_per_minute"].pop("phase_table")
        manifest["configuration"]["compact_choice_encoding"] = {
            **manifest["configuration"]["choice_encoding"],
            "trial": "1-based recorded choice order",
        }
        manifest["tables"] = {
            name: {"rows": len(table), "columns": list(table.columns)}
            for name, table in tables.items()
        }
        # The plan remains recorded for provenance. Compact export contains
        # individual recordings; the detailed profile contains analysis tables.
        if analysis_plan:
            manifest["aggregation"]["tables"] = []
    if export_format == "xlsx" and profile == "compact":
        from trial_cruncher.compact_excel import build_compact_workbook

        workbook = build_compact_workbook(results, paths, manifest, assignments)
    elif export_format == "xlsx":
        from trial_cruncher.excel import build_workbook

        workbook = build_workbook(
            tables["sessions.csv"],
            tables["choices.csv"],
            manifest,
            tables["phase_metrics.csv"],
            derived,
            tables.get("mat_event_stores.csv"),
            tables.get("mat_arrays.csv"),
            tables.get("medpc_session_info.csv"),
        )
    manifest_text = json_text(manifest)
    destination = _create_export_folder(parent.resolve(), folder_name)
    try:
        source_paths = (*paths, *(session.source_file for session in sessions))
        if workbook is not None:
            from trial_cruncher.excel import save_workbook

            save_workbook(workbook, destination / "results.xlsx", source_paths)
        else:
            writer = CSVExporter(source_paths)
            for name, table in tables.items():
                writer.export(table, destination / name)
        require_current_sources(expected_hashes)
        with open_exclusive(destination / "manifest.json", binary=False) as stream:
            stream.write(manifest_text + "\n")
    except Exception:
        try:
            shutil.rmtree(destination)
        except OSError:
            logger.exception("Could not remove incomplete export folder %s", destination)
        raise
    finally:
        if workbook is not None:
            workbook.close()
    return destination
