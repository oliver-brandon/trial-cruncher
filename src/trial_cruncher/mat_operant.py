"""Score FR, EXT, and PR MATLAB sessions from TDT house-light and response stores.

The MAT file does not record the ratio, time-out, or session limits. Counts come
from store onsets. Time zero is the earliest house-light onset. Session duration
is the last house-light offset minus that onset, when an offset falls at or after
it. Offsets of the lever and reward stores are not extra presses.

Store names follow TDTbin2mat: a 4-character name usually keeps a trailing
underscore (``aHL_``). The bare name (``aHL``) is used only when the underscored
store is absent. Both forms together make that store ambiguous.

Channel ``a`` is animal 1 and channel ``b`` is animal 2. One-animal files use
channel ``a`` only. The ratio list below is the progressive-ratio step sequence
these rigs run. Breakpoint is the last completed step, indexed by the reward count.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass

from trial_cruncher.mat_prl import _finite_onsets, _resolve_store
from trial_cruncher.matlab import MatRecording
from trial_cruncher.models import Event, MetricResult, Session
from trial_cruncher.phase_metrics import phase_config

DEFINITION_SET = "mat-operant-session"
DEFINITION_VERSION = "1"
ELIGIBILITY_POLICY = "ttl-counts-v1"
NORMALIZER_VERSION = "operant-1"
TASKS = frozenset({"fr", "ext", "pr"})
# Last completed ratio for reward counts 1..17. Index 0 is the first reward.
PR_RATIOS = (1, 2, 3, 5, 8, 12, 18, 27, 40, 60, 90, 135, 200, 300, 450, 675, 1000)
EXT_REWARDS_REASON = "Extinction does not score rewards."
NO_BREAKPOINT_REASON = "No ratio was completed."

ACTIVE = "operant.active_presses"
INACTIVE = "operant.inactive_presses"
REWARDS = "operant.rewards"
DURATION = "operant.duration_s"
LATENCY = "operant.latency_to_first_active_s"
ACTIVE_RATE = "operant.active_presses_per_minute"
INACTIVE_RATE = "operant.inactive_presses_per_minute"
BREAKPOINT = "operant.breakpoint"

METRIC_LABELS = {
    ACTIVE: "Active presses",
    INACTIVE: "Inactive presses",
    REWARDS: "Rewards",
    DURATION: "Session duration (s)",
    LATENCY: "Latency to first active press (s)",
    ACTIVE_RATE: "Active presses/min",
    INACTIVE_RATE: "Inactive presses/min",
    BREAKPOINT: "Breakpoint",
}
METRIC_UNITS = {
    ACTIVE: "count",
    INACTIVE: "count",
    REWARDS: "count",
    DURATION: "seconds",
    LATENCY: "seconds",
    ACTIVE_RATE: "presses/min",
    INACTIVE_RATE: "presses/min",
    BREAKPOINT: "ratio",
}
# Blank on purpose. A missing value here is not an unavailable score.
EXPECTED_BLANK_REASONS = frozenset({EXT_REWARDS_REASON, NO_BREAKPOINT_REASON})
_EVENT_NAMES = {
    "active": "active_press",
    "inactive": "inactive_press",
    "reward": "reward",
}


@dataclass(frozen=True)
class OperantSummary:
    metrics: tuple[MetricResult, ...]
    definition_set: str = DEFINITION_SET
    definition_version: str = DEFINITION_VERSION
    eligibility_policy: str = ELIGIBILITY_POLICY

    def metric(self, name: str) -> MetricResult | None:
        return next((item for item in self.metrics if item.name == name), None)


def store_aliases(channel: str) -> dict[str, tuple[str, str]]:
    """Underscored TDT name first, then the bare name. ``channel`` is ``a`` or ``b``."""
    if channel not in ("a", "b"):
        raise ValueError("MATLAB animal channel must be a or b.")
    return {
        "house": (f"{channel}HL_", f"{channel}HL"),
        "reward": (f"{channel}Rw_", f"{channel}Rw"),
        "active": (f"{channel}RL_", f"{channel}RL"),
        "inactive": (f"{channel}LL_", f"{channel}LL"),
    }


def metric_names(task: str) -> tuple[str, ...]:
    names = (ACTIVE, INACTIVE, REWARDS, DURATION, LATENCY, ACTIVE_RATE, INACTIVE_RATE)
    if task == "pr":
        return (*names, BREAKPOINT)
    return names


def breakpoint_for(rewards: int | None) -> tuple[int | None, str | None]:
    """Last completed ratio. Zero rewards is blank, not a breakpoint of 0."""
    if rewards is None:
        return None, "Breakpoint needs a reward count."
    if rewards <= 0:
        return None, NO_BREAKPOINT_REASON
    if rewards > len(PR_RATIOS):
        return None, (f"Reward count {rewards} is past the last ratio ({PR_RATIOS[-1]}).")
    return PR_RATIOS[rewards - 1], None


def _metric(
    name: str, value: int | float | None, reasons: list[str], warnings: tuple[str, ...]
) -> MetricResult:
    return MetricResult(
        name,
        DEFINITION_VERSION,
        None if reasons else value,
        METRIC_UNITS[name],
        warnings=warnings,
        reasons=tuple(reasons),
    )


def _rate(count: int | None, duration: float | None) -> tuple[float | None, str | None]:
    if count is None:
        return None, "Press rate needs a press count."
    if duration is None:
        return None, "Press rate needs a session duration from the house light."
    if not math.isfinite(duration) or duration <= 0:
        return None, "Press rate needs a positive session duration."
    value = 60 * count / duration
    if not math.isfinite(value):
        return None, "Press rate cannot be represented as a finite number."
    return value, None


def score_operant_channel(
    recording: MatRecording,
    *,
    task: str,
    channel: str,
    phase: str | None,
    subject_id: str | None,
    filename: str,
    animal_index: int,
    file_task: str | None = None,
) -> tuple[Session, OperantSummary]:
    """Score one animal from one channel of stores. ``task`` is fr, ext, or pr."""
    if task not in TASKS:
        raise ValueError("MATLAB operant task must be FR, EXT, or PR.")
    aliases = store_aliases(channel)
    warnings = list(recording.warnings)
    if subject_id is None:
        warnings.append("Subject ID is blank. It was not taken from the filename.")
    parsed: dict[str, tuple[str, list[tuple[int, float]]]] = {}
    problems: dict[str, str] = {}
    stores: dict[str, str | None] = {}
    for role, names in aliases.items():
        # Extinction does not need a reward store. A missing one is not an error.
        reward_missing = role == "reward" and not any(name in recording.epocs for name in names)
        if task == "ext" and reward_missing:
            stores[role] = None
            continue
        name, epoc, problem = _resolve_store(recording.epocs, names)
        stores[role] = name
        if problem or epoc is None or name is None:
            problems[role] = problem or f"{names[0].rstrip('_')} is missing."
            continue
        times, problem = _finite_onsets(name, epoc)
        if problem:
            problems[role] = problem
            continue
        parsed[role] = (name, times)

    origin = None
    duration = None
    duration_reason = None
    house_offsets: list[float] = []
    if "house" in problems:
        duration_reason = problems["house"]
        warnings.append(problems["house"])
    elif "house" in parsed:
        _name, times = parsed["house"]
        if not times:
            duration_reason = "House light has no onset, so session time zero is unavailable."
            warnings.append(duration_reason)
        else:
            origin = min(time for _index, time in times)
            if len(times) > 1:
                warnings.append(
                    f"House light has {len(times)} onsets. Time zero is the earliest onset."
                )
            epoc = recording.epocs[parsed["house"][0]]
            if epoc.offsets is not None:
                offsets, problem = _finite_onsets(parsed["house"][0], _offset_view(epoc))
                if problem:
                    duration_reason = problem
                    warnings.append(problem)
                else:
                    house_offsets = [time for _index, time in offsets]
            if duration_reason is None:
                ends = [time for time in house_offsets if time >= origin]
                if not ends:
                    duration_reason = (
                        "House light has no offset at or after its onset, "
                        "so session duration is unavailable."
                    )
                    warnings.append(duration_reason)
                else:
                    duration = max(ends) - origin
                    if not math.isfinite(duration):
                        duration = None
                        duration_reason = "House-light duration exceeds the numeric range."
                        warnings.append(duration_reason)

    def count_of(role: str) -> tuple[int | None, str | None]:
        if role in problems:
            warnings.append(problems[role])
            return None, problems[role]
        if role not in parsed:
            return None, None
        return len(parsed[role][1]), None

    active, active_reason = count_of("active")
    inactive, inactive_reason = count_of("inactive")
    if task == "ext":
        rewards: int | None = None
        reward_reasons = [EXT_REWARDS_REASON]
        if "reward" in parsed and parsed["reward"][1]:
            warnings.append(
                f"Reward store {parsed['reward'][0]} has {len(parsed['reward'][1])} "
                "events. Extinction rewards stay blank."
            )
        if "reward" in problems:
            warnings.append(problems["reward"])
    else:
        rewards, reward_problem = count_of("reward")
        reward_reasons = [reward_problem] if reward_problem else []

    latency = None
    latency_reasons: list[str] = []
    if active_reason:
        latency_reasons.append(active_reason)
    elif origin is None:
        latency_reasons.append(duration_reason or "Latency needs a house-light onset as time zero.")
    elif active == 0:
        latency_reasons.append("No active press.")
    else:
        first = min(time for _index, time in parsed["active"][1])
        latency = first - origin
        if latency < 0:
            latency = None
            latency_reasons.append("First active press precedes the house-light onset.")
            warnings.append(latency_reasons[-1])
        elif not math.isfinite(latency):
            latency = None
            latency_reasons.append("Latency to the first active press is not finite.")

    active_rate, active_rate_reason = _rate(active, duration)
    inactive_rate, inactive_rate_reason = _rate(inactive, duration)
    values: list[tuple[str, int | float | None, list[str]]] = [
        (ACTIVE, active, [active_reason] if active_reason else []),
        (INACTIVE, inactive, [inactive_reason] if inactive_reason else []),
        (REWARDS, rewards, reward_reasons),
        (DURATION, duration, [duration_reason] if duration_reason else []),
        (LATENCY, latency, latency_reasons),
        (ACTIVE_RATE, active_rate, [active_rate_reason] if active_rate_reason else []),
        (
            INACTIVE_RATE,
            inactive_rate,
            [inactive_rate_reason] if inactive_rate_reason else [],
        ),
    ]
    if task == "pr":
        step, step_reason = breakpoint_for(rewards if not reward_reasons else None)
        values.append((BREAKPOINT, step, [step_reason] if step_reason else []))

    warning_tuple = tuple(dict.fromkeys(warnings))
    metrics = tuple(_metric(name, value, reasons, warning_tuple) for name, value, reasons in values)
    events = _events(parsed, origin, task)
    metadata = {
        "format": "tdt_mat",
        "program": {"fr": "FR", "ext": "EXT", "pr": "PR"}[task],
        "mat_task": task,
        "mat_file_task": file_task if file_task is not None else task,
        "mat_channel": channel,
        "mat_animal_index": animal_index,
        "normalizer_version": NORMALIZER_VERSION,
        "time_origin": "house light onset" if origin is not None else "unavailable",
        "time_unit": "seconds",
        "phase": phase_config(phase).phase,
        "raw_mat": recording.record(),
        "subject_filename": filename,
        "mat_stores": stores,
        "house_light_onset_s": origin,
        "operant_totals": {"active": active, "inactive": inactive, "rewards": rewards},
        "operant_ratio_list": list(PR_RATIOS) if task == "pr" else None,
    }
    session = Session(
        source_file=recording.source_file,
        subject_id=subject_id,
        session_id=channel,
        events=events,
        duration_s=duration,
        metadata=metadata,
        warnings=warning_tuple,
    )
    return session, OperantSummary(metrics)


def _offset_view(epoc):
    """Reuse onset validation for the offset vector."""
    from trial_cruncher.matlab import MatEpoc

    return MatEpoc(epoc.offsets, None, None)


def _events(
    parsed: Mapping[str, tuple[str, list[tuple[int, float]]]],
    origin: float | None,
    task: str,
) -> tuple[Event, ...]:
    roles = ("active", "inactive") if task == "ext" else ("active", "inactive", "reward")
    found = []
    for role in roles:
        if role not in parsed:
            continue
        store, times = parsed[role]
        for index, timestamp in times:
            relative = None if origin is None else timestamp - origin
            found.append(
                (
                    timestamp,
                    Event(
                        name=_EVENT_NAMES[role],
                        timestamp_s=relative,
                        raw_values={"array": store, "index": index, "value": timestamp},
                        attributes={"tdt_onset_s": timestamp},
                    ),
                )
            )
    found.sort(key=lambda item: (item[0], item[1].name))
    return tuple(event for _time, event in found)
