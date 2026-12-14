"""Concise per-recording results derived from reviewed import snapshots."""

from collections.abc import Iterator

from trial_cruncher.mat_operant import METRIC_LABELS as OPERANT_LABELS
from trial_cruncher.models import MetricResult, Session
from trial_cruncher.prl_metrics import MAT_RATE, MEDPC_RATE
from trial_cruncher.processing import AnimalScore, ImportResult

type Cell = str | int | float | None

SOURCE_FILE = "Source file"
SUBJECT = "ID"
PHASE = "Phase"
TREATMENT = "Treatment"
CHOICE = "Choice"
OUTCOME = "Outcome"
INCLUSION = "Inclusion"
INCLUSION_REASON = "Inclusion reason"
TRIALS_TO_CRITERION = "Trials to criterion"

COLUMN_GUIDE = {
    "ID": (
        "Subject ID. Med-PC uses the Subject header. "
        "MATLAB PRL uses the filename text before the first underscore."
    ),
    "Phase": "Phase assigned when imported.",
    "Treatment": "Manually assigned condition or treatment.",
    "Proportion correct": "Correct recorded choices divided by recorded choices.",
    "Perseverative errors": "Incorrect choices before the first run of three correct choices.",
    "Regressive errors": "Incorrect choices after the criterion.",
    "Adjusted regressive proportion": "Regressive errors divided by postcriterion choices.",
    "Win-stay correct": "Probability of staying after a rewarded correct choice.",
    "Lose-shift correct": "Probability of shifting after an unrewarded correct choice.",
    "Win-stay incorrect": "Probability of staying after a rewarded incorrect choice.",
    "Lose-shift incorrect": "Probability of shifting after an unrewarded incorrect choice.",
    "Trials to criterion": (
        "Trial number completing the first run of three consecutive correct choices."
    ),
    "Trials/min": (
        "Whole-session rate: 60 × recorded choices / task duration in seconds. "
        "Med-PC duration is S. MATLAB duration is last press minus first cue plus 5 seconds."
    ),
}
# Phase and PRL views keep this set. Operant columns are appended for every batch.
PRL_DATA_COLUMNS = tuple(COLUMN_GUIDE)
_OPERANT_GUIDE = {
    "Active presses": (
        "Active lever or nosepoke onsets (aRL or bRL). Time zero is house-light onset."
    ),
    "Inactive presses": "Inactive lever or nosepoke onsets (aLL or bLL).",
    "Rewards": "Reward onsets (aRw or bRw). Blank for extinction, not zero.",
    "Session duration (s)": "Last house-light offset minus the earliest house-light onset.",
    "Latency to first active press (s)": "First active onset minus house-light onset.",
    "Active presses/min": "60 × active presses / session duration.",
    "Inactive presses/min": "60 × inactive presses / session duration.",
    "Breakpoint": "Last completed progressive-ratio step, from the reward count. Blank when none.",
}
COLUMN_GUIDE = {**COLUMN_GUIDE, **_OPERANT_GUIDE}
DATA_COLUMNS = tuple(COLUMN_GUIDE)
# Same header on every batch. File type never inserts or drops it.
DATA_EXPORT_COLUMNS = (*DATA_COLUMNS, SOURCE_FILE)


_METRIC_NAMES = {
    "Proportion correct": "prl.proportion_correct",
    "Perseverative errors": "prl.phase.perseverative_errors",
    "Regressive errors": "prl.phase.regressive_errors",
    "Adjusted regressive proportion": "prl.phase.adjusted_regressive_error_proportion",
    "Win-stay correct": "prl.phase.win_stay_correct",
    "Lose-shift correct": "prl.phase.lose_shift_correct",
    "Win-stay incorrect": "prl.phase.win_stay_incorrect",
    "Lose-shift incorrect": "prl.phase.lose_shift_incorrect",
    "Trials/min": MEDPC_RATE,
}
# Compact display names for detailed columns that repeat a Data-sheet fact.
# Phase proportion correct is a different fact and keeps its metric ID.
METRIC_EXPORT_COLUMNS = {metric: column for column, metric in _METRIC_NAMES.items()}
METRIC_EXPORT_COLUMNS[MAT_RATE] = "Trials/min"
EXPORT_COLUMN_NAMES = {
    "source_file": SOURCE_FILE,
    "subject_id": SUBJECT,
    "analysis_condition": TREATMENT,
    "condition": TREATMENT,
    "phase": PHASE,
    "analysis_inclusion_status": INCLUSION,
    "inclusion": INCLUSION,
    "analysis_inclusion_reason": INCLUSION_REASON,
    "inclusion_reason": INCLUSION_REASON,
    "correct": CHOICE,
    "rewarded": OUTCOME,
    "criterion_choice_ordinal": TRIALS_TO_CRITERION,
    **METRIC_EXPORT_COLUMNS,
}


def export_column(name: str) -> str:
    """Return the compact header when detailed used another name for this fact."""
    return EXPORT_COLUMN_NAMES.get(name, name)


def encoded_flag(value: object) -> int | None:
    """Encode a decoded boolean as 1 or 0. Leave missing values blank."""
    return int(value) if type(value) is bool else None


_NOT_PRL = (
    "This session was scored from MATLAB house-light and response stores. "
    "PRL choice metrics do not apply."
)
_OPERANT_COLUMNS = {label: name for name, label in OPERANT_LABELS.items()}


def _metrics(result: ImportResult, animal: AnimalScore | None) -> dict[str, MetricResult]:
    if animal is not None and animal.prl_summary is not None:
        phase = animal.phase_summary.metrics if animal.phase_summary else ()
        return {metric.name: metric for metric in (*animal.prl_summary.metrics, *phase)}
    if animal is not None and animal.summary is not None:
        return {metric.name: metric for metric in animal.summary.metrics}
    session = result.summary.metrics if result.summary else ()
    phase = result.phase_summary.metrics if result.phase_summary else ()
    return {metric.name: metric for metric in (*session, *phase)}


def _selected_animal(result: ImportResult, animal: AnimalScore | None) -> AnimalScore | None:
    if animal is not None:
        return animal
    return result.animal_scores[0] if result.animal_scores else None


def data_values(result: ImportResult, animal: AnimalScore | None = None) -> tuple[Cell, ...]:
    """Return stored values in display order, without recalculating metrics.

    ``animal`` selects one subject from a two-animal MATLAB file. The default
    is the first subject, which is the file-level session.
    """
    chosen = _selected_animal(result, animal)
    metrics = _metrics(result, chosen)
    phase = (
        chosen.phase_summary
        if chosen is not None and chosen.prl_summary is not None
        else None
        if chosen is not None
        else result.phase_summary
    )
    session = chosen.session if chosen is not None else result.session
    treatment = (
        chosen.analysis_metadata.condition
        if chosen is not None
        else result.analysis_metadata.condition
    )
    values: dict[str, Cell] = {
        "ID": session.subject_id if session else None,
        "Phase": session.metadata.get("phase") if chosen is not None else result.imported_phase,
        "Treatment": treatment,
        "Trials to criterion": phase.diagnostics.criterion_choice_ordinal if phase else None,
    }
    for column, name in _METRIC_NAMES.items():
        if (
            column == "Trials/min"
            and result.mat_recording is not None
            and (chosen is None or chosen.prl_summary is not None)
        ):
            name = MAT_RATE
        metric = metrics.get(name)
        values[column] = metric.value if metric else None
    for column, name in _OPERANT_COLUMNS.items():
        metric = metrics.get(name)
        values[column] = metric.value if metric else None
    return tuple(values[column] for column in DATA_COLUMNS)


def _prl_reasons(result: ImportResult, animal: AnimalScore) -> dict[str, str]:
    metrics = _metrics(result, animal)
    reasons: dict[str, str] = {}
    for column, name in _METRIC_NAMES.items():
        if column == "Trials/min":
            name = MAT_RATE
        metric = metrics.get(name)
        if metric is None or metric.value is None:
            reasons[column] = (
                "; ".join(metric.reasons) if metric and metric.reasons else "Metric unavailable."
            )
    phase = animal.phase_summary
    if phase is None or phase.diagnostics.criterion_choice_ordinal is None:
        reasons["Trials to criterion"] = (
            "Criterion of three consecutive correct choices was not reached."
            if phase is not None and phase.diagnostics.criterion_reached is False
            else "; ".join(phase.metrics[0].reasons)
            if phase is not None and phase.metrics[0].reasons
            else "Criterion unavailable."
        )
    return reasons


def data_reasons(result: ImportResult, animal: AnimalScore | None = None) -> dict[str, str]:
    """Explain unavailable values independently for each displayed column."""
    from trial_cruncher.mat_prl import CHOOSE_TASK

    chosen = _selected_animal(result, animal)
    task = result.session.metadata.get("mat_task") if result.session else None
    if chosen is not None and chosen.prl_summary is not None:
        reasons = _prl_reasons(result, chosen)
        for column in _OPERANT_COLUMNS:
            reasons[column] = "This animal was scored as PRL."
        return reasons
    if chosen is not None:
        reasons = dict.fromkeys((*_METRIC_NAMES, TRIALS_TO_CRITERION), _NOT_PRL)
        metrics = _metrics(result, chosen)
        for column, name in _OPERANT_COLUMNS.items():
            metric = metrics.get(name)
            if metric is not None and metric.value is None:
                reasons[column] = "; ".join(metric.reasons) or "Metric unavailable."
        return reasons
    if result.mat_recording is not None and result.summary is None and result.phase_summary is None:
        if task == "prl":
            message = "MATLAB PRL metrics are unavailable; re-import the recording."
        else:
            message = CHOOSE_TASK
        return dict.fromkeys((*_METRIC_NAMES, TRIALS_TO_CRITERION), message)
    metrics = _metrics(result, None)
    reasons: dict[str, str] = {}
    for column, name in _METRIC_NAMES.items():
        if column == "Trials/min" and result.mat_recording is not None:
            name = MAT_RATE
        metric = metrics.get(name)
        if metric is None:
            reasons[column] = result.error or "Metric unavailable; import the recording."
        elif metric.value is None:
            reasons[column] = "; ".join(metric.reasons) or "Metric unavailable."
    phase = result.phase_summary
    if phase is None:
        reasons["Trials to criterion"] = result.error or "Phase results unavailable."
    elif phase.diagnostics.criterion_choice_ordinal is None:
        if phase.diagnostics.criterion_reached is False:
            reasons["Trials to criterion"] = (
                "Criterion of three consecutive correct choices was not reached."
            )
        else:
            reasons["Trials to criterion"] = (
                "; ".join(phase.metrics[0].reasons) or "Criterion unavailable."
            )
    return reasons


def trial_values(session: Session) -> Iterator[tuple[int, int | None, int | None]]:
    """Yield recorded choices in order, keeping undecodable outcomes missing."""
    choices = (event for event in session.events if event.name == "choice")
    for ordinal, event in enumerate(choices, 1):
        correct = event.attributes.get("correct")
        rewarded = event.attributes.get("rewarded")
        yield (ordinal, encoded_flag(correct), encoded_flag(rewarded))
