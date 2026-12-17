"""Synthetic standalone MATLAB project persistence and source checks."""

import json

import pytest
from scipy.io import savemat

from trial_cruncher.processing import import_recording
from trial_cruncher.projects import load_project, save_project
from trial_cruncher.source_tracking import source_sha256


def test_mat_primary_project_round_trip_and_changed_source(tmp_path):
    source = tmp_path / "synthetic.mat"
    savemat(source, {"data": {"epocs": {"St1_": {"onset": [1.0, 2.0]}}}})
    project = tmp_path / "study.tcproj.json"
    saved = save_project(
        project, [source], {source: "Reversal"}, {}, extensions=[".mat"], recursive=False
    )
    loaded = load_project(project)
    assert json.loads(project.read_text())["schema_version"] == "5"
    assert loaded.project == saved.project
    assert loaded.project.sources[0].path == source
    assert loaded.project.sources[0].phase == "Reversal"
    assert loaded.project.sources[0].sha256 == source_sha256(source)
    assert loaded.checks[0].status == "unchanged"
    original_hash = loaded.project.sources[0].sha256
    savemat(source, {"data": {"epocs": {"St1_": {"onset": [3.0]}}}})
    changed = load_project(project)
    assert changed.checks[0].status == "changed"
    assert changed.project.sources[0].sha256 == original_hash


def test_retired_matlab_mode_reopens_as_events_only(tmp_path):
    source = tmp_path / "synthetic.mat"
    savemat(
        source,
        {
            "data": {
                "epocs": {
                    "CL1_": {"onset": [2]},
                    "IL1_": {"onset": []},
                    "Pe1_": {"onset": [2]},
                    "St1_": {"onset": [1]},
                }
            }
        },
    )
    project = tmp_path / "legacy.tcproj.json"
    saved = save_project(
        project, [source], {source: "Reversal"}, {}, extensions=[".mat"], recursive=False
    )
    payload = json.loads(project.read_text())
    payload["mat_task"] = "fr"
    project.write_text(json.dumps(payload), encoding="utf-8")
    before = project.read_bytes()
    loaded = load_project(project)
    assert loaded.project.sources == saved.project.sources
    assert loaded.project.mat_task is None
    assert loaded.project.configuration_updated
    assert "events only" in loaded.project.configuration_update_message
    assert project.read_bytes() == before
    result = import_recording(source, "Reversal", mat_task=loaded.project.mat_task)
    assert result.mat_recording is not None and result.summary is None
    assert result.session.events == ()
    assert result.phase_summary is None
    save_project(
        project,
        [source],
        {source: "Reversal"},
        {source: result.source_sha256},
        extensions=[".mat"],
        recursive=False,
        mat_task=loaded.project.mat_task,
        expected_project_sha256=loaded.file_sha256,
    )
    assert load_project(project).project == saved.project
    with pytest.raises(ValueError, match="PRL or null"):
        save_project(
            tmp_path / "new.tcproj.json",
            [source],
            {},
            {},
            extensions=[".mat"],
            recursive=False,
            mat_task="fr",
        )
