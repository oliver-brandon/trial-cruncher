"""MATLAB PRL presses use the existing Med-PC choice metrics."""

import csv
import json
from pathlib import Path

import pytest
from qt_helpers import wait_until
from scipy.io import savemat

from trial_cruncher.aggregation import AnalysisPlan, build_analysis
from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.compact_results import DATA_COLUMNS, data_reasons, data_values
from trial_cruncher.exporters import export_import_results
from trial_cruncher.mat_prl import EVENTS_ONLY, PE1_MATCH_WINDOW_S, pe1_window_text
from trial_cruncher.processing import import_medpc_file, import_recording
from trial_cruncher.projects import load_project, save_project


def _write(path: Path, *, correct, incorrect, reward, cue=(0.0,)) -> None:
    savemat(
        path,
        {
            "data": {
                "epocs": {
                    "CL1_": {"onset": list(correct)},
                    "IL1_": {"onset": list(incorrect)},
                    "Pe1_": {"onset": list(reward)},
                    "St1_": {"onset": list(cue)},
                }
            }
        },
    )


def _value(result, column):
    return dict(zip(DATA_COLUMNS, data_values(result), strict=True))[column]


def test_presses_merge_in_time_and_a_late_pe1_still_rewards(tmp_path):
    path = tmp_path / "M17_day2_block.mat"
    _write(path, correct=[1.0, 3.0], incorrect=[2.0], reward=[3.0, 3.0 + 1e-12, 9.0])
    result = import_recording(path, "Reversal", mat_task="prl")
    assert result.error is None
    assert result.session.subject_id == "M17"
    assert result.session.duration_s == 8.0
    outcomes = [
        (event.attributes["correct"], event.attributes["rewarded"])
        for event in result.session.events
    ]
    assert outcomes == [(True, False), (False, False), (True, True)]
    assert any("Pe1 onset 2" in warning for warning in result.session.warnings)
    assert _value(result, "Proportion correct") == pytest.approx(2 / 3)
    assert _value(result, "Trials/min") == pytest.approx(22.5)


def test_pe1_a_few_milliseconds_late_is_rewarded(tmp_path):
    path = tmp_path / "A1_late.mat"
    _write(path, correct=[5.0], incorrect=[], reward=[5.004])
    event = import_recording(path, mat_task="prl").session.events[0]
    assert PE1_MATCH_WINDOW_S == (0.001, 0.1)
    assert event.attributes["rewarded"] is True


def test_pe1_just_outside_the_window_is_an_omission(tmp_path):
    path = tmp_path / "A1_outside.mat"
    _write(path, correct=[5.0], incorrect=[], reward=[5.0 + PE1_MATCH_WINDOW_S[1] + 0.001])
    event = import_recording(path, mat_task="prl").session.events[0]
    assert event.attributes["rewarded"] is False
    # The inclusive end of the window is still a reward.
    edge = tmp_path / "A1_edge.mat"
    _write(edge, correct=[5.0], incorrect=[], reward=[5.0 + PE1_MATCH_WINDOW_S[1]])
    assert import_recording(edge, mat_task="prl").session.events[0].attributes["rewarded"] is True


def test_pe1_slightly_before_the_press_within_tolerance_is_rewarded(tmp_path):
    path = tmp_path / "A1_early.mat"
    _write(path, correct=[5.0], incorrect=[], reward=[5.0 - 0.0005])
    event = import_recording(path, mat_task="prl").session.events[0]
    assert event.attributes["rewarded"] is True
    too_early = tmp_path / "A1_too_early.mat"
    _write(too_early, correct=[5.0], incorrect=[], reward=[5.0 - PE1_MATCH_WINDOW_S[0] - 0.001])
    omitted = import_recording(too_early, mat_task="prl").session.events[0]
    assert omitted.attributes["rewarded"] is False


def test_one_pe1_near_two_presses_matches_the_nearest_later_press(tmp_path):
    path = tmp_path / "B2_close.mat"
    # 60 ms after the first press and 10 ms after the second. Both windows contain it.
    _write(path, correct=[1.0, 1.05], incorrect=[], reward=[1.06])
    events = import_recording(path, "Reversal", mat_task="prl").session.events
    assert [event.attributes["rewarded"] for event in events] == [False, True]


def test_opposite_presses_at_the_same_time_withhold_metrics(tmp_path):
    crossed = tmp_path / "B2_order.mat"
    _write(crossed, correct=[5.0], incorrect=[5.0], reward=[])
    result = import_recording(crossed, "Reversal", mat_task="prl")
    assert "trial order is ambiguous" in data_reasons(result)["Trials/min"]
    assert _value(result, "Trials to criterion") is None


def test_missing_store_warns_and_empty_store_is_not_missing(tmp_path):
    missing = tmp_path / "C3_session.mat"
    savemat(missing, {"data": {"epocs": {"CL1_": {"onset": [1.0]}, "Pe1_": {"onset": [1.0]}}}})
    result = import_recording(missing, "Reversal", mat_task="prl")
    assert any("IL1 is missing" in warning for warning in result.session.warnings)
    assert _value(result, "Proportion correct") is None

    empty = tmp_path / "C3_empty.mat"
    _write(empty, correct=[], incorrect=[1.0, 2.0], reward=[])
    result = import_recording(empty, "Reversal", mat_task="prl")
    assert not any("missing" in warning.lower() for warning in result.session.warnings)
    assert _value(result, "Proportion correct") == 0
    assert [event.attributes["correct"] for event in result.session.events] == [False, False]


def test_subject_filename_and_duration_follow_the_confirmed_mapping(tmp_path):
    plain = tmp_path / "OnlySubject.mat"
    _write(plain, correct=[1.5, 4.25], incorrect=[], reward=[1.5])
    result = import_recording(plain, mat_task="prl")
    assert result.session.subject_id == "OnlySubject"
    assert result.session.duration_s == 9.25

    blank = tmp_path / "_day.mat"
    _write(blank, correct=[1.0], incorrect=[], reward=[1.0])
    result = import_recording(blank, mat_task="prl")
    assert result.session.subject_id is None
    assert any("Subject ID is missing" in warning for warning in result.session.warnings)


def test_three_correct_criterion_matches_medpc(tmp_path, phase_input):
    path = tmp_path / "D4_reversal.mat"
    _write(path, correct=[10.0, 20.0, 30.0], incorrect=[40.0], reward=[10.0, 20.0, 30.0])
    mat = import_recording(path, "Reversal", mat_task="prl")
    medpc = import_medpc_file(phase_input((1, 1, 1, 7), name="medpc.txt"), "Reversal")
    assert _value(mat, "Trials to criterion") == _value(medpc, "Trials to criterion") == 3
    for column in (
        "Proportion correct",
        "Perseverative errors",
        "Regressive errors",
        "Win-stay correct",
        "Lose-shift incorrect",
    ):
        assert _value(mat, column) == _value(medpc, column)
    assert _value(mat, "Trials/min") == pytest.approx(60 * 4 / 45)
    assert mat.phase_summary.diagnostics.criterion_source_index == 2


def test_bare_store_names_are_accepted(tmp_path):
    path = tmp_path / "E5_block.mat"
    savemat(
        path,
        {
            "data": {
                "epocs": {
                    "CL1": {"onset": [1.0]},
                    "IL1": {"onset": []},
                    "Pe1": {"onset": [1.0]},
                }
            }
        },
    )
    result = import_recording(path, mat_task="prl")
    assert result.session.events[0].attributes == {
        "outcome_code": 1,
        "correct": True,
        "rewarded": True,
    }


def test_prl_scoring_requires_explicit_selection(tmp_path):
    path = tmp_path / "F6_either.mat"
    _write(path, correct=[1.0, 2.0, 3.0], incorrect=[], reward=[1.0, 2.0, 3.0])
    unset = import_recording(path, "Reversal")
    assert unset.summary is None and unset.phase_summary is None
    assert unset.session.events == ()
    assert data_reasons(unset)["Proportion correct"] == EVENTS_ONLY
    assert unset.session.metadata["program"] is None
    with pytest.raises(ValueError, match="PRL or unset"):
        import_recording(path, "Reversal", mat_task="fr")


def test_compact_and_detailed_export_fill_shared_columns(tmp_path):
    path = tmp_path / "G7_day1.mat"
    _write(path, correct=[10.0, 20.0, 30.0], incorrect=[40.0], reward=[10.0, 20.0, 30.0])
    result = import_recording(path, "Reversal", mat_task="prl")
    folder = export_import_results({path: result}, [path], tmp_path, profile="compact")
    with (folder / "data.csv").open(newline="") as stream:
        (data,) = list(csv.DictReader(stream))
    assert data["ID"] == "G7"
    assert data["Phase"] == "Reversal"
    assert data["Source file"] == str(path.resolve())
    assert float(data["Proportion correct"]) == pytest.approx(0.75)
    assert data["Trials to criterion"] == "3"
    assert float(data["Trials/min"]) == pytest.approx(60 * 4 / 45)
    with (folder / "trials.csv").open(newline="") as stream:
        trials = list(csv.DictReader(stream))
    assert [(row["Trial"], row["Choice"], row["Outcome"]) for row in trials] == [
        ("1", "1", "1"),
        ("2", "1", "1"),
        ("3", "1", "1"),
        ("4", "0", "0"),
    ]
    with (folder / "metadata.csv").open(newline="") as stream:
        (metadata,) = list(csv.DictReader(stream))
    assert metadata["Program"] == "PRL"
    assert metadata["Format"] == "MATLAB (TDT)"
    assert metadata["ID"] == "G7"
    assert metadata["Pe1 window"] == pe1_window_text()

    detailed = export_import_results({path: result}, [path], tmp_path, profile="detailed")
    with (detailed / "choices.csv").open(newline="") as stream:
        choices = list(csv.DictReader(stream))
    assert [(row["Choice"], row["Outcome"]) for row in choices] == [
        ("1", "1"),
        ("1", "1"),
        ("1", "1"),
        ("0", "0"),
    ]
    with (detailed / "phase_metrics.csv").open(newline="") as stream:
        (phase,) = list(csv.DictReader(stream))
    assert phase["Trials to criterion"] == "3"
    assert "MAT PRL" in phase["omission_count_basis"]
    manifest = json.loads((detailed / "manifest.json").read_text())
    assert manifest["inputs"][0]["mat_task"] == "prl"


def test_included_prl_alias_uses_the_selected_path_for_lookup(tmp_path):
    source = tmp_path / "M9_day.mat"
    _write(source, correct=[1.0, 2.0, 3.0], incorrect=[], reward=[1.0, 2.0, 3.0])
    nested = tmp_path / "nested"
    nested.mkdir()
    alias = nested / ".." / "link.mat"
    try:
        alias.symlink_to(source)
    except OSError:
        pytest.skip("Creating symlinks is unavailable")
    result = import_recording(
        alias, "Reversal", AnalysisMetadata("A", included=True), mat_task="prl"
    )
    tables = build_analysis(
        AnalysisPlan("within-subjects", ("A",), ("Reversal",)), {alias: result}, [alias]
    )
    (audit,) = tables["analysis_audit.csv"].to_dict("records")
    assert audit["disposition"] == "selected"
    assert audit["Source file"] == str(source.resolve())
    assert "_lookup" not in tables["analysis_audit.csv"].columns
    assert set(tables["animal_metrics.csv"]["Source file"]) == {str(source.resolve())}
    assert not tables["animal_metrics.csv"].empty


def test_project_saves_the_selected_matlab_task(tmp_path, phase_input):
    source = phase_input(name="session.txt")
    target = tmp_path / "study.tcproj.json"
    saved = save_project(
        target, [source], {}, {}, extensions=[".txt", ".mat"], recursive=False, mat_task="prl"
    )
    assert saved.project.mat_task == "prl"
    assert load_project(target).project.mat_task == "prl"
    assert json.loads(target.read_text())["schema_version"] == "6"


def test_ui_matlab_scoring_is_opt_in(app, tmp_path):
    path = tmp_path / "H8_block.mat"
    _write(path, correct=[1.0, 2.0, 3.0], incorrect=[], reward=[1.0, 2.0, 3.0])
    from trial_cruncher.gui.window import MainWindow

    window = MainWindow()
    try:
        window.add_paths([str(path)])
        wait_until(app, lambda: window._worker is None)
        assert not window.score_mat_prl.isChecked()
        window.score_mat_prl.click()
        assert window.mat_task == "prl"
        window.phase_assignments[path] = "Acquisition"
        window.import_button.click()
        wait_until(app, lambda: window._import_worker is None)
        result = window.import_results[path]
        assert result.session.subject_id == "H8"
        assert _value(result, "Trials to criterion") == 3
        assert window.overview.model.row(0).quality == "Available"
        window.review_path(path)
        assert "Pe1" in window.review.details.toPlainText()
        assert window.review.metric_table.item(6, 0).text() == "Trials/min (MATLAB cue-based)"
        assert window.overview.model.row(0).value(13) == _value(result, "Trials/min")

        window.score_mat_prl.click()
        assert window.mat_task is None
        window.import_button.click()
        wait_until(app, lambda: window._import_worker is None)
        result = window.import_results[path]
        assert result.summary is None
        assert data_reasons(result)["Proportion correct"] == EVENTS_ONLY
        assert window.overview.model.row(0).quality == "Events only"
    finally:
        window.close()


def test_cue_based_duration_and_duplicate_edges(tmp_path):
    path = tmp_path / "A_reversal.mat"
    _write(path, correct=[100, 100.0005, 225], incorrect=[150], reward=[], cue=[50])
    result = import_recording(path, "Reversal", mat_task="prl")
    assert len(result.session.events) == 3
    assert result.session.duration_s == 180
    assert result.session.metadata["mat_duplicate_edges"] == [
        {"store": "CL1_", "store_index": 1, "timestamp_s": 100.0005}
    ]
    assert _value(result, "Trials/min") == pytest.approx(1)


@pytest.mark.parametrize("cue", [[], [float("nan")], [11]])
def test_unavailable_cue_withholds_rate_only(tmp_path, cue):
    path = tmp_path / "A_missing.mat"
    _write(path, correct=[10], incorrect=[], reward=[], cue=cue)
    result = import_recording(path, "Reversal", mat_task="prl")
    assert result.session.duration_s is None
    assert result.session.metadata["mat_rate_reason"]
    assert _value(result, "Trials/min") is None
    assert _value(result, "Proportion correct") == 1


def test_opposite_edges_within_millisecond_withhold(tmp_path):
    path = tmp_path / "A_conflict.mat"
    _write(path, correct=[10], incorrect=[10.0005], reward=[])
    result = import_recording(path, "Reversal", mat_task="prl")
    assert _value(result, "Proportion correct") is None
    assert "trial order is ambiguous" in data_reasons(result)["Proportion correct"]


def test_missing_or_ambiguous_cue_does_not_hide_choice_metrics(tmp_path):
    missing = tmp_path / "A_missing_cue.mat"
    savemat(
        missing,
        {
            "data": {
                "epocs": {
                    "CL1_": {"onset": [10]},
                    "IL1_": {"onset": []},
                    "Pe1_": {"onset": []},
                }
            }
        },
    )
    result = import_recording(missing, "Reversal", mat_task="prl")
    assert result.session.duration_s is None
    assert "St1 is missing" in result.session.metadata["mat_rate_reason"]
    assert _value(result, "Proportion correct") == 1
    assert _value(result, "Trials/min") is None

    ambiguous = tmp_path / "A_ambiguous_cue.mat"
    savemat(
        ambiguous,
        {
            "data": {
                "epocs": {
                    "CL1_": {"onset": [10]},
                    "IL1_": {"onset": []},
                    "Pe1_": {"onset": []},
                    "St1_": {"onset": [1]},
                    "St1": {"onset": [2]},
                }
            }
        },
    )
    result = import_recording(ambiguous, "Reversal", mat_task="prl")
    assert result.session.duration_s is None
    assert "both" in result.session.metadata["mat_rate_reason"]
    assert _value(result, "Proportion correct") == 1


def test_one_millisecond_boundaries(tmp_path):
    path = tmp_path / "A_boundary.mat"
    _write(path, correct=[10, 10.001, 10.0018, 11], incorrect=[], reward=[])
    result = import_recording(path, "Reversal", mat_task="prl")
    assert [e.timestamp_s for e in result.session.events] == [10, 10.0018, 11]
    _write(path, correct=[10], incorrect=[10.001], reward=[])
    result = import_recording(path, "Reversal", mat_task="prl")
    assert _value(result, "Proportion correct") is None


def test_in_place_phase_reassignment_matches_fresh_import_without_disk_io(
    app, tmp_path, phase_input, monkeypatch
):
    from trial_cruncher import matlab
    from trial_cruncher.gui.window import MainWindow
    from trial_cruncher.processing import apply_phase_to_result, validate_reviewed_result

    mat_prl = tmp_path / "M1_rev.mat"
    _write(mat_prl, correct=[2.0, 4.0, 6.0], incorrect=[8.0], reward=[2.02, 4.02, 6.02])
    mat_events = tmp_path / "M2_events.mat"
    _write(mat_events, correct=[2.0], incorrect=[], reward=[])
    medpc = phase_input((1, 1, 1, 7), name="medpc.txt")

    fresh_prl = import_recording(mat_prl, "Reversal", mat_task="prl")
    fresh_med = import_recording(medpc, "Reversal")
    prl_unassigned = import_recording(mat_prl, None, mat_task="prl")
    events_unassigned = import_recording(mat_events, None, mat_task=None)
    med_unassigned = import_recording(medpc, None)
    assert prl_unassigned.phase_summary.status == "phase_unassigned"
    assert med_unassigned.phase_summary.status == "phase_unassigned"

    monkeypatch.setattr(
        matlab, "read_mat_recording", lambda *_: pytest.fail("Re-read MAT file during phase edit")
    )
    prl_assigned = apply_phase_to_result(prl_unassigned, "Reversal")
    events_assigned = apply_phase_to_result(events_unassigned, "Acquisition")
    med_assigned = apply_phase_to_result(med_unassigned, "Reversal")

    validate_reviewed_result(prl_assigned)
    validate_reviewed_result(events_assigned)
    validate_reviewed_result(med_assigned)
    assert prl_assigned.imported_phase == "Reversal"
    assert prl_assigned.phase_summary == fresh_prl.phase_summary
    assert _value(prl_assigned, "Trials to criterion") == 3
    assert events_assigned.imported_phase == "Acquisition"
    assert med_assigned.imported_phase == "Reversal"
    assert med_assigned.phase_summary == fresh_med.phase_summary

    prl_cleared = apply_phase_to_result(prl_assigned, None)
    validate_reviewed_result(prl_cleared)
    assert prl_cleared.imported_phase is None
    assert prl_cleared.phase_summary == prl_unassigned.phase_summary

    window = MainWindow()
    try:
        window.selected_files = {mat_prl, medpc}
        window.import_results = {mat_prl: prl_unassigned, medpc: med_unassigned}
        window.overview.set_files((mat_prl, medpc), window.import_results)
        window.apply_phase_assignments({mat_prl: "Reversal", medpc: "Acquisition"})
        assert window.import_results[mat_prl].imported_phase == "Reversal"
        assert window.import_results[medpc].imported_phase == "Acquisition"
        assert window.import_results[mat_prl].phase_summary == fresh_prl.phase_summary
    finally:
        window.close()
