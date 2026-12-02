"""Compact tables derived from reviewed results and their existing provenance."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pandas as pd

from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.compact_results import DATA_COLUMNS, data_reasons, data_values, trial_values
from trial_cruncher.processing import ImportResult, exported_mat_source
from trial_cruncher.tables import json_text

METADATA_COLUMNS = (
    "Source file",
    "Data row",
    "Status",
    "Subject ID",
    "Phase",
    "Treatment",
    "Inclusion",
    "Inclusion reason",
    "Source date",
    "Program",
    "SHA-256",
    "Warnings",
    "Error",
    "Metric unavailability",
)
TRIAL_COLUMNS = ("Source file", "ID", "Phase", "Treatment", "Trial", "Choice", "Outcome")


def compact_data(results: Mapping[Path, ImportResult], paths: Sequence[Path]) -> pd.DataFrame:
    """Build the same ordered recording rows for CSV and Excel."""
    selected = [
        (path, results[path])
        for path in paths
        if path in results and results[path].session is not None and not results[path].error
    ]
    include_source = any(result.mat_recording is not None for _, result in selected)
    rows = [
        (
            (*data_values(result), str(exported_mat_source(path, result)))
            if include_source
            else data_values(result)
        )
        for path, result in selected
    ]
    columns = (*DATA_COLUMNS, "Source file") if include_source else DATA_COLUMNS
    return pd.DataFrame(rows, columns=columns, dtype=object)


def compact_metadata(
    results: Mapping[Path, ImportResult],
    paths: Sequence[Path],
    assignments: Mapping[Path, AnalysisMetadata] | None,
    manifest: dict,
) -> pd.DataFrame:
    rows = []
    data_rows = {}
    next_row = 2
    for path in paths:
        result = results.get(path)
        if result is None or result.session is None or result.error:
            continue
        data_rows[str(exported_mat_source(path, result))] = next_row
        next_row += 1
    for item in manifest["inputs"]:
        path = Path(item["source_file"])
        result = next(
            (
                candidate
                for selected, candidate in results.items()
                if exported_mat_source(selected, candidate) == path
            ),
            results.get(path),
        )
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
                str(path),
                data_rows.get(str(path)),
                item["status"],
                session.subject_id if session else raw["headers"].get("Subject") if raw else None,
                phase,
                annotation.condition,
                annotation.inclusion_status,
                annotation.inclusion_reason,
                raw["headers"].get("Start Date")
                if raw
                else result.mat_recording.recording_date
                if result and result.mat_recording
                else None,
                raw["headers"].get("MSN") if raw else None,
                item["source_sha256"],
                "\n".join(item["warnings"]),
                item["error"],
                "\n".join(f"{metric}: {reason}" for metric, reason in data_reasons(result).items())
                if result and session
                else None,
            )
        )
    frame = pd.DataFrame(rows, columns=METADATA_COLUMNS, dtype=object)
    if any(item.get("format") == "tdt_mat" for item in manifest["inputs"]):
        frame["Format"] = [
            "MATLAB (TDT)"
            if item.get("format") == "tdt_mat"
            else "Med-PC"
            if item["status"] == "exported"
            else None
            for item in manifest["inputs"]
        ]
    return frame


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


def compact_tables(
    results: Mapping[Path, ImportResult],
    paths: Sequence[Path],
    assignments: Mapping[Path, AnalysisMetadata] | None,
    manifest: dict,
) -> dict[str, pd.DataFrame]:
    trials = []
    for path in paths:
        result = results.get(path)
        if not result or not result.session or result.error:
            continue
        values = data_values(result)
        if result.mat_recording is None:
            trials.extend(
                (str(path), *values[:3], *trial) for trial in trial_values(result.session)
            )
    tables = {
        "data.csv": compact_data(results, paths),
        "trials.csv": pd.DataFrame(trials, columns=TRIAL_COLUMNS, dtype=object),
        "metadata.csv": compact_metadata(results, paths, assignments, manifest),
    }
    if any("mat_recording" in item for item in manifest["inputs"]):
        tables["mat_event_stores.csv"] = mat_inventory(manifest["inputs"])
    return tables
