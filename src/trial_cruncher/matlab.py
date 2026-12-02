"""Read TDTbin2mat event stores without interpreting their behavioral meaning."""

import logging
import os
import stat
import tempfile
import warnings
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

import numpy as np
from numpy.typing import NDArray

from trial_cruncher.source_tracking import copy_source_snapshot

logger = logging.getLogger(__name__)

READER_VERSION = "1"
# Classic v5 files are snapshotted and loaded in full. Above this size the import
# records the temporary-disk and RAM cost instead of attempting a partial read.
LARGE_MAT_FILE_BYTES = 500 * 1024 * 1024


class MatlabReadError(ValueError):
    """The MATLAB file is malformed or uses an unsupported layout."""


@dataclass(frozen=True)
class MatEpoc:
    """Raw TDT epoc arrays, in their original order and without event interpretation."""

    onsets: NDArray[Any] | None
    offsets: NDArray[Any] | None
    values: NDArray[Any] | None

    def record(self) -> dict[str, Any]:
        """Describe array availability and length without serializing raw samples."""
        return {
            "onset_count": None if self.onsets is None else int(self.onsets.size),
            "offset_count": None if self.offsets is None else int(self.offsets.size),
            "value_count": None if self.values is None else int(self.values.size),
            "value_shape": None if self.values is None else list(self.values.shape),
        }


@dataclass(frozen=True)
class MatRecording:
    source_file: Path
    source_sha256: str
    block_name: str | None
    recording_date: str | None
    utc_start_time: str | None
    epocs: Mapping[str, MatEpoc]
    warnings: tuple[str, ...] = ()

    def record(self) -> dict[str, Any]:
        """Return a JSON-safe source and epoc inventory for provenance."""
        return {
            "source_file": str(self.source_file),
            "source_sha256": self.source_sha256,
            "block_name": self.block_name,
            "recording_date": self.recording_date,
            "utc_start_time": self.utc_start_time,
            "reader_version": READER_VERSION,
            "time_unit": "seconds",
            "time_origin": "TDT recording clock",
            "epocs": {name: epoc.record() for name, epoc in self.epocs.items()},
            "warnings": list(self.warnings),
        }


def _struct(value: Any) -> Any:
    """Unwrap only scalar MATLAB structs and retain all array dimensions elsewhere."""
    if isinstance(value, np.ndarray) and value.size == 1:
        value = value.item()
    return value if hasattr(value, "_fieldnames") else None


def _text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, np.ndarray):
        if value.size == 0:
            return None
        if value.size == 1:
            value = value.item()
    if isinstance(value, str):
        return value or None
    raise MatlabReadError(f"Expected text in data.info.{field}.")


def _text_field(info: Any, field: str, notes: list[str]) -> str | None:
    """Keep text metadata and drop a non-text value with a warning."""
    try:
        return _text(getattr(info, field, None), field)
    except MatlabReadError as exc:
        notes.append(f"{exc} Value dropped.")
        return None


def _large_file_warning(nbytes: int) -> str:
    return (
        f"Source file is {nbytes} bytes, above {LARGE_MAT_FILE_BYTES} bytes. "
        "The reader copies the whole file to a temporary snapshot and loads the "
        "full data struct, including streams, using about twice the file size "
        "in temporary disk and RAM."
    )


def _vector(entry: Any, field: str, epoc_name: str) -> NDArray[Any] | None:
    if not hasattr(entry, field):
        return None
    array = np.asarray(getattr(entry, field))
    if array.dtype.kind not in "iufb":
        raise MatlabReadError(f"Expected numeric data in data.epocs.{epoc_name}.{field}.")
    if field != "data" and (array.ndim > 2 or (array.ndim == 2 and min(array.shape) > 1)):
        raise MatlabReadError(f"Expected a vector in data.epocs.{epoc_name}.{field}.")
    result = np.array(array if field == "data" else array.reshape(-1, order="F"), copy=True)
    result.setflags(write=False)
    return result


def _probe(path: Path) -> bytes:
    """Read a regular file header without waiting for a named pipe."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise OSError("Source is not a regular file.")
        return source.read(520)


def _is_v73(header: bytes) -> bool:
    hdf = b"\x89HDF\r\n\x1a\n"
    return header.startswith((b"MATLAB 7.3 MAT-file", hdf)) or header[512:520] == hdf


def is_mat_file(path: Path) -> bool:
    """Recognize MATLAB v5/v7.3 or HDF5 content without relying on a suffix."""
    try:
        header = _probe(Path(path))
    except OSError:
        return False
    return header.startswith(b"MATLAB 5.0 MAT-file") or _is_v73(header)


def read_mat_recording(path: Path) -> MatRecording:
    """Read a classic TDTbin2mat data struct and retain raw event vectors.

    Parsing uses a temporary snapshot so the returned hash identifies the exact
    bytes decoded, even if the source is replaced after the copy completes.
    """
    try:
        from scipy.io import loadmat, whosmat
        from scipy.io.matlab import MatReadError, MatReadWarning
    except ImportError as exc:
        raise MatlabReadError("Reading MATLAB files requires SciPy.") from exc

    source = Path(path).expanduser().resolve()
    header = _probe(source)
    if _is_v73(header):
        raise MatlabReadError("MATLAB v7.3 files are not supported by this reader.")
    if not header.startswith(b"MATLAB 5.0 MAT-file"):
        raise MatlabReadError("Expected a classic MATLAB v5 MAT-file.")
    source_size = source.stat().st_size
    with tempfile.TemporaryFile() as snapshot:
        source_hash = copy_source_snapshot(source, snapshot)
        header = snapshot.read(520)
        snapshot.seek(0)
        if _is_v73(header):
            raise MatlabReadError("MATLAB v7.3 files are not supported by this reader.")
        if not header.startswith(b"MATLAB 5.0 MAT-file"):
            raise MatlabReadError("Expected a classic MATLAB v5 MAT-file.")
        try:
            # MatReadWarning is the only scipy.io.matlab warning class raised while
            # reading. A blanket "error" filter is process-global and would turn
            # unrelated warnings from other threads into import failures.
            with warnings.catch_warnings():
                warnings.simplefilter("error", MatReadWarning)
                variables = whosmat(snapshot)
                if sum(name == "data" for name, _, _ in variables) > 1:
                    raise MatlabReadError("Duplicate top-level data variables are ambiguous.")
                snapshot.seek(0)
                mat = loadmat(
                    snapshot, variable_names=["data"], squeeze_me=False, struct_as_record=False
                )
        except (
            ValueError,
            OSError,
            TypeError,
            IndexError,
            EOFError,
            MatReadError,
            zlib.error,
            Warning,
        ) as exc:
            raise MatlabReadError(f"Unable to read MATLAB file: {exc}") from exc

    data = _struct(mat.get("data"))
    if data is None or not hasattr(data, "_fieldnames"):
        raise MatlabReadError("Expected a scalar TDTbin2mat 'data' struct.")
    raw_epocs = _struct(getattr(data, "epocs", None))
    if raw_epocs is None or not hasattr(raw_epocs, "_fieldnames"):
        raise MatlabReadError("Expected a data.epocs struct containing TDT event stores.")
    notes: list[str] = []
    epocs = {}
    for name in raw_epocs._fieldnames:
        entry = _struct(getattr(raw_epocs, name))
        if not hasattr(entry, "_fieldnames"):
            raise MatlabReadError(f"Expected a struct in data.epocs.{name}.")
        epoc = MatEpoc(
            onsets=_vector(entry, "onset", name),
            offsets=_vector(entry, "offset", name),
            values=_vector(entry, "data", name),
        )
        if epoc.onsets is None and epoc.offsets is None and epoc.values is None:
            notes.append(f"No recognized event data in data.epocs.{name}; store skipped.")
            continue
        epocs[name] = epoc
    if not raw_epocs._fieldnames:
        notes.append("data.epocs has no event stores.")
    raw_info = getattr(data, "info", None)
    info = _struct(raw_info)
    if raw_info is not None and info is None:
        raise MatlabReadError("Expected a struct in data.info.")
    block_name = _text_field(info, "blockname", notes)
    recording_date = _text_field(info, "date", notes)
    utc_start_time = _text_field(info, "utcStartTime", notes)
    if source_size > LARGE_MAT_FILE_BYTES:
        notes.append(_large_file_warning(source_size))
    for note in notes:
        logger.warning(note, extra={"path": source, "operation": "read_mat"})
    return MatRecording(
        source_file=source,
        source_sha256=source_hash,
        block_name=block_name,
        recording_date=recording_date,
        utc_start_time=utc_start_time,
        epocs=MappingProxyType(epocs),
        warnings=tuple(notes),
    )
