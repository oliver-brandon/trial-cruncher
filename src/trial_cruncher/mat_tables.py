"""Raw TDT event arrays for detailed export, without behavioral interpretation."""

import math
from collections.abc import Sequence

import numpy as np
import pandas as pd

from trial_cruncher.matlab import MatRecording

MAT_ARRAY_COLUMNS = ("Source file", "store", "field", "linear_index", "value", "unit")


def mat_array_table(
    recordings: Sequence[MatRecording], *, max_rows: int | None = None
) -> pd.DataFrame:
    """Export each present array independently in MATLAB column-major order.

    The limit includes the header row, allowing Excel-size checks before allocating
    the table. The per-store source inventory records original array shapes and
    distinguishes missing arrays from present empty ones.
    """
    if max_rows is not None and (type(max_rows) is not int or max_rows < 1):
        raise ValueError("Maximum rows must be a positive integer including the header.")

    fields = (("onset", "onsets"), ("offset", "offsets"), ("data", "values"))
    count = 1 + sum(
        int(array.size)
        for recording in recordings
        for epoc in recording.epocs.values()
        for _, attribute in fields
        if (array := getattr(epoc, attribute)) is not None
    )
    if max_rows is not None and count > max_rows:
        raise ValueError(
            f"MAT event arrays need {count} rows including the header, exceeding the "
            f"{max_rows} row limit; use CSV export."
        )

    rows = []
    for recording in recordings:
        for store, epoc in recording.epocs.items():
            for field, attribute in fields:
                array = getattr(epoc, attribute)
                if array is None:
                    continue
                for index, element in enumerate(
                    np.nditer(array, flags=["zerosize_ok"], order="F"), 1
                ):
                    value = element.item()
                    if isinstance(value, float) and not math.isfinite(value):
                        value = "NaN" if math.isnan(value) else "+Inf" if value > 0 else "-Inf"
                    rows.append(
                        (
                            str(recording.source_file),
                            store,
                            field,
                            index,
                            value,
                            "seconds" if field != "data" else None,
                        )
                    )
    return pd.DataFrame(rows, columns=MAT_ARRAY_COLUMNS, dtype=object)
