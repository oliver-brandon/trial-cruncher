"""Versioned tables of imported observations and previously calculated metrics."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

from trial_cruncher import __version__
from trial_cruncher.analysis_metadata import ANNOTATION_COLUMNS, AnalysisMetadata
from trial_cruncher.compact_results import (
    PHASE,
    SOURCE_FILE,
    SUBJECT,
    TRIALS_TO_CRITERION,
    encoded_flag,
    export_column,
)
from trial_cruncher.models import MetricResult, Session
from trial_cruncher.phase_metrics import METRIC_LABELS as PHASE_METRIC_LABELS
from trial_cruncher.phase_metrics import STRATEGIES, PhaseSummary
from trial_cruncher.prl_metrics import METRIC_LABELS, PRLSessionSummary

SCHEMA_VERSION = "9"
PROVENANCE_COLUMNS = (
    "schema_version",
    "application_version",
    SOURCE_FILE,
    "source_sha256",
    "source_file_header",
    SUBJECT,
    "session_id",
    "program",
    "reader_version",
    "normalizer_version",
    "time_origin",
    "time_unit",
    "warnings_json",
) + ANNOTATION_COLUMNS
SESSION_COLUMNS = (
    PROVENANCE_COLUMNS
    + (
        "duration_s",
        "head_entries_recorded",
        "latency_available",
        "summary_checks_json",
        "metadata_json",
    )
    + tuple(export_column(name) for name in METRIC_LABELS)
    + (
        "metric_definition_set",
        "metric_definition_version",
        "metric_policy",
        "metric_results_json",
        "metric_diagnostics_json",
    )
)
CHOICE_COLUMNS = PROVENANCE_COLUMNS + (
    "event_name",
    "source_array",
    "source_index",
    "source_line",
    "raw_value",
    "timestamp_s",
    "outcome_code",
    "Choice",
    "Outcome",
    "raw_values_json",
    "attributes_json",
    PHASE,
    "phase_error_classification",
    "phase_criterion_completed_here",
)
PHASE_COLUMNS = (
    PROVENANCE_COLUMNS
    + (
        PHASE,
        "phase_status",
        "phase_definition_set",
        "phase_definition_version",
        "phase_policy",
        "configuration_sha256",
        "configuration_json",
        "omission_count",
        "omission_count_basis",
        "valid_choice_count",
        "correct_choice_count",
        "incorrect_choice_count",
        "session_total_choices",
        "criterion_reached",
        TRIALS_TO_CRITERION,
        "criterion_source_index",
        "postcriterion_choice_count",
        "eligible_pair_count",
        "adjusted_regressive_numerator",
        "adjusted_regressive_denominator",
    )
    + tuple(export_column(name) for name in PHASE_METRIC_LABELS)
    + tuple(
        f"{name}_{suffix}"
        for name in STRATEGIES
        for suffix in ("numerator", "denominator", "undefined")
    )
    + (
        "metric_results_json",
        "metric_reason_codes_json",
        "source_diagnostics_json",
        "choice_storage_json",
    )
)


def json_text(value: Any) -> str:
    """Retain Decimal precision as strings; reject unsupported/nonfinite objects."""

    def encode(item: Any) -> str:
        if isinstance(item, Path | Decimal):
            return str(item)
        raise TypeError(f"Cannot export {type(item).__name__} as JSON.")

    return json.dumps(value, default=encode, ensure_ascii=False, allow_nan=False)


def _metric_record(metric: MetricResult) -> dict[str, Any]:
    """Serialize the immutable fields without recursively copying warnings and reasons."""
    return {
        "name": metric.name,
        "definition_version": metric.definition_version,
        "value": metric.value,
        "unit": metric.unit,
        "warnings": metric.warnings,
        "reasons": metric.reasons,
        "status": metric.status,
    }


def _provenance(session: Session, annotation: AnalysisMetadata | None = None) -> dict[str, Any]:
    metadata = session.metadata
    raw = metadata.get("raw_medpc") or metadata.get("raw_mat", {})
    return {
        "schema_version": SCHEMA_VERSION,
        "application_version": __version__,
        SOURCE_FILE: str(session.source_file),
        "source_sha256": raw.get("source_sha256"),
        "source_file_header": raw.get("headers", {}).get("File"),
        SUBJECT: session.subject_id,
        "session_id": session.session_id,
        "program": metadata.get("program"),
        "reader_version": raw.get("reader_version"),
        "normalizer_version": metadata.get("normalizer_version"),
        "time_origin": metadata.get("time_origin", raw.get("time_origin")),
        "time_unit": metadata.get("time_unit", raw.get("time_unit")),
        "warnings_json": json_text(session.warnings),
        **(annotation or AnalysisMetadata()).export_fields(),
    }


def _stored(mapping: Mapping | None, session: Session):
    """Prefer the per-animal key, then the one-session source path."""
    if mapping is None:
        return None
    animal_key = (session.source_file, session.session_id)
    if session.session_id and animal_key in mapping:
        return mapping[animal_key]
    return mapping.get(session.source_file)


def build_session_table(
    sessions: Sequence[Session],
    summaries: Mapping[Path, PRLSessionSummary] | None = None,
    annotations: Mapping[Path, AnalysisMetadata] | None = None,
) -> pd.DataFrame:
    rows = []
    for session in sessions:
        summary = _stored(summaries, session)
        metric_values = {export_column(name): None for name in METRIC_LABELS}
        if summary:
            metric_values.update(
                {export_column(metric.name): metric.value for metric in summary.metrics}
            )
        rows.append(
            {
                **_provenance(session, _stored(annotations, session)),
                "duration_s": session.duration_s,
                "head_entries_recorded": session.metadata.get("head_entries_recorded"),
                "latency_available": session.metadata.get("latency_available"),
                "summary_checks_json": json_text(session.metadata.get("summary_checks")),
                "metadata_json": json_text(session.metadata),
                **metric_values,
                "metric_definition_set": summary.definition_set if summary else None,
                "metric_definition_version": summary.definition_version if summary else None,
                "metric_policy": summary.eligibility_policy if summary else None,
                "metric_results_json": json_text(
                    [_metric_record(metric) for metric in summary.metrics]
                )
                if summary
                else None,
                "metric_diagnostics_json": json_text(asdict(summary.diagnostics))
                if summary is not None and getattr(summary, "diagnostics", None) is not None
                else None,
            }
        )
    # Object dtype prevents optional integer indices/codes from becoming floats.
    return pd.DataFrame(rows, columns=SESSION_COLUMNS, dtype=object)


def build_choice_table(
    sessions: Sequence[Session],
    phases: Mapping[Path, PhaseSummary] | None = None,
    annotations: Mapping[Path, AnalysisMetadata] | None = None,
) -> pd.DataFrame:
    rows = []
    for session in sessions:
        provenance = _provenance(session, _stored(annotations, session))
        source_fields = tuple(provenance[name] for name in PROVENANCE_COLUMNS)
        phase = phases.get(session.source_file) if phases is not None else None
        label = phase.config.phase if phase else None
        for ordinal, event in enumerate(session.events):
            if event.name != "choice":
                continue
            error_class = phase.choice_error_classes[ordinal] if phase else None
            reached = (
                ordinal + 1 == phase.diagnostics.criterion_choice_ordinal
                if phase and error_class is not None
                else None
            )
            raw = event.raw_values
            attrs = event.attributes
            rows.append(
                source_fields
                + (
                    event.name,
                    raw.get("array"),
                    raw.get("index"),
                    raw.get("line_number"),
                    raw.get("value"),
                    event.timestamp_s,
                    attrs.get("outcome_code"),
                    encoded_flag(attrs.get("correct")),
                    encoded_flag(attrs.get("rewarded")),
                    json_text(raw),
                    json_text(attrs),
                    label,
                    error_class,
                    reached,
                )
            )
    return pd.DataFrame(rows, columns=CHOICE_COLUMNS, dtype=object)


def build_phase_table(
    sessions: Sequence[Session],
    phases: Mapping[Path, PhaseSummary],
    summaries: Mapping[Path, PRLSessionSummary],
    annotations: Mapping[Path, AnalysisMetadata] | None = None,
) -> pd.DataFrame:
    rows = []
    for session in sessions:
        phase = _stored(phases, session)
        summary = _stored(summaries, session)
        if phase is None or summary is None:
            continue
        diagnostic = phase.diagnostics
        evidence = {
            key: value for key, value in asdict(diagnostic).items() if key != "adjusted_regressive"
        }
        evidence[TRIALS_TO_CRITERION] = evidence.pop("criterion_choice_ordinal")
        row = {
            **_provenance(session, _stored(annotations, session)),
            PHASE: phase.config.phase,
            "phase_status": phase.status,
            "phase_definition_set": phase.definition_set,
            "phase_definition_version": phase.definition_version,
            "phase_policy": phase.eligibility_policy,
            "configuration_sha256": phase.config.sha256,
            "configuration_json": json_text(asdict(phase.config)),
            "omission_count": 0,
            "omission_count_basis": (
                "MAT PRL: no missed-response omissions; "
                "an unrewarded press is a probabilistic reward omission"
                if session.metadata.get("format") == "tdt_mat"
                else "owner-confirmed no-omission protocol"
            ),
            **evidence,
            "session_total_choices": summary.metrics[0].value,
            "adjusted_regressive_numerator": diagnostic.adjusted_regressive.numerator,
            "adjusted_regressive_denominator": diagnostic.adjusted_regressive.denominator,
            **{export_column(metric.name): metric.value for metric in phase.metrics},
            "metric_results_json": json_text([_metric_record(m) for m in phase.metrics]),
            "metric_reason_codes_json": json_text(
                dict(zip(PHASE_METRIC_LABELS, phase.reason_codes, strict=True))
            ),
            "source_diagnostics_json": json_text(asdict(summary.diagnostics)),
            "choice_storage_json": json_text(session.metadata.get("choice_storage")),
        }
        for name, evidence in zip(STRATEGIES, phase.strategies, strict=True):
            row.update(
                {
                    f"{name}_numerator": evidence.numerator,
                    f"{name}_denominator": evidence.denominator,
                    f"{name}_undefined": evidence.undefined,
                }
            )
        rows.append(row)
    return pd.DataFrame(rows, columns=PHASE_COLUMNS, dtype=object)
