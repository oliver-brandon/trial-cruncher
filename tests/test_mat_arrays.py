"""Synthetic MATLAB arrays for detailed export."""

import numpy as np
import pytest

from trial_cruncher.mat_tables import MAT_ARRAY_COLUMNS, mat_array_table
from trial_cruncher.matlab import MatEpoc, MatRecording


def test_raw_arrays_are_independent_and_use_matlab_indexing(tmp_path):
    recording = MatRecording(
        source_file=tmp_path / "synthetic.mat",
        source_sha256="a" * 64,
        block_name=None,
        recording_date=None,
        utc_start_time=None,
        epocs={
            "CL1_": MatEpoc(
                onsets=np.array([0, 0, 4], dtype=np.int64),
                offsets=np.array([np.inf, -np.inf, np.nan]),
                values=np.array([[2**60, 3], [2**60 + 1, 4]], dtype=np.int64),
            ),
            "St1_": MatEpoc(onsets=np.array([]), offsets=None, values=None),
        },
    )
    table = mat_array_table([recording], max_rows=11)
    assert tuple(table.columns) == MAT_ARRAY_COLUMNS
    assert table["source_file"].unique().tolist() == [str(recording.source_file)]
    assert table["field"].tolist() == ["onset"] * 3 + ["offset"] * 3 + ["data"] * 4
    assert table["linear_index"].tolist() == [1, 2, 3, 1, 2, 3, 1, 2, 3, 4]
    assert table["value"].tolist() == [0, 0, 4, "+Inf", "-Inf", "NaN", 2**60, 2**60 + 1, 3, 4]
    assert table["unit"].tolist() == ["seconds"] * 6 + [None] * 4
    with pytest.raises(ValueError, match="11 rows including the header"):
        mat_array_table([recording], max_rows=10)


def test_empty_table_and_invalid_row_limit():
    assert mat_array_table([], max_rows=1).empty
    for limit in (0, -1, True, 1.5):
        with pytest.raises(ValueError, match="positive integer"):
            mat_array_table([], max_rows=limit)
