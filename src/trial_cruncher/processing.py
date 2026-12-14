"""Single-file import results, independent of the desktop interface."""

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from trial_cruncher import matlab, phase_metrics, prl_metrics
from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.mat_animals import FileAnimals, effective_task
from trial_cruncher.mat_names import parse_mat_filename
from trial_cruncher.mat_operant import (
    DEFINITION_SET as OPERANT_SET,
)
from trial_cruncher.mat_operant import (
    DEFINITION_VERSION as OPERANT_VERSION,
)
from trial_cruncher.mat_operant import (
    ELIGIBILITY_POLICY as OPERANT_POLICY,
)
from trial_cruncher.mat_operant import (
    NORMALIZER_VERSION as OPERANT_NORMALIZER_VERSION,
)
from trial_cruncher.mat_operant import (
    OperantSummary,
    metric_names,
    score_operant_channel,
)
from trial_cruncher.mat_prl import NORMALIZER_VERSION as MAT_NORMALIZER_VERSION
from trial_cruncher.mat_prl import mat_phase_config, normalize_mat_session
from trial_cruncher.medpc import MedPCData, MedPCReader
from trial_cruncher.medpc_session import MedPCDisplay, interpret_display
from trial_cruncher.models import Session
from trial_cruncher.phase_metrics import PhaseSummary, calculate_prl_summaries
from trial_cruncher.prl import NORMALIZER_VERSION, PRLNormalizer
from trial_cruncher.prl_metrics import PRLSessionSummary

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AnimalScore:
    """One subject scored from a MATLAB file. A two-animal file has two of these."""

    session: Session
    summary: OperantSummary | None
    analysis_metadata: AnalysisMetadata
    prl_summary: PRLSessionSummary | None = None
    phase_summary: PhaseSummary | None = None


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
    medpc_display: MedPCDisplay | None = None
    animal_scores: tuple[AnimalScore, ...] = ()

    @property
    def display_only(self) -> bool:
        return self.medpc_display is not None and self.session is None and self.error is None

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


def _annotation_for(base: AnalysisMetadata, treatment: str | None) -> AnalysisMetadata:
    if treatment == base.condition:
        return base
    return AnalysisMetadata(treatment, base.included, base.inclusion_reason)


def import_recording(
    path: Path,
    phase: str | None = None,
    analysis_metadata: AnalysisMetadata | None = None,
    *,
    mat_task: str | None = None,
    animals: FileAnimals | None = None,
) -> ImportResult:
    """Import one independent recording, using its content to select the reader."""
    annotation = AnalysisMetadata() if analysis_metadata is None else analysis_metadata
    if not isinstance(annotation, AnalysisMetadata):
        raise ValueError("Analysis metadata must be an AnalysisMetadata record.")
    if animals is not None and not isinstance(animals, FileAnimals):
        raise ValueError("MATLAB animal labels must be a FileAnimals record.")
    if mat_task not in (None, "prl", "fr", "ext", "pr"):
        raise ValueError("MATLAB task must be PRL, FR, EXT, PR, or unset.")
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
        count = animals.count if animals is not None else 1
        tasks = [effective_task(mat_task, animals, index) for index in range(count)]
        if any(item in ("fr", "ext", "pr") for item in tasks):
            if any(item == "prl" for item in tasks):
                return _import_mixed(path, mat, mat_task, phase, annotation, animals)
            return _import_operant(path, mat, mat_task, phase, annotation, animals)
        labels = animals.labels if animals is not None else None
        use_name = labels is None
        subject = None if use_name else labels[0].subject_id
        if animals is not None and (animals.count == 2 or "0.phase" in animals.edited):
            phase = animals.labels[0].phase
        if animals is not None and (animals.count == 2 or "0.treatment" in animals.edited):
            annotation = _annotation_for(annotation, animals.labels[0].treatment)
        # CL1/IL1/Pe1 are not split by animal. Two PRL animals stay one session.
        scored_as = "prl" if tasks and all(item == "prl" for item in tasks) else mat_task
        session = normalize_mat_session(
            mat,
            task=scored_as,
            phase=phase,
            filename=path.name,
            subject_id=subject,
            subject_from_name=use_name,
        )
        if animals is not None and animals.count == 2 and scored_as == "prl":
            session = replace(
                session,
                warnings=session.warnings
                + (
                    "PRL scores one session from CL1, IL1, and Pe1. "
                    "The second animal in this file was not scored.",
                ),
            )
        summary = phase_summary = None
        if scored_as == "prl":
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


def _animal_phase(animals, index, phase):
    count = animals.count if animals is not None else 1
    label = animals.labels[index] if animals is not None else None
    if animals is not None and (count == 2 or f"{index}.phase" in animals.edited):
        return label.phase
    return phase


def _animal_treatment(animals, index, annotation):
    count = animals.count if animals is not None else 1
    if animals is not None and (count == 2 or f"{index}.treatment" in animals.edited):
        return animals.labels[index].treatment
    return annotation.condition


def _labels_for(path, animals):
    count = animals.count if animals is not None else 1
    if animals is not None:
        return animals.labels
    return parse_mat_filename(path.name, animals=count)


def _score_prl_animal(mat, path, animals, index, phase, annotation, file_task):
    label = _labels_for(path, animals)[index]
    animal_phase = _animal_phase(animals, index, phase)
    treatment = _animal_treatment(animals, index, annotation)
    subject_from_name = animals is None
    session = normalize_mat_session(
        mat,
        task="prl",
        phase=animal_phase,
        filename=path.name,
        subject_id=None if subject_from_name else label.subject_id,
        subject_from_name=subject_from_name,
    )
    channel = "ab"[index]
    session = replace(
        session,
        session_id=channel,
        metadata={
            **session.metadata,
            "mat_channel": channel,
            "mat_animal_index": index,
            "mat_file_task": file_task,
        },
    )
    summary, phase_summary = calculate_prl_summaries(session, animal_phase)
    phase_summary = replace(phase_summary, config=mat_phase_config(animal_phase))
    return AnimalScore(
        session,
        None,
        _annotation_for(annotation, treatment),
        prl_summary=summary,
        phase_summary=phase_summary,
    )


def _import_operant(path, mat, task, phase, annotation, animals):
    """Score channel a, and channel b when the file is marked as two animals.

    Each animal uses its own task when a two-animal file overrides the file task.
    """
    labels = _labels_for(path, animals)
    scores = []
    for index, label in enumerate(labels):
        animal_task = effective_task(task, animals, index)
        if animal_task not in ("fr", "ext", "pr"):
            raise ValueError("Each scored animal needs an FR, EXT, or PR task.")
        session, summary = score_operant_channel(
            mat,
            task=animal_task,
            channel="ab"[index],
            phase=_animal_phase(animals, index, phase),
            subject_id=label.subject_id,
            filename=path.name,
            animal_index=index,
            file_task=task,
        )
        scores.append(
            AnimalScore(
                session,
                summary,
                _annotation_for(annotation, _animal_treatment(animals, index, annotation)),
            )
        )
    first = scores[0]
    return ImportResult(
        path,
        session=first.session,
        analysis_metadata=first.analysis_metadata,
        mat_recording=mat,
        animal_scores=tuple(scores),
    )


def _import_mixed(path, mat, task, phase, annotation, animals):
    """Score a two-animal file whose animals do not share one protocol."""
    scores = []
    for index in range(animals.count):
        animal_task = effective_task(task, animals, index)
        if animal_task == "prl":
            scores.append(_score_prl_animal(mat, path, animals, index, phase, annotation, task))
        elif animal_task in ("fr", "ext", "pr"):
            label = animals.labels[index]
            session, summary = score_operant_channel(
                mat,
                task=animal_task,
                channel="ab"[index],
                phase=_animal_phase(animals, index, phase),
                subject_id=label.subject_id,
                filename=path.name,
                animal_index=index,
                file_task=task,
            )
            scores.append(
                AnimalScore(
                    session,
                    summary,
                    _annotation_for(annotation, _animal_treatment(animals, index, annotation)),
                )
            )
        else:
            raise ValueError("Choose a MATLAB task for each animal before import.")
    first = scores[0]
    return ImportResult(
        path,
        session=first.session,
        analysis_metadata=first.analysis_metadata,
        mat_recording=mat,
        animal_scores=tuple(scores),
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
    animals: FileAnimals | None = None,
) -> ImportResult:
    """Retain raw extraction even when the program cannot be normalized.

    ``mat_task`` and ``animals`` are accepted because the desktop import passes
    one MATLAB setup for the whole batch. Med-PC programs name themselves, so
    these arguments are ignored.
    """
    del mat_task, animals
    annotation = AnalysisMetadata() if analysis_metadata is None else analysis_metadata
    if not isinstance(annotation, AnalysisMetadata):
        raise ValueError("Analysis metadata must be an AnalysisMetadata record.")
    raw = None
    try:
        raw = MedPCReader().read(path)
        display = interpret_display(raw)
        if display is not None:
            reported = set(raw["warnings"])
            for warning in display.warnings:
                if warning not in reported:
                    logger.warning(warning, extra={"path": path, "operation": "import_medpc"})
            return ImportResult(path, raw=raw, medpc_display=display, analysis_metadata=annotation)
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


def _validate_operant_animal(animal: AnimalScore, mat, task: str) -> None:
    session = animal.session
    summary = animal.summary
    expected = metric_names(task)
    if (
        summary is None
        or animal.prl_summary is not None
        or session.metadata.get("mat_task") != task
        or session.metadata.get("normalizer_version") != OPERANT_NORMALIZER_VERSION
        or session.metadata.get("raw_mat") != mat.record()
        or session.source_file != mat.source_file
        or summary.definition_set != OPERANT_SET
        or summary.definition_version != OPERANT_VERSION
        or summary.eligibility_policy != OPERANT_POLICY
        or tuple(metric.name for metric in summary.metrics) != expected
        or any(metric.definition_version != OPERANT_VERSION for metric in summary.metrics)
    ):
        raise ValueError(
            "MATLAB operant interpretation has changed; re-import before analysis or export."
        )


def _validate_prl_animal(animal: AnimalScore, mat) -> None:
    session = animal.session
    summary = animal.prl_summary
    phase = animal.phase_summary
    if (
        animal.summary is not None
        or summary is None
        or phase is None
        or session.metadata.get("mat_task") != "prl"
        or session.metadata.get("normalizer_version") != MAT_NORMALIZER_VERSION
        or session.metadata.get("raw_mat") != mat.record()
        or summary.definition_set != prl_metrics.DEFINITION_SET
        or summary.definition_version != prl_metrics.DEFINITION_VERSION
        or tuple(metric.name for metric in summary.metrics) != tuple(prl_metrics.MAT_METRIC_LABELS)
        or phase.config != mat_phase_config(phase.config.phase)
        or phase.source_file != session.source_file
        or phase.source_sha256 != mat.source_sha256
    ):
        raise ValueError(
            "MATLAB PRL interpretation has changed; re-import before analysis or export."
        )


def _validate_scored_animals(result: ImportResult, mat) -> None:
    if result.summary is not None or result.phase_summary is not None or not result.animal_scores:
        raise ValueError("MATLAB animal scores are inconsistent; re-import the recording.")
    if result.session != result.animal_scores[0].session:
        raise ValueError("MATLAB animal scores are inconsistent; re-import the recording.")
    channels = []
    for animal in result.animal_scores:
        task = animal.session.metadata.get("mat_task")
        if task in ("fr", "ext", "pr"):
            _validate_operant_animal(animal, mat, task)
        elif task == "prl":
            _validate_prl_animal(animal, mat)
        else:
            raise ValueError("MATLAB animal scores are inconsistent; re-import the recording.")
        channels.append(animal.session.metadata.get("mat_channel"))
    if channels not in (["a"], ["a", "b"]):
        raise ValueError("MATLAB animal scores are inconsistent; re-import the recording.")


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
            or task not in (None, "prl", "fr", "ext", "pr")
        ):
            raise ValueError("MAT recording metadata is inconsistent; re-import the recording.")
        if result.animal_scores:
            _validate_scored_animals(result, mat)
            return
        if task in ("fr", "ext", "pr"):
            raise ValueError("MATLAB animal scores are inconsistent; re-import the recording.")
        if task != "prl":
            if (
                result.summary is not None
                or result.phase_summary is not None
                or result.animal_scores
            ):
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
