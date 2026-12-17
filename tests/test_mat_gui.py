"""Standalone MAT import in the desktop workflow, using synthetic recordings."""

import json
import os
from pathlib import Path

import pytest
from PySide6.QtWidgets import QFileDialog
from qt_helpers import javascript, wait_until
from scipy.io import savemat

from trial_cruncher.gui.web_bridge import WebBridge
from trial_cruncher.gui.window import MainWindow
from trial_cruncher.source_tracking import source_sha256


def test_mixed_batch_review_project_and_stale_mat(app, phase_input, tmp_path, monkeypatch):
    medpc = phase_input(name="session.txt")
    mat = tmp_path / "recording.mat"
    savemat(
        mat,
        {
            "data": {
                "epocs": {"St1_": {"onset": [1.0, 2.0]}},
                "info": {"date": "2026-Jan-22", "blockname": "Synthetic"},
            }
        },
    )
    project = tmp_path / "study.tcproj.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(project), ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(project), ""))
    window = MainWindow()
    bridge = WebBridge(window)
    try:
        window.add_paths([str(tmp_path)])
        wait_until(app, lambda: window._worker is None)
        assert window.selected_files == {medpc, mat}
        window.phase_assignments = {mat: "Reversal", medpc: "Acquisition"}
        window.import_button.click()
        wait_until(app, lambda: window._import_worker is None)
        assert not window.import_results[mat].error
        assert not window.import_results[medpc].error
        assert window.import_results[mat].mat_recording is not None
        assert window._source_hashes[mat] == source_sha256(mat)
        index = window.overview.model.index_for_path(mat).row()
        row = window.overview.model.row(index)
        assert row.quality == "Events only"
        assert row.value(2) is None
        assert row.value(3) is None
        assert row.value(4) == "2026-Jan-22"
        assert row.value(6) is None
        phase_row = window.phase_overview.model.row(index)
        assert phase_row.value(2) == "Reversal"
        assert phase_row.status == "Events only"
        assert phase_row.value(5) is None
        window.overview.select_path(mat)
        response = json.loads(bridge.batch("sessions", 0, 100))
        assert any(item["path"] == str(mat) for item in response["rows"])
        assert window.excel_button.isEnabled()
        window.save_project_as()
        wait_until(app, lambda: window._project_worker is None)
        window.clear_selection()
        window.open_project()
        wait_until(app, lambda: window._project_worker is None)
        assert window.selected_files == {medpc, mat}
        assert window.phase_assignments[mat] == "Reversal"
        window.import_button.click()
        wait_until(app, lambda: window._import_worker is None)
        assert window.import_results[mat].imported_phase == "Reversal"
        mat.write_bytes(mat.read_bytes() + b"changed")
        window.check_source_files()
        wait_until(app, lambda: window._project_worker is None)
        assert mat not in window.import_results
        assert medpc in window.import_results
        assert "changed" in window._source_issues[mat].lower()
    finally:
        window.close()


@pytest.mark.skipif(
    os.environ.get("TRIAL_CRUNCHER_WEBENGINE_TESTS") != "1",
    reason="Requires the embedded Chromium runtime",
)
def test_web_scoring_checkbox_imports_prl_then_events_only(app, tmp_path):
    from trial_cruncher.gui.web_shell import WebShell

    source = tmp_path / "T01_session.mat"
    savemat(
        source,
        {
            "data": {
                "epocs": {
                    "CL1_": {"onset": [2]},
                    "IL1_": {"onset": [3]},
                    "Pe1_": {"onset": [2]},
                    "St1_": {"onset": [1]},
                }
            }
        },
    )
    shell = WebShell()
    shell.show()

    def js(expression):
        return javascript(app, shell.page, expression)

    window = shell.controller

    def toggle_and_import(task, expected):
        js("document.querySelector('[data-workflow=import]').click()")
        wait_until(app, lambda: js("!document.querySelector('#score-mat-prl').disabled"))
        js("document.querySelector('#score-mat-prl').click()")
        wait_until(app, lambda: window.mat_task == task)
        js("document.querySelector('[data-action=import]').click()")
        wait_until(
            app,
            lambda: (
                source in window.import_results
                and not window._is_working()
                and window.import_results[source].session.metadata["mat_task"] == task
            ),
        )
        wait_until(
            app,
            lambda: expected in (js("document.querySelector('#batch-table').textContent") or ""),
        )

    try:
        wait_until(app, lambda: js("Boolean(window.trialReady)"), timeout=20)
        window.add_paths([str(source)])
        wait_until(app, lambda: not window._is_working())
        assert not js("document.querySelector('#score-mat-prl').checked")
        toggle_and_import("prl", "0.5000")
        toggle_and_import(None, "Events only")
        assert window.import_results[source].summary is None
        assert window.review.choice_model.rowCount() == 0
        assert "Reward store" not in window.review.details.toPlainText()
    finally:
        shell.close()
        app.processEvents()


def test_real_mat_in_webengine(app, monkeypatch):
    """Exercise a local research sample through the embedded desktop, when available."""

    if os.environ.get("TRIAL_CRUNCHER_WEBENGINE_TESTS") != "1":
        pytest.skip("WebEngine integration requires a working Chromium runtime")
    sample_name = os.environ.get("TRIAL_CRUNCHER_MAT_SAMPLE")
    if not sample_name:
        pytest.skip("No local MAT sample was selected")
    sample = Path(sample_name).expanduser().resolve()
    if not sample.is_file():
        pytest.skip("Local MAT sample is unavailable")
    from trial_cruncher.gui.web_shell import WebShell

    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *args: ([str(sample)], ""))
    shell = WebShell()
    shell.show()
    try:
        wait_until(
            app, lambda: javascript(app, shell.page, "Boolean(window.trialReady)"), timeout=20
        )
        javascript(app, shell.page, "document.querySelector('[data-action=add-files]').click()")
        wait_until(app, lambda: sample in shell.controller.selected_files)
        wait_until(
            app,
            lambda: javascript(
                app, shell.page, "!document.querySelector('[data-action=import]').disabled"
            ),
        )
        javascript(app, shell.page, "document.querySelector('[data-action=import]').click()")
        wait_until(app, lambda: sample in shell.controller.import_results, timeout=30)
        wait_until(app, lambda: not shell.controller._is_working(), timeout=30)
        result = shell.controller.import_results[sample]
        assert not result.error
        wait_until(
            app,
            lambda: javascript(
                app,
                shell.page,
                "document.querySelector('#batch-table tbody')?.textContent.includes('Events only')",
            ),
            timeout=20,
        )
        shell.controller.overview.select_path(sample)
        javascript(
            app,
            shell.page,
            "document.querySelector('#view-mode').value='Split view';"
            "document.querySelector('#view-mode').dispatchEvent(new Event('change'))",
        )
        wait_until(
            app,
            lambda: javascript(
                app,
                shell.page,
                "document.querySelector('#inspector-content')?.textContent.includes('Event store')",
            ),
            timeout=20,
        )
        assert javascript(
            app,
            shell.page,
            "document.querySelector('#inspector-content').textContent.includes('St1_')",
        )
    finally:
        shell.close()
