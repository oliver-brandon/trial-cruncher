"""Compact CSV export preserves reviewed values, identity and stale-source checks."""

import csv
import json

import pytest
from openpyxl import load_workbook
from scipy.io import savemat

from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.compact_export import METADATA_COLUMNS, TRIAL_COLUMNS
from trial_cruncher.compact_results import DATA_EXPORT_COLUMNS
from trial_cruncher.exporters import export_import_results
from trial_cruncher.processing import import_medpc_file, import_recording
from trial_cruncher.source_tracking import SourcesChangedError

COMPACT_FILES = {"data.csv", "trials.csv", "metadata.csv", "manifest.json"}
COMPACT_SHEETS = ["Data", "Trials", "Metadata"]


def test_compact_csv_values_metadata_and_changed_source(tmp_path, phase_input):
    source = phase_input((1, 7, 1), name="session.txt")
    annotation = AnalysisMetadata("Vehicle", included=False, inclusion_reason="Retest")
    result = import_medpc_file(source, "Reversal", annotation)
    parent = tmp_path / "exports"
    parent.mkdir()
    output = export_import_results({source: result}, [source], parent, profile="compact")
    with (output / "data.csv").open(newline="") as stream:
        (row,) = csv.DictReader(stream)
    assert row["Treatment"] == "Vehicle"
    assert float(row["Proportion correct"]) == pytest.approx(2 / 3)
    assert row["Trials to criterion"] == ""
    with (output / "trials.csv").open(newline="") as stream:
        trials = list(csv.DictReader(stream))
    assert [(r["Trial"], r["Choice"], r["Outcome"]) for r in trials] == [
        ("1", "1", "1"),
        ("2", "0", "0"),
        ("3", "1", "1"),
    ]
    with (output / "metadata.csv").open(newline="") as stream:
        (metadata,) = csv.DictReader(stream)
    assert metadata["Inclusion"] == "Excluded"
    assert metadata["Inclusion reason"] == "Retest"
    assert "Trials to criterion:" in metadata["Metric unavailability"]
    manifest = json.loads((output / "manifest.json").read_text())
    assert manifest["profile"] == "compact"
    source.write_text(source.read_text() + "\n")
    with pytest.raises(SourcesChangedError):
        export_import_results({source: result}, [source], parent, profile="compact")
    assert len(list(parent.iterdir())) == 1


def test_metadata_rows_link_data_for_duplicate_subject_and_failed_file(tmp_path, phase_input):
    first = phase_input((1,), name="a.txt")
    failed = phase_input((1,), name="b.txt", program="UNKNOWN")
    second = phase_input((7,), name="c.txt")
    results = {
        path: import_medpc_file(path, "Reversal", AnalysisMetadata("A", included=True))
        for path in (first, failed, second)
    }
    output = export_import_results(results, [first, failed, second], tmp_path, profile="compact")
    with (output / "data.csv").open(newline="") as stream:
        data = list(csv.DictReader(stream))
    assert [row["ID"] for row in data] == ["0007", "0007"]
    with (output / "metadata.csv").open(newline="") as stream:
        metadata = {row["Source file"]: row for row in csv.DictReader(stream)}
    assert [metadata[str(p)]["Data row"] for p in (first, failed, second)] == ["2", "", "3"]
    assert metadata[str(failed)]["Status"] == "failed"
    assert metadata[str(failed)]["Error"]
    assert "Recording details" not in metadata[str(first)]
    assert metadata[str(first)]["Format"] == "Med-PC"
    assert metadata[str(failed)]["Format"] == ""


def _headers(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return next(csv.reader(stream))


def test_compact_columns_stay_stable_for_medpc_and_mixed_batches(tmp_path, phase_input):
    medpc = phase_input((1, 7), name="session.txt")
    mat = tmp_path / "recording.mat"
    savemat(mat, {"data": {"epocs": {"CL1_": {"onset": [1.0, 3.0]}}}})
    medpc_only = {medpc: import_medpc_file(medpc, "Reversal")}
    mixed = {**medpc_only, mat: import_recording(mat, "Reversal")}

    medpc_csv = export_import_results(medpc_only, [medpc], tmp_path, profile="compact")
    mixed_csv = export_import_results(mixed, [medpc, mat], tmp_path, profile="compact")
    medpc_xlsx = export_import_results(medpc_only, [medpc], tmp_path, "xlsx", profile="compact")
    mixed_xlsx = export_import_results(mixed, [medpc, mat], tmp_path, "xlsx", profile="compact")

    expected = {
        "data.csv": list(DATA_EXPORT_COLUMNS),
        "trials.csv": list(TRIAL_COLUMNS),
        "metadata.csv": list(METADATA_COLUMNS),
    }
    for folder in (medpc_csv, mixed_csv):
        assert {path.name for path in folder.iterdir()} == COMPACT_FILES
        assert {name: _headers(folder / name) for name in expected} == expected
        with (folder / "data.csv").open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        assert rows
        assert all(row["Source file"] for row in rows)

    for folder in (medpc_xlsx, mixed_xlsx):
        book = load_workbook(folder / "results.xlsx", read_only=True, data_only=True)
        assert book.sheetnames == COMPACT_SHEETS
        data_header = list(next(book["Data"].iter_rows(max_row=1, values_only=True)))
        assert data_header == expected["data.csv"]
        assert (
            list(next(book["Trials"].iter_rows(max_row=1, values_only=True)))
            == expected["trials.csv"]
        )
        assert (
            list(next(book["Metadata"].iter_rows(max_row=1, values_only=True)))
            == expected["metadata.csv"]
        )
        book.close()
        manifest = json.loads((folder / "manifest.json").read_text())
        assert manifest["sheets"] == COMPACT_SHEETS
        assert "animal_sheets" not in manifest
        assert "MAT event stores" not in manifest["tables"]

    detailed = export_import_results(mixed, [medpc, mat], tmp_path, profile="detailed")
    assert (detailed / "sessions.csv").exists()
    assert (detailed / "mat_event_stores.csv").exists()
    assert (detailed / "mat_arrays.csv").exists()
    assert not (detailed / "data.csv").exists()
    with (mixed_csv / "trials.csv").open(newline="", encoding="utf-8") as stream:
        compact_trials = list(csv.DictReader(stream))
    with (detailed / "choices.csv").open(newline="", encoding="utf-8") as stream:
        detailed_choices = [
            row for row in csv.DictReader(stream) if row["Source file"] == str(medpc)
        ]
    shared = ("Source file", "ID", "Phase", "Treatment", "Choice", "Outcome")
    assert [tuple(row[name] for name in shared) for row in compact_trials] == [
        tuple(row[name] for name in shared) for row in detailed_choices
    ]
    assert [row["Trial"] for row in compact_trials] == ["1", "2"]
    assert [row["Choice"] for row in detailed_choices] == ["1", "0"]
    assert [row["Outcome"] for row in detailed_choices] == ["1", "0"]
    assert "correct" not in detailed_choices[0]
    assert "rewarded" not in detailed_choices[0]
    with (detailed / "phase_metrics.csv").open(newline="", encoding="utf-8") as stream:
        phase_headers = next(csv.reader(stream))
    assert "whole_session_medpc_trials_per_minute" not in phase_headers
    with (detailed / "sessions.csv").open(newline="", encoding="utf-8") as stream:
        session_headers = next(csv.reader(stream))
    assert "Trials/min" in session_headers
    assert "prl.medpc_trials_per_minute" not in session_headers


def test_compact_export_includes_animal_analysis_only_when_opted_in(tmp_path, phase_input):
    from trial_cruncher.analysis_plan import AnalysisPlan

    a = phase_input((1, 1, 1, 7), name="a.txt")
    b = phase_input((1, 7, 7, 7), name="b.txt")
    assignments = {
        a: AnalysisMetadata("Vehicle", included=True),
        b: AnalysisMetadata("Drug", included=True),
    }
    results = {
        a: import_medpc_file(a, "Reversal", assignments[a]),
        b: import_medpc_file(b, "Reversal", assignments[b]),
    }
    plan = AnalysisPlan("within-subjects", ("Vehicle", "Drug"), ("Reversal",))

    # Default compact export remains strictly Data/Trials/Metadata even when a plan is present.
    default_csv = export_import_results(
        results,
        [a, b],
        tmp_path,
        "csv",
        assignments=assignments,
        analysis_plan=plan,
        profile="compact",
    )
    assert {p.name for p in default_csv.iterdir()} == COMPACT_FILES
    default_manifest = json.loads((default_csv / "manifest.json").read_text())
    assert default_manifest["aggregation"]["tables"] == []

    default_xlsx = export_import_results(
        results,
        [a, b],
        tmp_path,
        "xlsx",
        assignments=assignments,
        analysis_plan=plan,
        profile="compact",
    )
    book = load_workbook(default_xlsx / "results.xlsx", read_only=True, data_only=True)
    assert book.sheetnames == COMPACT_SHEETS
    book.close()
    assert json.loads((default_xlsx / "manifest.json").read_text())["aggregation"]["tables"] == []

    # Compact CSV keeps all four analysis tables.
    opted_csv = export_import_results(
        results,
        [a, b],
        tmp_path,
        "csv",
        assignments=assignments,
        analysis_plan=plan,
        profile="compact",
        include_analysis=True,
    )
    analysis_files = {
        "pooled_metrics.csv",
        "condition_comparison.csv",
        "animal_metrics.csv",
        "analysis_audit.csv",
    }
    assert {p.name for p in opted_csv.iterdir()} == COMPACT_FILES | analysis_files
    opted_csv_manifest = json.loads((opted_csv / "manifest.json").read_text())
    assert set(opted_csv_manifest["aggregation"]["tables"]) == analysis_files

    opted_xlsx = export_import_results(
        results,
        [a, b],
        tmp_path,
        "xlsx",
        assignments=assignments,
        analysis_plan=plan,
        profile="compact",
        include_analysis=True,
    )
    book = load_workbook(opted_xlsx / "results.xlsx", read_only=True, data_only=True)
    expected_sheets = [*COMPACT_SHEETS, "Animal Comparison"]
    assert book.sheetnames == expected_sheets
    header, *rows = book["Animal Comparison"].values
    with (opted_csv / "condition_comparison.csv").open(newline="") as stream:
        assert list(header) == next(csv.reader(stream))
    accuracy = next(
        row for row in rows if row[header.index("metric")] == "prl.phase.proportion_correct"
    )
    assert accuracy[header.index("ID")] == "0007"
    assert accuracy[header.index('["Vehicle", "Reversal"]')] == 0.75
    assert accuracy[header.index('["Drug", "Reversal"]')] == 0.25
    book.close()
    opted_xlsx_manifest = json.loads((opted_xlsx / "manifest.json").read_text())
    assert opted_xlsx_manifest["sheets"] == expected_sheets
    assert opted_xlsx_manifest["aggregation"]["tables"] == ["Animal Comparison"]
    assert set(opted_xlsx_manifest["tables"]) == set(expected_sheets)
    assert opted_xlsx_manifest["tables"]["Animal Comparison"] == {
        "columns": list(header),
        "rows": len(rows),
    }
    assert opted_xlsx_manifest["configuration"]["row_levels"] == ["recording", "choice", "animal"]
