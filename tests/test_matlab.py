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
    assert recording.warnings == ()
    assert recording.record()["warnings"] == []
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
    savemat(invalid, {"data": {"epocs": {"CL1_": 1}}})
    with pytest.raises(MatlabReadError, match="Expected a struct in data.epocs.CL1_"):
        read_mat_recording(invalid)
    savemat(invalid, {"data": {"epocs": {"CL1_": {"onset": ["late"]}}}})
    with pytest.raises(MatlabReadError, match="Expected numeric data"):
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


def test_rejects_duplicate_top_level_data(tmp_path: Path) -> None:
    source = tmp_path / "duplicate.mat"
    other = tmp_path / "other.mat"
    contents = {"data": {"epocs": {"one": {"onset": [1]}}}}
    savemat(source, contents)
    savemat(other, contents)
    source.write_bytes(source.read_bytes() + other.read_bytes()[128:])
    with pytest.raises(MatlabReadError, match="Duplicate top-level data"):
        read_mat_recording(source)


def test_empty_info_text_is_missing_and_truncation_is_reported(tmp_path: Path) -> None:
    source = tmp_path / "empty_info.mat"
    savemat(
        source,
        {"data": {"info": {"blockname": ""}, "epocs": {"one": {"onset": [1]}}}},
        do_compression=True,
    )
    recording = read_mat_recording(source)
    assert recording.block_name is None
    assert recording.warnings == ()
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
    assert inventory["warnings"] == []
    assert main(["--inspect-mat", str(text)]) == 1


def _partial_payload() -> dict:
    return {
        "data": {
            "info": {"blockname": "kept", "date": 3.5, "utcStartTime": np.array([[1, 2]])},
            "epocs": {
                "bad": {"unknown": [1]},
                "good": {"onset": [1.0], "offset": [2.0]},
            },
        }
    }


def test_skips_unrecognized_stores_and_drops_non_text_info(tmp_path: Path) -> None:
    source = tmp_path / "partial.mat"
    savemat(source, _partial_payload())
    recording = read_mat_recording(source)
    assert list(recording.epocs) == ["good"]
    np.testing.assert_array_equal(recording.epocs["good"].onsets, [1.0])
    assert recording.block_name == "kept"
    assert recording.recording_date is None
    assert recording.utc_start_time is None
    assert recording.warnings == (
        "No recognized event data in data.epocs.bad; store skipped.",
        "Expected text in data.info.date. Value dropped.",
        "Expected text in data.info.utcStartTime. Value dropped.",
    )
    assert recording.record()["warnings"] == list(recording.warnings)

    only_bad = tmp_path / "only-bad.mat"
    savemat(only_bad, {"data": {"epocs": {"one": {"unknown": [1]}}}})
    skipped = read_mat_recording(only_bad)
    assert not skipped.epocs
    assert skipped.warnings == ("No recognized event data in data.epocs.one; store skipped.",)


def test_empty_epocs_imports_with_a_warning(tmp_path: Path) -> None:
    from trial_cruncher.processing import import_recording

    source = tmp_path / "empty-epocs.mat"
    savemat(source, {"data": {"epocs": {}, "info": {"blockname": "empty"}}})
    result = import_recording(source)
    assert result.error is None
    assert result.mat_recording is not None
    assert not result.mat_recording.epocs
    assert result.mat_recording.block_name == "empty"
    assert result.mat_recording.warnings == ("data.epocs has no event stores.",)
    assert result.session is not None
    assert result.session.warnings == result.mat_recording.warnings
    assert result.session.metadata["raw_mat"]["warnings"] == ["data.epocs has no event stores."]


def test_unrelated_warning_during_read_does_not_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import warnings

    import scipy.io

    source = tmp_path / "deprecation.mat"
    savemat(source, {"data": {"epocs": {"St1_": {"onset": [1.0]}}}})
    real_loadmat = scipy.io.loadmat

    def warn_then_load(*args, **kwargs):
        warnings.warn("unrelated deprecation during read", DeprecationWarning, stacklevel=2)
        return real_loadmat(*args, **kwargs)

    monkeypatch.setattr(scipy.io, "loadmat", warn_then_load)
    with pytest.warns(DeprecationWarning, match="unrelated deprecation during read"):
        recording = read_mat_recording(source)
    np.testing.assert_array_equal(recording.epocs["St1_"].onsets, [1.0])
    assert recording.warnings == ()


def test_scipy_mat_read_warning_fails_the_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import warnings

    import scipy.io
    from scipy.io.matlab import MatReadWarning

    source = tmp_path / "mat-warning.mat"
    savemat(source, {"data": {"epocs": {"St1_": {"onset": [1.0]}}}})
    real_loadmat = scipy.io.loadmat

    def warn_then_load(*args, **kwargs):
        warnings.warn("duplicate variable in stream", MatReadWarning, stacklevel=2)
        return real_loadmat(*args, **kwargs)

    monkeypatch.setattr(scipy.io, "loadmat", warn_then_load)
    with pytest.raises(MatlabReadError, match="Unable to read MATLAB file"):
        read_mat_recording(source)


def test_large_source_warns_above_the_named_threshold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import trial_cruncher.matlab as matlab

    source = tmp_path / "sized.mat"
    savemat(source, {"data": {"epocs": {"St1_": {"onset": [4.0]}}}})
    size = source.stat().st_size
    monkeypatch.setattr(matlab, "LARGE_MAT_FILE_BYTES", size)
    assert read_mat_recording(source).warnings == ()
    monkeypatch.setattr(matlab, "LARGE_MAT_FILE_BYTES", size - 1)
    (warning,) = read_mat_recording(source).warnings
    assert str(size) in warning
    assert str(size - 1) in warning
    assert "twice the file size" in warning
