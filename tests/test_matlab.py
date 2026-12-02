"""Synthetic TDT-style MAT examples exercise extraction, not scientific validity."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from scipy.io import savemat

from trial_cruncher.matlab import MatlabReadError, is_mat_file, read_mat_recording


def test_extracts_raw_event_vectors_and_provenance(tmp_path: Path) -> None:
    source = tmp_path / "synthetic.mat"
    savemat(
        source,
        {
            "data": {
                "info": {"blockname": "synthetic", "date": "2026-Jan-01", "utcStartTime": "12:00"},
                "epocs": {
                    "CL1_": {
                        "onset": np.array([0.0, 1.0, 1.0]),
                        "offset": np.array([1.1, float("inf")]),
                        "data": np.array([0, 2, 3]),
                    },
                    "Other": {"onset": np.array([]), "data": np.array([[1, 2], [3, 4]])},
                },
            }
        },
    )
    recording = read_mat_recording(source)
    assert recording.source_sha256 == hashlib.sha256(source.read_bytes()).hexdigest()
    assert recording.source_file == source.resolve()
    assert recording.block_name == "synthetic"
    assert recording.recording_date == "2026-Jan-01"
    assert recording.utc_start_time == "12:00"
    epoc = recording.epocs["CL1_"]
    np.testing.assert_array_equal(epoc.onsets, [0.0, 1.0, 1.0])
    np.testing.assert_array_equal(epoc.offsets, [1.1, float("inf")])
    np.testing.assert_array_equal(epoc.values, [[0, 2, 3]])
    assert not epoc.onsets.flags.writeable
    with pytest.raises(TypeError):
        recording.epocs["new"] = epoc
    assert recording.epocs["Other"].onsets.size == 0
    assert recording.epocs["Other"].offsets is None
    np.testing.assert_array_equal(recording.epocs["Other"].values, [[1, 2], [3, 4]])
    assert recording.record()["epocs"]["Other"]["value_shape"] == [2, 2]
    assert recording.record()["epocs"]["CL1_"] == {
        "onset_count": 3,
        "offset_count": 2,
        "value_count": 3,
        "value_shape": [1, 3],
    }
    json.dumps(recording.record(), allow_nan=False)


def test_unsupported_and_malformed_inputs(tmp_path: Path) -> None:
    invalid = tmp_path / "invalid.mat"
    invalid.write_bytes(b"not a MATLAB file")
    with pytest.raises(MatlabReadError, match="classic MATLAB"):
        read_mat_recording(invalid)
    invalid.write_bytes(b"MATLAB 7.3 MAT-file" + b" " * 128)
    with pytest.raises(MatlabReadError, match="v7.3"):
        read_mat_recording(invalid)
    savemat(invalid, {"other": 1})
    with pytest.raises(MatlabReadError, match="data.*struct"):
        read_mat_recording(invalid)
    savemat(invalid, {"data": {"epocs": {"CL1_": {"onset": np.ones((2, 2))}}}})
    with pytest.raises(MatlabReadError, match="Expected a vector"):
        read_mat_recording(invalid)


def test_rejects_source_changes_during_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import trial_cruncher.source_tracking as source_tracking

    source = tmp_path / "synthetic.mat"
    savemat(source, {"data": {"epocs": {"CL1_": {"onset": [1.0]}}}})
    real_fstat = source_tracking.fstat
    calls = 0

    def changed_fstat(fd: int):
        nonlocal calls
        result = real_fstat(fd)
        calls += 1
        if calls == 1:
            source.write_bytes(source.read_bytes() + b"x")
        return result

    monkeypatch.setattr(source_tracking, "fstat", changed_fstat)
    with pytest.raises(OSError, match="changed"):
        read_mat_recording(source)


@pytest.mark.parametrize("shape", [(1, 3), (3, 1), (1, 1), (0, 0), (2, 2)])
def test_value_shape_is_retained(tmp_path: Path, shape: tuple[int, int]) -> None:
    path = tmp_path / "shape.mat"
    values = np.arange(shape[0] * shape[1]).reshape(shape)
    savemat(path, {"data": {"epocs": {"Test": {"onset": [[1]], "data": values}}}})
    assert is_mat_file(path)
    epoc = read_mat_recording(path).epocs["Test"]
    np.testing.assert_array_equal(epoc.values, values)
    assert epoc.values.shape == shape
    assert epoc.onsets.shape == (1,)


def test_probe_uses_content_and_detects_hdf5_offset(tmp_path: Path) -> None:
    path = tmp_path / "disguised.mat"
    path.write_text("File: session\nMSN: PRL_BO\n")
    assert not is_mat_file(path)
    path.write_bytes(b" " * 512 + b"\x89HDF\r\n\x1a\n")
    assert is_mat_file(path)
    with pytest.raises(MatlabReadError, match="v7.3"):
        read_mat_recording(path)


def test_rejects_duplicate_top_level_data_and_unknown_store(tmp_path: Path) -> None:
    source = tmp_path / "duplicate.mat"
    other = tmp_path / "other.mat"
    contents = {"data": {"epocs": {"one": {"onset": [1]}}}}
    savemat(source, contents)
    savemat(other, contents)
    source.write_bytes(source.read_bytes() + other.read_bytes()[128:])
    with pytest.raises(MatlabReadError, match="Duplicate top-level data"):
        read_mat_recording(source)
    savemat(source, {"data": {"epocs": {"one": {"unknown": [1]}}}})
    with pytest.raises(MatlabReadError, match="No recognized event data"):
        read_mat_recording(source)


def test_empty_info_text_is_missing_and_truncation_is_reported(tmp_path: Path) -> None:
    source = tmp_path / "empty_info.mat"
    savemat(
        source,
        {"data": {"info": {"blockname": ""}, "epocs": {"one": {"onset": [1]}}}},
        do_compression=True,
    )
    assert read_mat_recording(source).block_name is None
    source.write_bytes(source.read_bytes()[:-8])
    with pytest.raises(MatlabReadError, match="Unable to read"):
        read_mat_recording(source)


def test_probe_skips_named_pipe(tmp_path: Path) -> None:
    import os

    if not hasattr(os, "mkfifo"):
        pytest.skip("Named pipes are not available on this platform.")
    source = tmp_path / "pipe.mat"
    os.mkfifo(source)
    assert not is_mat_file(source)
    with pytest.raises(OSError, match="not a regular file"):
        read_mat_recording(source)


def test_batch_and_cli_recognize_content_even_when_suffix_is_misleading(write_export, capsys):
    from trial_cruncher.cli import main
    from trial_cruncher.processing import import_recording

    original = write_export()
    text = original.rename(original.with_suffix(".mat"))
    assert import_recording(text).summary is not None
    binary = text.with_suffix(".txt")
    savemat(binary, {"data": {"epocs": {"St1_": {"onset": [0.0]}}}}, appendmat=False)
    assert import_recording(binary).mat_recording is not None
    assert main(["--inspect-mat", str(binary)]) == 0
    inventory = json.loads(capsys.readouterr().out)
    assert inventory["epocs"]["St1_"]["onset_count"] == 1
    assert main(["--inspect-mat", str(text)]) == 1
