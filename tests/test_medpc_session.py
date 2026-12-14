"""Synthetic Med-PC counters for FR, EXT, and PR stay display-only."""

import csv
import json
import subprocess
import sys
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from trial_cruncher.aggregation import AnalysisPlan, build_analysis
from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.exporters import export_import_results
from trial_cruncher.matlab import MatRecording
from trial_cruncher.medpc import MedPCReader
from trial_cruncher.medpc_session import (
    detect_protocol,
    display_cards,
    interpret_display,
    parse_session_date,
)
from trial_cruncher.models import Session
from trial_cruncher.processing import ImportResult, import_medpc_file
from trial_cruncher.source_tracking import SourcesChangedError


@pytest.fixture
def examples(tmp_path):
    """Small invented sessions with known totals, one subject across three dates."""
    files = {
        "fr": (
            "T01",
            "01/03/26",
            "Acquisition nosepoke pellet",
            "A: 1\nB: 20\nC: 10\nP: 0\nD: 0\nE:\n  0: 4 2 1 2 0 1 4 17",
        ),
        "ext": ("T01", "01/02/26", "Extinction nosepoke pellet", "D: 0\nE:\n  0: 9 2 16"),
        "pr": (
            "T01",
            "01/01/26",
            "PR nosepoke pellet",
            "A: 6\nB: 40\nD: 99.40\nK: 3\nP: 2\nE:\n  0: 8 1 3 1 0 1 3 41\nL:\n  0: 1 2 3 6",
        ),
        "other": (
            "T02",
            "01/03/26",
            "Acq lever infusion",
            "A: 1\nB: 4\nC: 10\nP: 0\nD: 0\nE:\n  0: 3 0 0 0 0 0 4 0",
        ),
    }
    result = {}
    for name, (subject, date, program, counters) in files.items():
        path = tmp_path / f"{name}.txt"
        path.write_text(
            f"File: synthetic\nStart Date: {date}\nSubject: {subject}\n"
            f"MSN: Synthetic {program}\n{counters}\n"
        )
        result[name] = path
    return result


def _values(info):
    return {counter.variable: counter.value for counter in info.counters}


def _labels(info):
    return {counter.variable: counter.label for counter in info.counters}


def _read(path):
    return interpret_display(MedPCReader().read(path))


def _write_counts(tmp_path, msn, e_values, **scalars):
    lines = ["File: synthetic", "Start Date: 12/01/26", "Subject: 1", f"MSN: {msn}"]
    lines += [f"{name}: {value}" for name, value in scalars.items()]
    lines.append("E:")
    lines.append("  0: " + " ".join(str(value) for value in e_values))
    path = tmp_path / "counts.txt"
    path.write_text("\n".join(lines) + "\n")
    return path


@pytest.mark.parametrize(
    ("program", "protocol", "response", "reward"),
    [
        ("Acq_Lever_Pellet", "FR", "lever", "pellet"),
        ("Acquisition nosepoke", "FR", "nosepoke", None),
        ("Acquisition nosepoke pellet", "FR", "nosepoke", "pellet"),
        ("Extinction nosepoke", "EXT", "nosepoke", None),
        ("Extinction nosepoke pellet", "EXT", "nosepoke", "pellet"),
        ("PR lever pellet", "PR", "lever", "pellet"),
        ("PR nose poke", "PR", "nosepoke", None),
        ("PR nosepoke pellet", "PR", "nosepoke", "pellet"),
    ],
)
def test_session_program_traits(examples, program, protocol, response, reward):
    raw = MedPCReader().read(examples[protocol.lower()])
    raw["headers"]["MSN"] = "Synthetic " + program
    info = interpret_display(raw)
    assert (info.protocol, info.response, info.reward) == (protocol, response, reward)
    assert info.subject_id == "T01"
    assert info.record()["display_only"] is True


def test_fr_and_pr_spot_checks_include_labels_and_totals(examples):
    fr = _read(examples["fr"])
    values, labels = _values(fr), _labels(fr)
    assert labels["E(0)"] == "Active, ratio phase"
    assert values["E(0)"] == values["E(6)"] == "4"
    assert values["E(0)+E(1)+E(2)"] == "7"
    assert values["E(3)+E(4)+E(5)"] == "3"
    assert values["A"] == "1"
    assert values["B"] == "20"
    assert values["D"] == "0"
    assert fr.reward_press_check == "match"
    assert not fr.warnings

    ext = _read(examples["ext"])
    assert _labels(ext)["E(0)"] == "Active presses"
    assert _labels(ext)["E(2)"] == "Seconds since last active press"
    assert _values(ext) == {"E(0)": "9", "E(1)": "2", "E(2)": "16", "D": "0"}

    pr = _read(examples["pr"])
    values, labels = _values(pr), _labels(pr)
    assert labels["A"] == "Breakpoint (current ratio)"
    assert values["A"] == "6"
    assert values["E(0)"] == "8"
    assert values["E(6)"] == "3"
    assert values["E(7)"] == "41"
    assert values["B"] == "40"
    assert values["P"] == "2"
    assert values["D"] == "99.4"
    assert values["K"] == "3"
    assert values["E(0)+E(1)+E(2)"] == "12"
    assert values["L"] == "1, 2, 3, 6"
    assert labels["E(0)"] == "Active, ratio phase"


def test_known_fr_off_by_one_is_not_a_warning_and_larger_gaps_are(tmp_path):
    off_by_one = _write_counts(
        tmp_path, "FP cocaine Acquisition nosepoke", [99, 0, 0, 0, 0, 0, 100, 0], A=1
    )
    info = _read(off_by_one)
    assert _values(info)["E(0)"] == "99"
    assert _values(info)["E(6)"] == "100"
    assert info.reward_press_check == "known_off_by_one"
    assert not any("disagree" in warning for warning in info.warnings)

    disagree = _write_counts(
        tmp_path, "FP cocaine Acquisition nosepoke", [97, 0, 0, 0, 0, 0, 100, 0], A=1
    )
    flagged = interpret_display(MedPCReader().read(disagree))
    assert flagged.reward_press_check == "disagree"
    assert any("disagree" in warning for warning in flagged.warnings)

    higher_ratio = _write_counts(
        tmp_path,
        "FP cocaine Acquisition nosepoke",
        [10, 0, 0, 0, 0, 0, 2, 0],
        A=5,
        B=100,
        C=10,
        P=0,
        D=0,
    )
    higher = interpret_display(MedPCReader().read(higher_ratio))
    assert higher.reward_press_check == "not_checked"
    assert not higher.warnings


def test_unknown_and_prl_names_are_not_given_these_counters(write_export, tmp_path):
    assert detect_protocol("PRL_BO") is None
    assert detect_protocol("PRL_OPTO") is None
    assert detect_protocol("PRL_OPTO_CORSTIM") is None
    assert detect_protocol("Acquisition PR lever") is None
    assert detect_protocol("PRL_Acquisition") is None
    assert detect_protocol("UNCONFIRMED") is None
    assert detect_protocol("FP cocaine Acquisition nosepoke infusion") == "FR"
    raw = MedPCReader().read(write_export())
    assert interpret_display(raw) is None
    prl = import_medpc_file(write_export())
    assert prl.session is not None and prl.summary is not None and prl.medpc_display is None

    ambiguous = _write_counts(tmp_path, "Acquisition PR lever", [1, 0, 0, 0, 0, 0, 1, 0], A=1)
    result = import_medpc_file(ambiguous)
    assert result.medpc_display is None
    assert result.session is None
    assert "Unsupported PRL program" in result.error


def test_import_does_not_calculate_metrics_from_the_counters(examples):
    path = examples["fr"]
    info = _read(path)
    result = import_medpc_file(path, "Reversal")
    assert result.error is None
    assert result.session is None
    assert result.summary is None
    assert result.phase_summary is None
    assert result.medpc_display == info
    assert result.medpc_display.counters


def test_counters_do_not_change_metrics_or_the_compact_export(write_export, tmp_path, examples):
    prl_path = write_export()
    fr_path = examples["fr"]
    annotation = AnalysisMetadata("Vehicle", True)
    alone = import_medpc_file(prl_path, "Reversal", annotation)
    prl = import_medpc_file(prl_path, "Reversal", annotation)
    fr = import_medpc_file(fr_path, "Reversal", annotation)
    assert [metric.value for metric in prl.summary.metrics] == [
        metric.value for metric in alone.summary.metrics
    ]
    results = {prl_path: prl, fr_path: fr}
    paths = [prl_path, fr_path]
    plan = AnalysisPlan("between-subjects", ("Vehicle",), ("Reversal",))
    pooled_alone = build_analysis(plan, {prl_path: alone}, [prl_path])
    pooled_both = build_analysis(plan, results, paths)
    assert pooled_alone["pooled_metrics.csv"].to_dict("records") == (
        pooled_both["pooled_metrics.csv"].to_dict("records")
    )
    audit = pooled_both["analysis_audit.csv"].to_dict("records")
    fr_audit = next(row for row in audit if str(row["Source file"]).endswith(fr_path.name))
    assert fr_audit["import_status"] == "display_only"
    assert "display-only" in fr_audit["disposition"]
    assert fr_audit["disposition"] != "candidate"

    compact = export_import_results(results, paths, tmp_path, "csv", profile="compact")
    compact_text = "\n".join(path.read_text() for path in compact.iterdir())
    assert "Active, ratio phase" not in compact_text
    assert "E(0)" not in compact_text
    data_rows = list(csv.DictReader((compact / "data.csv").open()))
    assert len(data_rows) == 1
    assert fr_path.name not in data_rows[0]["Source file"]
    metadata = list(csv.DictReader((compact / "metadata.csv").open()))
    fr_meta = next(row for row in metadata if fr_path.name in row["Source file"])
    assert fr_meta["Status"] == "display_only"
    assert fr_meta["Data row"] in ("", None)

    detailed = export_import_results(
        results, paths, tmp_path, "csv", profile="detailed", folder_name="detailed-counters"
    )
    info_rows = list(csv.DictReader((detailed / "medpc_session_info.csv").open()))
    ratio = next(row for row in info_rows if row["Variable"] == "E(0)")
    assert ratio["Label"] == "Active, ratio phase"
    assert ratio["Value"] == "4"
    assert "compact export" in ratio["Role"]
    sessions = (detailed / "sessions.csv").read_text()
    assert "Active, ratio phase" not in sessions
    assert fr_path.name not in sessions

    workbook_dir = export_import_results(
        results, paths, tmp_path, "xlsx", profile="detailed", folder_name="detailed-workbook"
    )
    book = load_workbook(workbook_dir / "results.xlsx", read_only=True)
    assert "Med-PC session info" in book.sheetnames
    book.close()
    compact_book_dir = export_import_results(
        results, paths, tmp_path, "xlsx", profile="compact", folder_name="compact-workbook"
    )
    compact_book = load_workbook(compact_book_dir / "results.xlsx", read_only=True)
    assert "Med-PC session info" not in compact_book.sheetnames
    compact_book.close()


def test_inspect_prints_counters_and_leaves_prl_inspection_unchanged(
    write_export, tmp_path, examples
):
    fr = examples["fr"]

    def invoke(path):
        return subprocess.run(
            [sys.executable, "-m", "trial_cruncher", "--inspect-medpc", str(path)],
            text=True,
            capture_output=True,
            check=False,
        )

    inspected = invoke(fr)
    assert inspected.returncode == 0
    payload = json.loads(inspected.stdout)
    assert payload["protocol"] == "FR"
    assert payload["display_only"] is True
    assert {"variable": "E(0)", "label": "Active, ratio phase", "value": "4"} in payload["counters"]
    prl = invoke(write_export())
    assert prl.returncode == 0
    prl_payload = json.loads(prl.stdout)
    assert "choices" in prl_payload
    assert "display_only" not in prl_payload
    unknown = _write_counts(tmp_path, "UNCONFIRMED", [1], A=1)
    failed = invoke(unknown)
    assert failed.returncode == 1
    assert "Unsupported PRL program" in failed.stderr
    assert "Traceback" not in failed.stderr


def test_pairing_uses_subject_and_date_and_keeps_unpaired_files(tmp_path, examples):
    assert parse_session_date("01/03/26") == parse_session_date("2026-Jan-03")
    assert parse_session_date("12/04/26") == parse_session_date("2026-12-04")
    assert parse_session_date("not a date") is None
    fr = examples["fr"]
    ext = examples["ext"]
    other = examples["other"]
    fr_result, ext_result, other_result = (
        import_medpc_file(fr),
        import_medpc_file(ext),
        import_medpc_file(other),
    )
    mat_path = tmp_path / "T01_block.mat"
    other_mat = tmp_path / "T02_block.mat"
    mat = ImportResult(
        mat_path,
        session=Session(
            source_file=mat_path,
            subject_id="T01",
            metadata={"format": "tdt_mat", "mat_task": "prl"},
        ),
        mat_recording=MatRecording(mat_path, "abc", "block", "2026-Jan-03", None, {}),
    )
    missed = ImportResult(
        other_mat,
        session=Session(
            source_file=other_mat,
            subject_id="T01",
            metadata={"format": "tdt_mat"},
        ),
        mat_recording=MatRecording(other_mat, "def", "block", "2026-Jan-15", None, {}),
    )
    results = {
        fr: fr_result,
        ext: ext_result,
        other: other_result,
        mat_path: mat,
        other_mat: missed,
    }
    cards = display_cards(results, mat_path)
    assert [card["date"] for card in cards] == ["01/02/26", "01/03/26"]
    paired = next(card for card in cards if card["date"] == "01/03/26")
    assert paired["highlight"] is True
    assert paired["paired_with"] == ["T01_block.mat"]
    assert next(card for card in cards if card["date"] == "01/02/26")["paired_with"] == []
    unpaired = display_cards(results, other)
    assert len(unpaired) == 1
    assert unpaired[0]["subject"] == "T02"
    assert unpaired[0]["paired_with"] == []
    assert display_cards(results, other_mat)[0]["highlight"] is False


def test_review_panel_shows_display_counters_without_metric_rows(app, examples):
    from trial_cruncher.gui.web_data import detail_section
    from trial_cruncher.gui.window import MainWindow

    path = examples["pr"]
    result = import_medpc_file(path)
    window = MainWindow()
    try:
        window.import_results[path] = result
        window.overview.set_files((path,), {path: result})
        window.review_path(path)
        assert window.overview.model.row(0).quality == "Display only"
        assert window.phase_overview.model.row(0).status == "Display only"
        details = window.review.details.toPlainText()
        assert "Breakpoint (current ratio) (A): 6" in details
        assert "Active, ratio phase (E(0)): 8" in details
        assert "Rewards (E(6)): 3" in details
        assert "Seconds since last reward (E(7)): 41" in details
        assert "Max seconds without reward (B): 40" in details
        assert window.review.metric_table.rowCount() == 0
        section = detail_section(window, "Med-PC session info")
        assert section["source_format"] == "medpc_display"
        card = section["medpc_cards"][0]
        assert card["protocol"] == "PR"
        assert card["response"] == "nosepoke"
        assert card["reward"] == "pellet"
        assert {"label": "Breakpoint (current ratio)", "variable": "A", "value": "6"} in card[
            "rows"
        ]
    finally:
        window.close()


def test_reader_warnings_remain_on_a_complete_display_session(tmp_path, capsys):
    path = _write_counts(
        tmp_path,
        "FP cocaine Acquisition nosepoke pellet",
        [1, 0, 0, 0, 0, 0, 1, 0],
        A=1,
        B=100,
        C=10,
        P=0,
        D=0,
    )
    path.write_text(path.read_text() + "Q:\n  0: 1\n  5: 2\n")
    raw = MedPCReader().read(path)
    info = interpret_display(raw)
    assert any("not contiguous" in warning for warning in raw["warnings"])
    assert all(warning in info.warnings for warning in raw["warnings"])
    assert _values(info)["E(0)"] == "1"
    assert _values(info)["E(6)"] == "1"

    from trial_cruncher.cli import main

    assert main(["--inspect-medpc", str(path)]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert any("not contiguous" in warning for warning in payload["warnings"])


def test_missing_counter_is_unavailable_and_does_not_crash(tmp_path):
    path = _write_counts(tmp_path, "FP cocaine Extinction nosepoke pellet", [4], D=Decimal("3"))
    info = interpret_display(MedPCReader().read(path))
    assert _values(info)["E(0)"] == "4"
    assert _values(info)["E(1)"] is None
    assert any("E(1)" in warning for warning in info.warnings)
    result = import_medpc_file(path)
    assert result.error is None
    assert result.summary is None


def test_display_only_batch_filters_and_exports(app, tmp_path, examples):
    from trial_cruncher.gui.web_bridge import WebBridge
    from trial_cruncher.gui.window import MainWindow

    incomplete = _write_counts(tmp_path, "Synthetic Extinction lever", [0, 1], D=0)
    window = MainWindow()
    bridge = WebBridge(window)
    try:
        paths = (incomplete, examples["ext"])
        window.selected_files.update(paths)
        window.import_results = {path: import_medpc_file(path) for path in paths}
        window.overview.set_files(paths, window.import_results)
        window._import_finished(False)
        for status in ("Warnings", "Needs attention"):
            window.overview.quality.setCurrentText(status)
            window.phase_overview.status_filter.setCurrentText(status)
            for view in (window.overview, window.phase_overview):
                assert view.proxy.rowCount() == 1
                assert view.proxy.index(0, 0).data() == incomplete.name
        enabled = json.loads(bridge.state())["enabled"]
        assert enabled["export_detailed_csv"] and enabled["export_detailed_excel"]
        assert not enabled["export_csv"] and not enabled["export_excel"]
        assert "Detailed exports" in window.export_status.text()
    finally:
        window.close()


def test_display_only_export_tracks_selected_path_and_rechecks_source(tmp_path, examples):
    source = examples["fr"]
    alias = tmp_path / "alias.txt"
    try:
        alias.symlink_to(source)
    except OSError:
        pytest.skip("Symlinks unavailable on this filesystem")
    results = {alias: import_medpc_file(alias)}
    folder = export_import_results(results, [alias], tmp_path, profile="detailed")
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["inputs"][0]["source_file"] == str(alias)
    with (folder / "medpc_session_info.csv").open(newline="", encoding="utf-8") as stream:
        assert {row["Source file"] for row in csv.DictReader(stream)} == {str(alias)}
    alias.unlink()
    alias.symlink_to(examples["pr"])
    with pytest.raises(SourcesChangedError):
        export_import_results(results, [alias], tmp_path, profile="detailed")
