"""Hand-checked synthetic PRL evidence, shared by MATLAB and Med-PC."""

import json
from pathlib import Path

import pytest
from scipy.io import savemat

from trial_cruncher.gui.web_bridge import WebBridge
from trial_cruncher.gui.web_data import batch, detail_section
from trial_cruncher.gui.window import MainWindow
from trial_cruncher.phase_metrics import STRATEGIES
from trial_cruncher.prl_metrics import MAT_RATE, MEDPC_RATE
from trial_cruncher.processing import import_recording
from trial_cruncher.trial_review import (
    ACCURACY,
    ADJUSTED,
    CRITERION,
    PHASE_ACCURACY,
    evidence_hint,
    timeline_page,
)


def synthetic_mat(path: Path) -> Path:
    # Same ordered choices as the synthetic Med-PC sequence below.
    stores = {
        "CL1_": {"onset": [12, 13, 13.0005, 14, 16]},
        "IL1_": {"onset": [11, 15]},
        "St1_": {"onset": [10]},
        "Pe1_": {"onset": [12, 13.01, 15]},
    }
    savemat(path, {"data": {"epocs": stores}})
    return path


@pytest.fixture(params=["medpc", "mat"])
def reviewed(request, phase_input, tmp_path):
    path = (
        synthetic_mat(tmp_path / "test_reversal.mat")
        if request.param == "mat"
        else phase_input((7, 1, 1, 2, 6, 2))
    )
    return import_recording(path, "Reversal", mat_task="prl")


def test_timeline_evidence_and_original_indices(reviewed):
    page = timeline_page(reviewed, 0, 100, 3)
    points = page["points"]
    assert [p["trial"] for p in points] == [1, 2, 3, 4, 5, 6]
    assert [p["rolling"] for p in points] == [None, None, 2 / 3, 1, 2 / 3, 2 / 3]
    assert [p["rolling_correct"] for p in points] == [None, None, 2, 3, 2, 2]
    assert page["criterion"] == 4
    assert [p["classification"] for p in points] == [
        "perseverative",
        "correct",
        "correct",
        "correct",
        "regressive",
        "correct",
    ]
    assert [p["trial"] for p in points if CRITERION in p["roles"]] == [2, 3, 4]
    assert page["metrics"][ACCURACY]["fraction"] == "4/6"
    assert page["metrics"][PHASE_ACCURACY]["fraction"] == "4/6"
    assert page["metrics"][ADJUSTED]["fraction"] == "1/2"
    assert [p["roles"].get(ADJUSTED) for p in points] == [None] * 4 + [True, False]
    for metric, expected in zip(STRATEGIES, ("2/2", "0/1", "1/1", "1/1"), strict=True):
        assert page["metrics"][metric]["fraction"] == expected
        assert metric not in points[-1]["roles"]
    assert "2→3, 3→4" in evidence_hint(reviewed, STRATEGIES[0])
    assert "5→6" in evidence_hint(reviewed, STRATEGIES[1])
    if reviewed.mat_recording:
        assert points[3]["source"] == "CL1_.onset(4) · TDT clock"
        assert points[3]["time"] == 14
        assert "11.0 s" in page["metrics"][MAT_RATE]["description"]
    else:
        assert points[3]["source"].startswith("C[3] · line ")
        assert points[3]["time"] == 3
        assert "Med-PC S" in page["metrics"][MEDPC_RATE]["description"]


def test_pages_use_whole_session_context_and_keep_unassigned_phase_distinct(phase_input):
    path = phase_input((7,) * 98 + (1, 1, 1, 7))
    scored = import_recording(path, "Acquisition")
    first = timeline_page(scored, 0, 100, 3)
    second = timeline_page(scored, 100, 100, 3)
    assert first["points"][-1]["roles"][STRATEGIES[0]] is True
    assert second["points"][0]["trial"] == second["criterion"] == 101
    assert second["points"][0]["rolling"] == 1
    assert second["points"][-1]["rolling"] == 2 / 3
    assert timeline_page(scored, 101, 1, 1)["points"][0]["rolling"] == 0
    assert timeline_page(scored, 100, 1, 100)["points"][0]["rolling"] == 0.03
    raw = timeline_page(import_recording(path), 100, 100, 3)
    assert raw["criterion"] is None and raw["phase"] is None
    assert raw["points"][0]["rolling"] == 1
    assert raw["points"][0]["classification"] is None
    assert raw["metrics"][PHASE_ACCURACY]["fraction"] == ""
    assert all(not name.startswith("prl.phase") for p in raw["points"] for name in p["roles"])


def test_no_criterion_zero_opportunity_empty_and_withheld(phase_input):
    path = phase_input((7, 7, 7))
    result = import_recording(path, "Reversal")
    timeline = timeline_page(result, 0, 100)
    assert timeline["criterion"] is None
    assert all(p["classification"] == "perseverative" for p in timeline["points"])
    assert timeline["metrics"][STRATEGIES[0]]["value"] is None
    assert timeline["metrics"][STRATEGIES[0]]["fraction"] == "0/0"
    assert "No eligible" in evidence_hint(result, STRATEGIES[0])
    assert timeline["metrics"][STRATEGIES[3]]["value"] == 0.0
    assert timeline["metrics"][STRATEGIES[3]]["fraction"] == "0/2"
    assert timeline["metrics"][ADJUSTED]["fraction"] == "0/0"
    assert "not reached" in timeline["metrics"][CRITERION]["reason"]
    assert all(p["rolling"] is None for p in timeline["points"])
    path.write_text(path.read_text().replace("0: 0 3 3", "0: 0 3 4"))
    withheld = import_recording(path, "Reversal")
    hidden = timeline_page(withheld, 0, 100)
    assert "withheld" in hidden["message"] and "points" not in hidden
    assert "Contributing trials" not in evidence_hint(withheld, ACCURACY)
    empty = import_recording(phase_input((), name="empty.txt"), "Reversal")
    assert "No recorded choices" in timeline_page(empty, 0, 100)["message"]


def test_inspector_matches_batch_and_clears_stale_evidence(app, reviewed):
    w = MainWindow()
    bridge = WebBridge(w)
    path = reviewed.source_file
    try:
        w.import_results[path] = reviewed
        w.overview.set_files((path,), w.import_results)
        w.review_path(path)
        assert json.loads(bridge.trialPage(0, 3, 2))["content"]["timeline"]["window"] == 2
        for width in (0, 101):
            assert "error" in json.loads(bridge.trialPage(0, 3, width))
        assert "error" in json.loads(bridge.trialPage(0, 501, 5))
        for view in ("data", "phases"):
            row = batch(w, view)["rows"][0]
            assert row["metrics"][9]["fraction"] == "2/2"
            assert row["metrics"][11]["fraction"] == "0/1"
        assert "2→3" in bridge.metricHint(str(path), STRATEGIES[0])
        assert "0/1" in detail_section(w, "Phase metrics")["content"]["metrics"][5]["hint"]
        w._source_issues[path] = "Changed"
        w.review_path(path)
        assert not detail_section(w, "Trials")["content"]["timeline"]
        assert not bridge.metricHint(str(path), ACCURACY)
    finally:
        w.close()


def test_web_timeline_metric_drilldown_and_keyboard(app, reviewed):
    import os

    if os.environ.get("TRIAL_CRUNCHER_WEBENGINE_TESTS") != "1":
        pytest.skip("Requires the embedded Chromium runtime")

    from qt_helpers import javascript, wait_until

    from trial_cruncher.gui.web_shell import WebShell

    shell = WebShell()
    shell.show()
    ctrl = shell.controller
    path = reviewed.source_file

    def js(expression):
        return javascript(app, shell.page, expression)

    def ready(expression):
        wait_until(app, lambda: js("Boolean(" + expression + ")"), timeout=15)

    try:
        ready("window.trialReady")
        ctrl.add_paths([str(path)])
        wait_until(app, lambda: not ctrl._is_working())
        ctrl.phase_assignments[path] = "Reversal"
        if reviewed.mat_recording:
            ctrl.set_mat_task("prl")
        ctrl.import_selected_files()
        ready(
            "document.querySelector('#batch-table tbody tr')?.cells[9]?.textContent.includes('2/2')"
        )
        js("document.querySelector('#batch-table tbody tr').cells[9].click()")
        ready("document.querySelectorAll('.trial-marker.hit').length === 2")
        assert js("document.querySelector('#view-mode').value") == "Split view"
        assert js("document.querySelector('.trial-marker.criterion').dataset.trial") == "4"
        assert js("document.querySelectorAll('.choice-mark.rewarded').length") == 3
        assert js("document.querySelectorAll('.choice-mark.unrewarded').length") == 3
        assert js("document.querySelectorAll('.rolling-point').length") == 2
        assert "2→3, 3→4" in js("document.querySelector('.trial-contributors').textContent")
        js(
            "document.querySelector('#rolling-window').value=3;"
            "document.querySelector('#rolling-window').dispatchEvent(new Event('change'))"
        )
        ready("document.querySelectorAll('.rolling-point').length === 4")
        js(
            "document.querySelector('.trial-marker').focus();"
            "document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight'}))"
        )
        assert js("document.querySelector('.trial-marker.current').dataset.trial") == "2"
        assert "2→3 success" in js("document.querySelector('.trial-readout').textContent")
        js(
            "document.querySelector('.trial-marker[data-trial=\"5\"]')"
            ".dispatchEvent(new PointerEvent('pointerenter'))"
        )
        assert "regressive error" in js("document.querySelector('.trial-readout').textContent")
        js("document.querySelector('[data-detail=\"Phase metrics\"]').click()")
        ready("document.querySelector('#inspector-content tbody td.metric-link')")
        js("document.querySelectorAll('#inspector-content tbody tr')[5].cells[1].click()")
        ready(
            "document.querySelector('#timeline-metric')?.value === 'prl.phase.win_stay_incorrect'"
        )
        assert js("document.querySelectorAll('.trial-marker.eligible').length") == 1
        assert js("document.querySelectorAll('.trial-marker.hit').length") == 0
        assert "0.0000 (0/1)" in js("document.querySelector('.timeline-evidence').textContent")
        ctrl.clear_selection()
        ready("!document.querySelector('.trial-timeline')")
    finally:
        shell.close()
        app.processEvents()
