"""Synthetic standalone MATLAB project persistence and source checks."""

import json

from scipy.io import savemat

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
