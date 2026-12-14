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
from trial_cruncher.mat_prl import PE1_MATCH_WINDOW_S, pe1_window_text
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


def test_task_is_not_guessed_and_fr_is_not_calculated(tmp_path):
    path = tmp_path / "F6_either.mat"
    _write(path, correct=[1.0, 2.0, 3.0], incorrect=[], reward=[1.0, 2.0, 3.0])
    unset = import_recording(path, "Reversal")
    assert unset.summary is None and unset.phase_summary is None
    assert unset.session.events == ()
    assert "Choose PRL, FR, EXT, or PR" in data_reasons(unset)["Proportion correct"]

    fr = import_recording(path, "Reversal", mat_task="fr")
    assert fr.summary is None
    assert fr.animal_scores
    assert fr.session.metadata["program"] == "FR"
    assert "PRL choice metrics do not apply" in data_reasons(fr)["Trials to criterion"]
    assert fr.animal_scores[0].summary.metric("operant.active_presses").value is None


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


def test_ui_task_list_selects_prl_or_fr(app, tmp_path):
    path = tmp_path / "H8_block.mat"
    _write(path, correct=[1.0, 2.0, 3.0], incorrect=[], reward=[1.0, 2.0, 3.0])
    from trial_cruncher.gui.window import MainWindow

    window = MainWindow()
    try:
        window.add_paths([str(path)])
        wait_until(app, lambda: window._worker is None)
        window.mat_task_box.setCurrentIndex(window.mat_task_box.findData("prl"))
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

        window.mat_task_box.setCurrentIndex(window.mat_task_box.findData("fr"))
        window.import_button.click()
        wait_until(app, lambda: window._import_worker is None)
        result = window.import_results[path]
        assert result.summary is None
        assert result.animal_scores
        assert result.animal_scores[0].summary.metric("operant.active_presses").value is None
        assert "aRL" in data_reasons(result)["Active presses"]
        assert window.overview.model.row(0).quality == "Unavailable metrics"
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
