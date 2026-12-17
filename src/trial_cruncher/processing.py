"""Single-file import results, independent of the desktop interface."""

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from trial_cruncher import matlab, phase_metrics, prl_metrics
from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.mat_prl import NORMALIZER_VERSION as MAT_NORMALIZER_VERSION
from trial_cruncher.mat_prl import mat_phase_config, normalize_mat_session
from trial_cruncher.medpc import MedPCData, MedPCReader
from trial_cruncher.models import Session
from trial_cruncher.phase_metrics import PhaseSummary, calculate_prl_summaries
from trial_cruncher.prl import NORMALIZER_VERSION, PRLNormalizer
from trial_cruncher.prl_metrics import PRLSessionSummary

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ImportResult:
    source_file: Path
    raw: MedPCData | None = None
    session: Session | None = None
    error: str | None = None
    summary: PRLSessionSummary | None = None
    phase_summary: PhaseSummary | None = None
    analysis_metadata: AnalysisMetadata = AnalysisMetadata()
    mat_recording: matlab.MatRecording | None = None

    @property
    def source_sha256(self) -> str | None:
        if self.mat_recording is not None:
            return self.mat_recording.source_sha256
        return self.raw["source_sha256"] if self.raw else None

    @property
    def imported_phase(self) -> str | None:
        if self.phase_summary is not None:
            return self.phase_summary.config.phase
        return self.session.metadata.get("phase") if self.session else None

    @property
    def source_subject_id(self) -> str | None:
        if self.session is not None and self.session.subject_id is not None:
            return self.session.subject_id
        if self.raw is not None:
            return self.raw["headers"].get("Subject") or None
        return None

    @property
    def effective_subject_id(self) -> str | None:
        if self.analysis_metadata.subject_id is not None:
            return self.analysis_metadata.subject_id
        return self.source_subject_id


def apply_phase_to_result(result: ImportResult, phase: str | None) -> ImportResult:
    """Recompute phase metrics in-place from an already imported session without disk I/O."""
    normalized = phase_metrics.phase_config(phase).phase
    if result.error is not None or result.session is None:
        return result
    if result.imported_phase == normalized and (
        result.mat_recording is None or result.session.metadata.get("phase") == normalized
    ):
        return result
    session = result.session
    if result.mat_recording is not None:
        session = replace(session, metadata={**session.metadata, "phase": normalized})
        if session.metadata.get("mat_task") != "prl":
            return replace(result, session=session, phase_summary=None)
        phase_summary = replace(
            phase_metrics.calculate_phase_metrics(session, normalized),
            config=mat_phase_config(normalized),
        )
        return replace(result, session=session, phase_summary=phase_summary)
    phase_summary = phase_metrics.calculate_phase_metrics(session, normalized)
    return replace(result, phase_summary=phase_summary)


def import_recording(
    path: Path,
    phase: str | None = None,
    analysis_metadata: AnalysisMetadata | None = None,
    *,
    mat_task: str | None = None,
) -> ImportResult:
    """Import one independent recording, using its content to select the reader."""
    annotation = AnalysisMetadata() if analysis_metadata is None else analysis_metadata
    if not isinstance(annotation, AnalysisMetadata):
        raise ValueError("Analysis metadata must be an AnalysisMetadata record.")
    if mat_task not in (None, "prl"):
        raise ValueError("MATLAB task must be PRL or unset.")
    if not path.is_file():
        return ImportResult(
            path,
            error=f"{path}: could not read a regular recording file. Check that it exists.",
            analysis_metadata=annotation,
        )
    if path.name.startswith("._"):
        return ImportResult(
            path,
            error="AppleDouble metadata is not a recording.",
            analysis_metadata=annotation,
        )
    is_mat = matlab.is_mat_file(path)
    if not is_mat and (path.suffix.lower() != ".mat" or MedPCReader().can_read(path)):
        return import_medpc_file(path, phase, annotation)
    try:
        mat = matlab.read_mat_recording(path)
        session = normalize_mat_session(mat, task=mat_task, phase=phase, filename=path.name)
        summary = phase_summary = None
        if mat_task == "prl":
            summary, phase_summary = calculate_prl_summaries(session, phase)
            phase_summary = replace(phase_summary, config=mat_phase_config(phase))
    except (OSError, ValueError) as exc:
        logger.warning(str(exc), extra={"path": path, "operation": "import_mat"})
        return ImportResult(path, error=str(exc), analysis_metadata=annotation)
    return ImportResult(
        path,
        session=session,
        summary=summary,
        phase_summary=phase_summary,
        mat_recording=mat,
        analysis_metadata=annotation,
    )


def reviewed_source_hashes(
    results: Mapping[Path, ImportResult], paths: Iterable[Path]
) -> dict[Path, str | None]:
    """Fingerprint each extracted primary, including partially read Med-PC sessions."""
    return {
        path: result.source_sha256
        for path in paths
        if (result := results.get(path)) is not None
        and (result.raw is not None or result.mat_recording is not None)
    }


def import_medpc_file(
    path: Path,
    phase: str | None = None,
    analysis_metadata: AnalysisMetadata | None = None,
    *,
    mat_task: str | None = None,
) -> ImportResult:
    """Retain raw extraction even when the program cannot be normalized.

    ``mat_task`` is accepted because the desktop import passes one task for the
    whole batch. Med-PC programs name themselves, so this argument is ignored.
    """
    del mat_task
    annotation = AnalysisMetadata() if analysis_metadata is None else analysis_metadata
    if not isinstance(annotation, AnalysisMetadata):
        raise ValueError("Analysis metadata must be an AnalysisMetadata record.")
    raw = None
    try:
        raw = MedPCReader().read(path)
        (session,) = PRLNormalizer().normalize(raw, path)
        summary, phase_summary = calculate_prl_summaries(session, phase)
    except (ValueError, OSError) as exc:
        logger.warning(str(exc), extra={"path": path, "operation": "import_medpc"})
        return ImportResult(path, raw=raw, error=str(exc), analysis_metadata=annotation)
    return ImportResult(
        path,
        raw=raw,
        session=session,
        summary=summary,
        phase_summary=phase_summary,
        analysis_metadata=annotation,
    )


def exported_mat_source(path: Path, result: ImportResult | None) -> Path:
    """Path written into MAT tables. Freshness checks keep the selected path.

    A symlink or a path containing ``..`` is recorded as its resolved target so
    sessions, event stores, and raw arrays share one identifier.
    """
    if result is not None and result.mat_recording is not None:
        return result.mat_recording.source_file
    return path


def resolved_mat_source_differs(selected: Path, recorded: Path, digest: str | None) -> bool:
    """Return whether ``selected`` is a different file from the reviewed MAT path.

    ``Path.resolve`` matches a symlink or a path containing ``..`` to the stored
    target. A path that resolves elsewhere and no longer has the reviewed bytes
    is a changed source, which source verification reports on its own.
    """
    if selected.expanduser().resolve() == recorded:
        return False
    if digest is None:
        return True
    from trial_cruncher.source_tracking import source_sha256

    try:
        return source_sha256(selected) == digest
    except OSError:
        return False


def validate_reviewed_result(result: ImportResult) -> None:
    """Require current session and phase interpretations for derived outputs."""
    session = result.session
    if session is None:
        raise ValueError("Session missing; re-import before analysis or export.")
    if session.metadata.get("format") == "tdt_mat" or result.mat_recording is not None:
        mat = result.mat_recording
        task = session.metadata.get("mat_task")
        if (
            mat is None
            or session.metadata.get("format") != "tdt_mat"
            or session.metadata.get("raw_mat") != mat.record()
            or mat.source_file != session.source_file
            or resolved_mat_source_differs(result.source_file, mat.source_file, mat.source_sha256)
            or result.raw is not None
            or task not in (None, "prl")
        ):
            raise ValueError("MAT recording metadata is inconsistent; re-import the recording.")
        if task != "prl":
            if result.summary is not None or result.phase_summary is not None:
                raise ValueError("MAT recording metadata is inconsistent; re-import the recording.")
            return
        phase = result.phase_summary
        if (
            result.summary is None
            or phase is None
            or session.metadata.get("normalizer_version") != MAT_NORMALIZER_VERSION
            or result.summary.definition_set != prl_metrics.DEFINITION_SET
            or result.summary.definition_version != prl_metrics.DEFINITION_VERSION
            or result.summary.eligibility_policy != prl_metrics.ELIGIBILITY_POLICY
            or tuple(m.name for m in result.summary.metrics) != tuple(prl_metrics.MAT_METRIC_LABELS)
            or any(
                m.definition_version != prl_metrics.DEFINITION_VERSION
                for m in result.summary.metrics
            )
            or phase.definition_set != phase_metrics.DEFINITION_SET
            or phase.definition_version != phase_metrics.DEFINITION_VERSION
            or phase.eligibility_policy != phase_metrics.POLICY
            or phase.config != mat_phase_config(phase.config.phase)
            or phase.source_file != session.source_file
            or phase.source_sha256 != mat.source_sha256
            or tuple(m.name for m in phase.metrics) != tuple(phase_metrics.METRIC_LABELS)
            or any(m.definition_version != phase.definition_version for m in phase.metrics)
        ):
            raise ValueError(
                "MATLAB PRL interpretation has changed; re-import before analysis or export."
            )
        return
    if result.summary is None:
        raise ValueError("Session metrics are missing; re-import before analysis or export.")
    if (
        session.metadata.get("normalizer_version") != NORMALIZER_VERSION
        or result.summary.definition_set != prl_metrics.DEFINITION_SET
        or result.summary.definition_version != prl_metrics.DEFINITION_VERSION
        or result.summary.eligibility_policy != prl_metrics.ELIGIBILITY_POLICY
        or tuple(m.name for m in result.summary.metrics) != tuple(prl_metrics.METRIC_LABELS)
        or any(
            m.definition_version != prl_metrics.DEFINITION_VERSION for m in result.summary.metrics
        )
    ):
        raise ValueError(
            "Session interpretation versions have changed; re-import before analysis or export."
        )
    phase = result.phase_summary
    if phase is None:
        raise ValueError("Phase results are missing; re-import before analysis or export.")
    if (
        phase.definition_set != phase_metrics.DEFINITION_SET
        or phase.definition_version != phase_metrics.DEFINITION_VERSION
        or phase.eligibility_policy != phase_metrics.POLICY
        or phase.config != phase_metrics.phase_config(phase.config.phase)
        or phase.source_file != session.source_file
        or phase.source_sha256 != session.metadata.get("raw_medpc", {}).get("source_sha256")
        or tuple(m.name for m in phase.metrics) != tuple(phase_metrics.METRIC_LABELS)
        or any(m.definition_version != phase.definition_version for m in phase.metrics)
    ):
        raise ValueError("Phase interpretation has changed; re-import before analysis or export.")
