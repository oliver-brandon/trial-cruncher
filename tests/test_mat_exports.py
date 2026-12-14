"""Synthetic standalone MATLAB export and stale-source checks."""

import csv
import json
from dataclasses import replace
from pathlib import Path

import pytest
from openpyxl import load_workbook
from scipy.io import savemat

from trial_cruncher.aggregation import AnalysisPlan, build_analysis
from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.exporters import export_import_results
from trial_cruncher.processing import import_medpc_file, import_recording
from trial_cruncher.source_tracking import SourcesChangedError, source_sha256


@pytest.fixture
def recording(tmp_path):
    path = tmp_path / "synthetic.mat"
    savemat(
        path,
        {
            "data": {
                "info": {"blockname": "synthetic block", "date": "2026-01-01"},
                "epocs": {"CL1_": {"onset": [1.0, 3.0], "offset": [1.1, 3.1]}},
            }
        },
    )
    result = import_recording(path, "Reversal", AnalysisMetadata("Vehicle", True))
    assert result.error is None
    return path, result


@pytest.mark.parametrize("profile", ["compact", "detailed"])
@pytest.mark.parametrize("export_format", ["csv", "xlsx"])
def test_mat_inventory_and_provenance(recording, tmp_path, profile, export_format):
    path, result = recording
    folder = export_import_results({path: result}, [path], tmp_path, export_format, profile=profile)
    manifest = json.loads((folder / "manifest.json").read_text())
    item = manifest["inputs"][0]
    assert item["source_file"] == str(path)
    assert item["source_sha256"] == source_sha256(path)
    assert item["mat_recording"]["block_name"] == "synthetic block"
    if export_format == "csv":
        if profile == "compact":
            assert not (folder / "mat_event_stores.csv").exists()
            with (folder / "trials.csv").open(newline="", encoding="utf-8") as stream:
                assert list(csv.DictReader(stream)) == []
        else:
            with (folder / "mat_event_stores.csv").open(newline="", encoding="utf-8") as stream:
                row = next(csv.DictReader(stream))
            assert (row["Event store"], row["Onsets"], row["Offsets"]) == ("CL1_", "2", "2")
            with (folder / "mat_arrays.csv").open(newline="", encoding="utf-8") as stream:
                arrays = list(csv.DictReader(stream))
            onsets = [row["value"] for row in arrays if row["field"] == "onset"]
            assert onsets == ["1.0", "3.0"]
    else:
        workbook = load_workbook(folder / "results.xlsx", read_only=True, data_only=True)
        if profile == "compact":
            assert workbook.sheetnames == ["Data", "Trials", "Metadata"]
            assert "animal_sheets" not in manifest
        else:
            rows = workbook["MAT event stores"].iter_rows(values_only=True)
            header, row = next(rows), next(rows)
            assert row[header.index("Event store")] == "CL1_"
            assert row[header.index("Onsets")] == 2
            arrays = list(workbook["MAT arrays"].iter_rows(values_only=True))
            fields = arrays[0]
            onsets = [
                row[fields.index("value")]
                for row in arrays[1:]
                if row[fields.index("field")] == "onset"
            ]
            assert onsets == [1.0, 3.0]
            quality = list(workbook["Quality"].iter_rows(values_only=True))
            headers = quality[0]
            capability = next(
                row
                for row in quality[1:]
                if row[headers.index("record_type")] == "format_capability"
            )
            assert capability[headers.index("metric_status")] == "unavailable"
        workbook.close()


@pytest.mark.parametrize("export_format", ["csv", "xlsx"])
def test_mat_and_medpc_export_together(recording, phase_input, tmp_path, export_format):
    path, result = recording
    medpc = phase_input((1, 7))
    medpc_result = import_medpc_file(medpc, "Reversal")
    folder = export_import_results(
        {path: result, medpc: medpc_result}, [path, medpc], tmp_path, export_format
    )
    if export_format == "xlsx":
        workbook = load_workbook(folder / "results.xlsx", read_only=True, data_only=True)
        assert workbook["Sessions"].max_row == 3
        assert workbook["Choices"].max_row == 3
        assert workbook["MAT event stores"].max_row == 2
        workbook.close()
        return
    with (folder / "sessions.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 2
    mat = next(row for row in rows if row["Source file"] == str(path))
    assert mat["source_sha256"] == source_sha256(path)
    assert mat["ID"] == ""
    with (folder / "choices.csv").open(newline="", encoding="utf-8") as stream:
        assert len(list(csv.DictReader(stream))) == 2


def test_partial_mat_warnings_export_and_resolved_paths_round_trip(tmp_path, monkeypatch):
    path = tmp_path / "partial.mat"
    savemat(
        path,
        {
            "data": {
                "info": {"blockname": "kept", "date": 3.5},
                "epocs": {"bad": {"note": [1]}, "good": {"onset": [2.0, 4.0]}},
            }
        },
    )
    result = import_recording(path)
    assert result.error is None
    assert result.session.warnings
    detailed = export_import_results({path: result}, [path], tmp_path, profile="detailed")
    manifest = json.loads((detailed / "manifest.json").read_text())
    assert list(manifest["inputs"][0]["warnings"]) == list(result.session.warnings)
    assert manifest["inputs"][0]["mat_recording"]["warnings"] == list(result.session.warnings)
    with (detailed / "sessions.csv").open(newline="", encoding="utf-8") as stream:
        session_row = next(csv.DictReader(stream))
    assert json.loads(session_row["warnings_json"]) == list(result.session.warnings)
    with (detailed / "mat_event_stores.csv").open(newline="", encoding="utf-8") as stream:
        stores = [row["Event store"] for row in csv.DictReader(stream)]
    assert stores == ["good"]
    compact = export_import_results({path: result}, [path], tmp_path, profile="compact")
    with (compact / "metadata.csv").open(newline="", encoding="utf-8") as stream:
        metadata = next(csv.DictReader(stream))
    assert "data.epocs.bad" in metadata["Warnings"]
    assert "data.info.date" in metadata["Warnings"]

    def assert_shared_source(folder, expected: str, *, detailed: bool) -> None:
        exported = json.loads((folder / "manifest.json").read_text())
        assert exported["inputs"][0]["source_file"] == expected
        assert exported["inputs"][0]["mat_recording"]["source_file"] == expected
        names = (
            ["sessions.csv", "mat_arrays.csv", "mat_event_stores.csv"]
            if detailed
            else ["data.csv", "metadata.csv"]
        )
        for name in names:
            with (folder / name).open(newline="", encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            assert rows
            assert {row["Source file"] for row in rows} == {expected}

    link = tmp_path / "link.mat"
    link.symlink_to(path)
    linked = import_recording(link)
    expected = str(path.resolve())
    assert linked.mat_recording.source_file == path.resolve()
    linked_folder = export_import_results({link: linked}, [link], tmp_path)
    assert_shared_source(linked_folder, expected, detailed=True)
    compact_link = export_import_results({link: linked}, [link], tmp_path, profile="compact")
    assert_shared_source(compact_link, expected, detailed=False)

    nested = tmp_path / "nested"
    nested.mkdir()
    monkeypatch.chdir(nested)
    via = Path("..") / path.name
    aliased = import_recording(via)
    assert aliased.mat_recording.source_file == path.resolve()
    aliased_folder = export_import_results({via: aliased}, [via], tmp_path)
    assert_shared_source(aliased_folder, expected, detailed=True)
    assert "Selected MAT source differs" not in json.dumps(
        json.loads((aliased_folder / "manifest.json").read_text())
    )


def test_imported_synthetic_mat_exports_event_store(tmp_path):
    path = tmp_path / "synthetic.mat"
    savemat(path, {"data": {"epocs": {"St1_": {"onset": [2.0, 4.0]}}}})
    result = import_recording(path, "Reversal")
    assert result.error is None
    detailed = export_import_results({path: result}, [path], tmp_path, profile="detailed")
    with (detailed / "mat_event_stores.csv").open(newline="", encoding="utf-8") as stream:
        row = next(csv.DictReader(stream))
    assert (row["Event store"], row["Onsets"]) == ("St1_", "2")
    compact = export_import_results({path: result}, [path], tmp_path, profile="compact")
    assert not (compact / "mat_event_stores.csv").exists()


def test_mixed_compact_workbook_has_only_medpc_choice_sheet(recording, phase_input, tmp_path):
    path, result = recording
    medpc = phase_input((1, 7))
    folder = export_import_results(
        {path: result, medpc: import_medpc_file(medpc, "Reversal")},
        [path, medpc],
        tmp_path,
        "xlsx",
        profile="compact",
    )
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["sheets"] == ["Data", "Trials", "Metadata"]
    assert "animal_sheets" not in manifest
    workbook = load_workbook(folder / "results.xlsx", read_only=True, data_only=True)
    assert workbook["Data"].max_row == 3
    assert workbook["Trials"].max_row == 3
    assert "MAT event stores" not in workbook.sheetnames
    workbook.close()


@pytest.mark.parametrize("export_format", ["csv", "xlsx"])
def test_unassigned_mat_compact_data_keeps_source_and_metadata_location(
    recording, tmp_path, export_format
):
    path, result = recording
    session = replace(result.session, metadata={**result.session.metadata, "phase": None})
    result = replace(result, session=session, analysis_metadata=AnalysisMetadata())
    folder = export_import_results(
        {path: result}, [path], tmp_path, export_format, profile="compact"
    )
    manifest = json.loads((folder / "manifest.json").read_text())
    if export_format == "csv":
        with (folder / "data.csv").open(newline="", encoding="utf-8") as stream:
            (data,) = list(csv.DictReader(stream))
        with (folder / "metadata.csv").open(newline="", encoding="utf-8") as stream:
            (metadata,) = list(csv.DictReader(stream))
        assert metadata["Data row"] == "2"
        assert data["Source file"] == str(path)
        assert all(value == "" for key, value in data.items() if key != "Source file")
        assert manifest["tables"]["data.csv"]["columns"][-1] == "Source file"
    else:
        workbook = load_workbook(folder / "results.xlsx", read_only=True, data_only=True)
        data = list(workbook["Data"].values)
        assert len(data) == 2
        assert data[0][-1] == "Source file" and data[1][-1] == str(path)
        assert all(value is None for value in data[1][:-1])
        metadata = list(workbook["Metadata"].values)
        assert metadata[1][metadata[0].index("Data row")] == 2
        assert "Choices location" not in metadata[0]
        assert "animal_sheets" not in manifest
        assert manifest["tables"]["Data"]["columns"][-1] == "Source file"
        workbook.close()


def test_mixed_compact_data_includes_sources_for_all_recordings(recording, phase_input, tmp_path):
    path, result = recording
    medpc = phase_input((1, 7))
    results = {path: result, medpc: import_medpc_file(medpc, "Reversal")}
    csv_folder = export_import_results(results, list(results), tmp_path, profile="compact")
    xlsx_folder = export_import_results(results, list(results), tmp_path, "xlsx", profile="compact")
    with (csv_folder / "data.csv").open(newline="", encoding="utf-8") as stream:
        csv_rows = list(csv.DictReader(stream))
    workbook = load_workbook(xlsx_folder / "results.xlsx", read_only=True, data_only=True)
    sheet_rows = list(workbook["Data"].values)
    column = sheet_rows[0].index("Source file")
    assert [row["Source file"] for row in csv_rows] == [row[column] for row in sheet_rows[1:]]
    assert {row["Source file"] for row in csv_rows} == {str(path), str(medpc)}
    metadata_rows = list(workbook["Metadata"].values)
    metadata_columns = metadata_rows[0]
    for metadata in metadata_rows[1:3]:
        row_number = metadata[metadata_columns.index("Data row")]
        source = metadata[metadata_columns.index("Source file")]
        assert sheet_rows[row_number - 1][column] == source
    workbook.close()


@pytest.mark.parametrize("profile", ["compact", "detailed"])
@pytest.mark.parametrize("export_format", ["csv", "xlsx"])
def test_relative_mat_path_is_consistent_across_exports(
    recording, tmp_path, monkeypatch, profile, export_format
):
    source, _ = recording
    monkeypatch.chdir(tmp_path)
    relative = source.relative_to(tmp_path)
    result = import_recording(relative)
    folder = export_import_results(
        {relative: result}, [relative], tmp_path, export_format, profile=profile
    )
    expected = str(source)
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["inputs"][0]["source_file"] == expected
    assert manifest["inputs"][0]["mat_recording"]["source_file"] == expected
    if export_format == "csv":
        names = (
            ["metadata.csv", "data.csv"]
            if profile == "compact"
            else ["sessions.csv", "mat_arrays.csv", "mat_event_stores.csv"]
        )
        for name in names:
            with (folder / name).open(newline="", encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            assert rows
            assert all(row["Source file"] == expected for row in rows)
    else:
        workbook = load_workbook(folder / "results.xlsx", read_only=True, data_only=True)
        sheets = (
            ["Metadata", "Data"]
            if profile == "compact"
            else ["Sessions", "MAT arrays", "MAT event stores"]
        )
        for name in sheets:
            rows = list(workbook[name].iter_rows(values_only=True))
            assert rows[1][rows[0].index("Source file")] == expected
        workbook.close()


def test_retargeted_mat_symlink_is_rejected(recording, tmp_path):
    target, _ = recording
    other = tmp_path / "other.mat"
    savemat(other, {"data": {"epocs": {"St1_": {"onset": [8.0]}}}})
    alias = tmp_path / "alias.mat"
    try:
        alias.symlink_to(target)
    except OSError:
        pytest.skip("Creating symlinks is unavailable")
    result = import_recording(alias)
    assert result.error is None
    alias.unlink()
    alias.symlink_to(other)
    with pytest.raises(SourcesChangedError):
        export_import_results({alias: result}, [alias], tmp_path, profile="compact")


def test_changed_mat_blocks_exports_and_analysis(recording, tmp_path):
    path, result = recording
    path.write_bytes(b"changed source")
    with pytest.raises(SourcesChangedError):
        export_import_results({path: result}, [path], tmp_path, profile="compact")
    plan = AnalysisPlan("within-subjects", ("Vehicle",), ("Reversal",))
    with pytest.raises(SourcesChangedError):
        build_analysis(plan, {path: result}, [path])
    assert not list(tmp_path.glob("*-trial-cruncher-export-*"))


def test_mat_analysis_audit_explains_unavailable(recording):
    path, result = recording
    plan = AnalysisPlan("within-subjects", ("Vehicle",), ("Reversal",))
    tables = build_analysis(plan, {path: result}, [path])
    (audit,) = tables["analysis_audit.csv"].to_dict("records")
    assert audit["source_sha256"] == source_sha256(path)
    assert "Choose PRL, FR, EXT, or PR" in audit["disposition"]
    assert tables["animal_metrics.csv"].empty


def test_mat_change_during_export_cleans_up(recording, tmp_path, monkeypatch):
    from trial_cruncher import exporters

    path, result = recording
    original_export = exporters.CSVExporter.export

    def export_then_change(writer, table, destination):
        output = original_export(writer, table, destination)
        path.write_bytes(b"changed during export")
        return output

    monkeypatch.setattr(exporters.CSVExporter, "export", export_then_change)
    with pytest.raises(SourcesChangedError):
        export_import_results({path: result}, [path], tmp_path, profile="compact")
    assert not list(tmp_path.glob("*-trial-cruncher-export-*"))


def test_mat_alias_assignments_stay_with_selected_recording(recording, tmp_path):
    path, result = recording
    directory = tmp_path / "other"
    directory.mkdir()
    alias = directory / ".." / path.name
    alias_result = import_recording(alias, "Acquisition", AnalysisMetadata("Drug", True))
    results = {alias: alias_result, path: result}

    for profile in ("compact", "detailed"):
        with pytest.raises(ValueError, match="Two selections identify the same recording"):
            export_import_results(results, [alias, path], tmp_path, profile=profile)
    assert not list(tmp_path.glob("*/manifest.json"))

    # An unselected alias in the caller's cache must not supply the annotations.
    folder = export_import_results(results, [path], tmp_path, profile="compact")
    with (folder / "metadata.csv").open(newline="", encoding="utf-8") as stream:
        (row,) = csv.DictReader(stream)
    assert (row["Phase"], row["Treatment"], row["Data row"]) == ("Reversal", "Vehicle", "2")


@pytest.mark.parametrize("profile", ["compact", "detailed"])
@pytest.mark.parametrize("export_format", ["csv", "xlsx"])
def test_mixed_mat_prl_rate_export_has_truthful_provenance(
    phase_input, tmp_path, profile, export_format
):
    from trial_cruncher.prl_metrics import MAT_RATE

    source = tmp_path / "M17_session.mat"
    savemat(
        source,
        {
            "data": {
                "epocs": {
                    "CL1_": {"onset": [10.0, 20.0]},
                    "IL1_": {"onset": [30.0]},
                    "Pe1_": {"onset": [10.0, 20.0]},
                    "St1_": {"onset": [5.0]},
                }
            }
        },
    )
    medpc = phase_input((1, 7))
    mat_result = import_recording(source, "Reversal", mat_task="prl")
    medpc_result = import_medpc_file(medpc, "Reversal")
    folder = export_import_results(
        {source: mat_result, medpc: medpc_result},
        [source, medpc],
        tmp_path,
        export_format,
        profile=profile,
    )
    manifest = json.loads((folder / "manifest.json").read_text())
    declared = {m["name"] for m in manifest["configuration"]["metrics"]}
    assert {MAT_RATE, "prl.medpc_trials_per_minute"} <= declared
    info = manifest["configuration"]["mat_recording"]
    assert info["trials_per_minute"]["name"] == MAT_RATE
    assert "first cue" in info["trials_per_minute"]["formula"]
    assert "user-selected PRL" in info["behavioral_metrics"]
    metric = next(m for m in mat_result.summary.metrics if m.name == MAT_RATE)
    assert metric.value == pytest.approx(6.0)
    assert info["trials_per_minute"]["definition_version"] == metric.definition_version
    if export_format == "csv":
        table = "data.csv" if profile == "compact" else "sessions.csv"
        with (folder / table).open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
    else:
        workbook = load_workbook(folder / "results.xlsx", read_only=True, data_only=True)
        table = workbook["Data" if profile == "compact" else "Sessions"].values
        headers, *values = table
        rows = [dict(zip(headers, row, strict=True)) for row in values]
        workbook.close()
    row = next(r for r in rows if r["Source file"] == str(source.resolve()))
    assert float(row["Trials/min"]) == pytest.approx(6.0)
    if profile == "detailed":
        rate = next(m for m in json.loads(row["metric_results_json"]) if m["name"] == MAT_RATE)
        assert rate["value"] == pytest.approx(6.0)
        assert json.loads(row["metadata_json"])["mat_first_cue_s"] == 5.0
