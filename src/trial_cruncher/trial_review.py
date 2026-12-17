"""Read-only PRL trial evidence shared by the batch and recording inspector."""

from typing import Any

from trial_cruncher.compact_results import (
    COLUMN_GUIDE,
    METRIC_EXPORT_COLUMNS,
    TRIALS_TO_CRITERION,
    data_reasons,
)
from trial_cruncher.phase_metrics import METRIC_LABELS as PHASE_LABELS
from trial_cruncher.phase_metrics import STRATEGIES, strategy_observation
from trial_cruncher.prl_metrics import MAT_RATE, MEDPC_RATE, SESSION_METRIC_LABELS
from trial_cruncher.processing import ImportResult

DEFAULT_WINDOW = 5
MAX_WINDOW = 100
CRITERION = "criterion_choice_ordinal"
ACCURACY = "prl.proportion_correct"
PHASE_ACCURACY = "prl.phase.proportion_correct"
ADJUSTED = "prl.phase.adjusted_regressive_error_proportion"
_LABELS = {
    **SESSION_METRIC_LABELS,
    **PHASE_LABELS,
    PHASE_ACCURACY: "Phase proportion correct",
    CRITERION: TRIALS_TO_CRITERION,
}


def metric_evidence(result: ImportResult) -> dict[str, dict[str, Any]]:
    """Summarize the reviewed counts without scanning a recording for every batch row."""
    summary, phase, session = result.summary, result.phase_summary, result.session
    if result.error or not summary or not phase or not session:
        return {}
    d = phase.diagnostics
    counts = {m.name: m.value for m in summary.metrics}
    total = counts["prl.choice_count"]
    ratios = {
        ACCURACY: (counts["prl.correct_choice_count"], total),
        PHASE_ACCURACY: (d.correct_choice_count, d.valid_choice_count),
        ADJUSTED: (d.adjusted_regressive.numerator, d.adjusted_regressive.denominator),
        **{
            name: (ratio.numerator, ratio.denominator)
            for name, ratio in zip(STRATEGIES, phase.strategies, strict=True)
        },
    }
    evidence = {}
    for metric in (*summary.metrics, *phase.metrics):
        key = metric.name
        column = METRIC_EXPORT_COLUMNS.get(key)
        explanation = COLUMN_GUIDE.get(column, _LABELS[key])
        fraction = ""
        if key == PHASE_ACCURACY:
            explanation = "Correct choices divided by recorded choices in the assigned phase."
        if key in ratios:
            numerator, denominator = ratios[key]
            if denominator is not None:
                fraction = f"{numerator}/{denominator}"
        if key in (MAT_RATE, MEDPC_RATE):
            clock = "last choice − first St1 cue + 5 s" if key == MAT_RATE else "Med-PC S"
            explanation = f"60 × recorded choices / seconds ({clock})."
            if total is not None and session.duration_s is not None:
                explanation = f"60 × {total} choices / {session.duration_s} s ({clock})."
        reason = " ".join(metric.reasons)
        evidence[key] = {
            "label": _LABELS[key],
            "column": column,
            "value": metric.value,
            "fraction": fraction,
            "pair": key in STRATEGIES,
            "description": explanation,
            "reason": reason,
        }
    evidence[CRITERION] = {
        "label": TRIALS_TO_CRITERION,
        "column": TRIALS_TO_CRITERION,
        "value": d.criterion_choice_ordinal,
        "fraction": "",
        "pair": False,
        "description": COLUMN_GUIDE[TRIALS_TO_CRITERION],
        "reason": data_reasons(result).get(TRIALS_TO_CRITERION, ""),
    }
    return evidence


def _contributions(result: ImportResult, index: int) -> dict[str, bool]:
    """For one eligible choice, true marks a hit and false a denominator-only trial."""
    phase = result.phase_summary
    events = result.session.events
    event = events[index]
    correct = event.attributes["correct"]
    rewarded = event.attributes["rewarded"]
    roles = {
        "prl.choice_count": True,
        "prl.correct_choice_count" if correct else "prl.incorrect_choice_count": True,
        "prl.rewarded_choice_count" if rewarded else "prl.unrewarded_choice_count": True,
        ACCURACY: correct,
    }
    rate = result.summary.rate
    if rate is not None and rate.value is not None:
        roles[rate.name] = True
    classification = phase.choice_error_classes[index]
    if classification is None:
        return roles
    roles[PHASE_ACCURACY] = correct
    if classification != "correct":
        roles[f"prl.phase.{classification}_errors"] = True
    criterion = phase.diagnostics.criterion_choice_ordinal
    if criterion is not None:
        if criterion - 3 <= index < criterion:
            roles[CRITERION] = True
        elif index >= criterion:
            roles[ADJUSTED] = classification == "regressive"
    if index + 1 < len(events):
        name, success = strategy_observation(event, events[index + 1])
        roles[name] = success
    return roles


def _source_label(result: ImportResult, index: int) -> str:
    raw = result.session.events[index].raw_values
    if result.mat_recording is not None:
        return f"{raw['array']}.onset({raw['store_index'] + 1}) · TDT clock"
    return f"C[{raw['index']}] · line {raw['line_number']} · task clock"


def timeline_page(
    result: ImportResult, offset: int, limit: int, window: int = DEFAULT_WINDOW
) -> dict[str, Any]:
    """Project a bounded page. Windows and transitions may cross its display edges."""
    if type(window) is not int or not 1 <= window <= MAX_WINDOW:
        raise ValueError(f"Rolling window must be between 1 and {MAX_WINDOW} choices.")
    evidence = metric_evidence(result)
    if not evidence:
        return {}
    phase, session = result.phase_summary, result.session
    count = result.summary.metrics[0]
    if count.value is None:
        return {"message": "Timeline withheld. " + " ".join(count.reasons)}
    if count.value == 0:
        return {"message": "No recorded choices in this session."}

    events = session.events
    end = min(offset + limit, len(events))
    start = max(0, offset - window + 1)
    running = sum(event.attributes["correct"] for event in events[start:offset])
    points = []
    for index in range(offset, end):
        event = events[index]
        running += event.attributes["correct"]
        if index - window >= start:
            running -= events[index - window].attributes["correct"]
        full = index + 1 >= window
        points.append(
            {
                "trial": index + 1,
                "correct": event.attributes["correct"],
                "rewarded": event.attributes["rewarded"],
                "time": event.timestamp_s,
                "source": _source_label(result, index),
                "classification": phase.choice_error_classes[index],
                "rolling": running / window if full else None,
                "rolling_correct": running if full else None,
                "roles": _contributions(result, index),
            }
        )
    return {
        "points": points,
        "metrics": evidence,
        "window": window,
        "max_window": MAX_WINDOW,
        "criterion": phase.diagnostics.criterion_choice_ordinal,
        "phase": phase.config.phase,
    }


def evidence_hint(result: ImportResult, metric_id: str) -> str:
    """Bound the trial list in a tooltip; the inspector pages through the full sequence."""
    item = metric_evidence(result).get(metric_id)
    if not item:
        return ""
    lines = [item["label"], item["description"]]
    if item["fraction"]:
        lines.append(f"Numerator / denominator: {item['fraction']}")
    if item["reason"]:
        lines.append(item["reason"])
    if item["value"] is None:
        return "\n".join(lines)
    hits, eligible = [], []
    total = len(result.session.events)
    for index in range(min(total, 100)):
        role = _contributions(result, index).get(metric_id)
        if role is None:
            continue
        label = f"{index + 1}→{index + 2}" if item["pair"] else str(index + 1)
        eligible.append(label)
        if role:
            hits.append(label)
    if total > 100:
        lines.append("First 100 trials shown. Open Trials for later pages.")
    if item["pair"]:
        lines.append("Eligible pairs: " + (", ".join(eligible) or "None"))
    lines.append(
        ("Successful pairs: " if item["pair"] else "Contributing trials: ")
        + (", ".join(hits) or "None")
    )
    return "\n".join(lines)
