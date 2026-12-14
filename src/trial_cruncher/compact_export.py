"""Compact tables derived from reviewed results and their existing provenance."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pandas as pd

from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.compact_results import (
    DATA_EXPORT_COLUMNS,
    INCLUSION,
    INCLUSION_REASON,
    PHASE,
    SOURCE_FILE,
    SUBJECT,
    TREATMENT,
    data_reasons,
    data_values,
    trial_values,
)
from trial_cruncher.mat_prl import pe1_window_text
from trial_cruncher.processing import ImportResult, exported_mat_source
from trial_cruncher.tables import json_text

METADATA_COLUMNS = (
    SOURCE_FILE,
    "Data row",
    "Status",
    SUBJECT,
    PHASE,
    TREATMENT,
    INCLUSION,
    INCLUSION_REASON,
    "Source date",
    "Program",
    "SHA-256",
    "Warnings",
    "Error",
    "Metric unavailability",
    "Format",
    "Pe1 window",
)
TRIAL_COLUMNS = (SOURCE_FILE, SUBJECT, PHASE, TREATMENT, "Trial", "Choice", "Outcome")


def compact_data(results: Mapping[Path, ImportResult], paths: Sequence[Path]) -> pd.DataFrame:
    """Build the same ordered recording rows for CSV and Excel."""
    rows = []
    for path in paths:
        result = results.get(path)
        if result is None or result.session is None or result.error:
            continue
        source = str(exported_mat_source(path, result))
        if result.animal_scores:
            rows.extend((*data_values(result, animal), source) for animal in result.animal_scores)
        else:
            rows.append((*data_values(result), source))
    return pd.DataFrame(rows, columns=DATA_EXPORT_COLUMNS, dtype=object)


def compact_metadata(
    results: Mapping[Path, ImportResult],
    paths: Sequence[Path],
    assignments: Mapping[Path, AnalysisMetadata] | None,
    manifest: dict,
) -> pd.DataFrame:
    rows = []
    next_row = 2
    # Manifest inputs follow the selected paths, including failures and pending imports.
    for path, item in zip(paths, manifest["inputs"], strict=True):
        result = results.get(path)
        data_row = None
        score_count = len(result.animal_scores) if result and result.animal_scores else 0
        if item["status"] == "exported":
            data_row = next_row
            next_row += score_count or 1
        annotation = (
            result.analysis_metadata
            if result
            else (assignments or {}).get(path, AnalysisMetadata())
        )
        raw = result.raw if result else None
        session = result.session if result else None
        phase = result.imported_phase if result else None
        rows.append(
            (
                item["source_file"],
                data_row,
                item["status"],
                "; ".join(animal.session.subject_id or "" for animal in result.animal_scores)
                if result and result.animal_scores
                else session.subject_id
                if session
                else raw["headers"].get("Subject")
                if raw
                else None,
                phase,
                annotation.condition,
                annotation.inclusion_status,
                annotation.inclusion_reason,
                raw["headers"].get("Start Date")
                if raw
                else result.mat_recording.recording_date
                if result and result.mat_recording
                else None,
                raw["headers"].get("MSN")
                if raw
                else session.metadata.get("program")
                if session
                else None,
                item["source_sha256"],
                "\n".join(item["warnings"]),
                item["error"],
                "\n".join(
                    f"{label}{metric}: {reason}"
                    for animal in (result.animal_scores or (None,))
                    for metric, reason in data_reasons(result, animal).items()
                    for label in (
                        (f"{animal.session.subject_id or 'Animal'} — ",)
                        if result.animal_scores and len(result.animal_scores) > 1
                        else ("",)
                    )
                )
                if result and session
                else None,
                "MATLAB (TDT)"
                if item.get("format") == "tdt_mat"
                else "Med-PC"
                if item["status"] in ("exported", "display_only")
                else None,
                pe1_window_text()
                if session and session.metadata.get("mat_task") == "prl"
                else None,
            )
        )
    return pd.DataFrame(rows, columns=METADATA_COLUMNS, dtype=object)


def mat_inventory(inputs: list[dict]) -> pd.DataFrame:
    """List recorded TDT event stores without assigning behavioral meanings."""
    rows = []
    for item in inputs:
        mat = item.get("mat_recording")
        if mat is None:
            continue
        for name, counts in (mat["epocs"] or {None: {}}).items():
            rows.append(
                (
                    item["source_file"],
                    item["source_sha256"],
                    mat["block_name"],
                    mat["recording_date"],
                    mat["utc_start_time"],
                    mat["time_origin"],
                    mat["time_unit"],
                    name,
                    counts.get("onset_count"),
                    counts.get("offset_count"),
                    counts.get("value_count"),
                    json_text(counts["value_shape"])
                    if counts.get("value_shape") is not None
                    else None,
                )
            )
    return pd.DataFrame(
        rows,
        columns=(
            "Source file",
            "SHA-256",
            "Block",
            "Recording date",
            "UTC start",
            "Time origin",
            "Time unit",
            "Event store",
            "Onsets",
            "Offsets",
            "Values",
            "Values shape",
        ),
        dtype=object,
    )


def compact_trials(results: Mapping[Path, ImportResult], paths: Sequence[Path]) -> pd.DataFrame:
    """One row per recorded choice. Unselected and FR MATLAB files have no trials."""
    trials = []
    for path in paths:
        result = results.get(path)
        if not result or not result.session or result.error:
            continue
        if result.mat_recording is not None and result.session.metadata.get("mat_task") != "prl":
            continue
        values = data_values(result)
        source = str(exported_mat_source(path, result))
        trials.extend((source, *values[:3], *trial) for trial in trial_values(result.session))
    return pd.DataFrame(trials, columns=TRIAL_COLUMNS, dtype=object)


def compact_tables(
    results: Mapping[Path, ImportResult],
    paths: Sequence[Path],
    assignments: Mapping[Path, AnalysisMetadata] | None,
    manifest: dict,
) -> dict[str, pd.DataFrame]:
    return {
        "data.csv": compact_data(results, paths),
        "trials.csv": compact_trials(results, paths),
        "metadata.csv": compact_metadata(results, paths, assignments, manifest),
    }
