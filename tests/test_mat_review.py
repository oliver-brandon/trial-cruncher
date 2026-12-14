"""Synthetic raw MAT stores remain independent during inspector pagination."""

import numpy as np

from trial_cruncher.gui.web_data import detail_section
from trial_cruncher.gui.window import MainWindow
from trial_cruncher.matlab import MatEpoc, MatRecording
from trial_cruncher.models import Session
from trial_cruncher.processing import ImportResult, import_recording


def test_mat_event_review_pages_raw_arrays_and_preserves_missing(app, tmp_path):
    source = tmp_path / "recording.mat"
    recording = MatRecording(
        source_file=source,
        source_sha256="a" * 64,
        block_name="synthetic",
        recording_date=None,
        utc_start_time=None,
        epocs={
            "CL1_": MatEpoc(
                onsets=np.array([0.0, 1.5, 1.5, 3.0]),
                offsets=np.array([float("inf"), float("-inf"), float("nan")]),
                values=np.array([[2**60, 2], [3, 4]], dtype=np.int64),
            ),
            "St1_": MatEpoc(onsets=np.array([]), offsets=None, values=None),
        },
    )
    window = MainWindow()
    try:
        window._reviewed_path = source
        window.import_results[source] = ImportResult(
            source,
            mat_recording=recording,
            session=Session(source, metadata={"format": "tdt_mat"}),
        )
        first = detail_section(window, "MAT events", 0, 2)["content"]
        later = detail_section(window, "MAT events:CL1_:onsets", 2, 2)["content"]
        assert first["source"]["source_sha256"] == "a" * 64
        assert first["source"]["time_origin"] == "TDT recording clock"
        assert first["headers"][0] == "Array index (one-based)"
        assert first["rows"] == [[1, 0.0], [2, 1.5]]
        assert later["rows"] == [[3, 1.5], [4, 3.0]]
        assert later["total"] == 4
        offsets = detail_section(window, "MAT events:CL1_:offsets")["content"]
        assert offsets["rows"] == [[1, "+Inf"], [2, "-Inf"], [3, "NaN"]]
        values = detail_section(window, "MAT events:CL1_:values")["content"]
        assert values["shape"] == [2, 2]
        assert values["rows"] == [[1, str(2**60)], [2, 3], [3, 2], [4, 4]]
        absent = detail_section(window, "MAT events:St1_:offsets")["content"]
        assert not absent["array_present"] and absent["shape"] is None
        empty = detail_section(window, "MAT events:St1_:onsets")["content"]
        assert empty["array_present"] and empty["total"] == 0
        window._source_issues[source] = "Source changed"
        assert not detail_section(window, "MAT events")["content"]["available"]
    finally:
        window.close()


def test_standalone_mat_review_uses_mat_metadata(app, tmp_path):
    from scipy.io import savemat

    source = tmp_path / "synthetic.mat"
    savemat(
        source,
        {
            "data": {
                "info": {"blockname": "synthetic", "date": "2026-Jan-01"},
                "epocs": {"St1_": {"onset": [0.0, 1.5], "offset": [0.5, 2.0]}},
            }
        },
    )
    result = import_recording(source, "Reversal")
    assert result.error is None
    window = MainWindow()
    try:
        window.import_results[source] = result
        window.review_path(source)
        details = detail_section(window, "Session details")
        assert details["source_format"] == "tdt_mat"
        assert "Block: synthetic" in details["content"]
        assert "Imported phase: Reversal" in details["content"]
        assert "Program:" not in details["content"]
        assert detail_section(window, "MAT events")["content"]["rows"] == [[1, 0.0], [2, 1.5]]
    finally:
        window.close()


def test_best_effort_warnings_surface_in_review_and_overview(app, tmp_path):
    from scipy.io import savemat

    from trial_cruncher.gui.web_data import detail_section

    source = tmp_path / "partial.mat"
    savemat(
        source,
        {
            "data": {
                "info": {"date": 3.5, "blockname": "kept"},
                "epocs": {"bad": {"unknown": [1]}, "good": {"onset": [1.0]}},
            }
        },
    )
    result = import_recording(source)
    assert result.error is None
    window = MainWindow()
    try:
        window.import_results[source] = result
        window.overview.set_files((source,), {source: result})
        window.review_path(source)
        section = detail_section(window, "Warnings and checks")
        assert "1 warning" in section["summary"] or "2 warning" in section["summary"]
        assert "data.epocs.bad" in section["content"]
        assert "Expected text in data.info.date" in section["content"]
        row = window.overview.model.row(0)
        assert row.quality == "Choose task"
        assert row.value(12) == len(result.session.warnings)
        assert "data.epocs.bad" in row.tooltip(12)
        assert "data.epocs.bad" in row.search_text
        for status in ("Choose task", "Warnings", "Needs attention"):
            window.overview.quality.setCurrentText(status)
            assert window.overview.proxy.rowCount() == 1
        for status in ("Warnings", "Needs attention"):
            window.phase_overview.status_filter.setCurrentText(status)
            assert window.phase_overview.proxy.rowCount() == 1
        clean = tmp_path / "clean.mat"
        savemat(clean, {"data": {"epocs": {"good": {"onset": [1.0]}}}})
        clean_result = import_recording(clean)
        window.overview.set_files((source, clean), {source: result, clean: clean_result})
        window.overview.quality.setCurrentText("Warnings")
        assert window.overview.proxy.rowCount() == 1
        window.overview.quality.setCurrentText("Choose task")
        assert window.overview.proxy.rowCount() == 2
        window.phase_overview.status_filter.setCurrentText("Warnings")
        assert window.phase_overview.proxy.rowCount() == 1
    finally:
        window.close()


def test_empty_recording_still_exposes_source_metadata(app, tmp_path):
    source = tmp_path / "empty.mat"
    recording = MatRecording(source, "b" * 64, "empty", None, None, {})
    window = MainWindow()
    try:
        window._reviewed_path = source
        window.import_results[source] = ImportResult(
            source,
            mat_recording=recording,
            session=Session(source, metadata={"format": "tdt_mat"}),
        )
        content = detail_section(window, "MAT events")["content"]
        assert content["available"]
        assert content["source"]["source_sha256"] == "b" * 64
        assert content["source"]["block_name"] == "empty"
        assert "no event stores" in content["message"]
    finally:
        window.close()
