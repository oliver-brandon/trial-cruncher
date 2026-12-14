"""Map a user-selected MATLAB PRL session onto the shared choice-event model.

The MAT file does not record whether the boxes ran PRL or FR. The caller passes
that choice. FR store names are not interpreted here.
"""

import math
from collections.abc import Mapping

from trial_cruncher.matlab import MatEpoc, MatRecording
from trial_cruncher.models import Event, Session
from trial_cruncher.phase_metrics import PhaseConfig, phase_config
from trial_cruncher.prl import CHOICE_OUTCOMES

NORMALIZER_VERSION = "2"
TASKS = frozenset({"prl", "fr", "ext", "pr"})
# TDTbin2mat names a 4-character epoc store with its trailing underscore.
# Bare names are accepted when the underscored store is absent.
STORE_ALIASES = {
    "correct": ("CL1_", "CL1"),
    "incorrect": ("IL1_", "IL1"),
    "reward": ("Pe1_", "Pe1"),
}
# Real TDT files place Pe1 very near the lever press, but not on the same
# timestamp. A reward matches a press when it falls in this inclusive window,
# measured in seconds as (allowed before the press, allowed after the press).
# The early side covers float jitter only. The late side is the confirmed gap.
PE1_MATCH_WINDOW_S = (0.001, 0.1)
# Opposite-lever presses this close cannot be ordered. This is not the reward window.
PRESS_ORDER_TIE_S = 0.001
CHOOSE_TASK = (
    "Choose PRL, FR, EXT, or PR for this MATLAB file. The file does not record which "
    "task was run, so metrics were not calculated."
)
FR_UNSUPPORTED = (
    "FR, EXT, and PR MATLAB scores use the house-light and response stores, not CL1, IL1, and Pe1."
)
_CODE = {outcome: code for code, outcome in CHOICE_OUTCOMES.items()}


def mat_phase_config(phase: str | None) -> PhaseConfig:
    """Same phase label rules, with the MATLAB press-sequence profile recorded."""
    base = phase_config(phase)
    return PhaseConfig(
        base.phase,
        base.assignment_source,
        base.version,
        "mat-prl-press-sequence-v2",
        "2026-12-03",
        (
            "User selected PRL. Deduplicated CL1 and IL1 presses in time order define choices. "
            f"A Pe1 onset from {PE1_MATCH_WINDOW_S[0]:g} s before through "
            f"{PE1_MATCH_WINDOW_S[1]:g} s after a press marks that press rewarded. "
            "Each Pe1 matches at most one press, the nearest one. "
            "There are no missed-response omissions. "
            "The three-correct criterion is the Med-PC PRL rule."
        ),
    )


def subject_from_filename(filename: str) -> tuple[str | None, str | None]:
    """Subject ID is the filename text before the first underscore."""
    stem = filename[:-4] if filename.lower().endswith(".mat") else filename
    prefix, _separator, _rest = stem.partition("_")
    if not prefix.strip() or prefix != prefix.strip():
        return None, (
            "Subject ID is missing: the filename has no text before the first underscore."
        )
    return prefix, None


def _resolve_store(
    epocs: Mapping[str, MatEpoc], aliases: tuple[str, ...]
) -> tuple[str | None, MatEpoc | None, str | None]:
    present = [name for name in aliases if name in epocs]
    label = aliases[0].rstrip("_")
    if len(present) > 1:
        return None, None, f"{label} is stored as both {present[0]} and {present[1]}."
    if not present:
        return None, None, f"{label} is missing. Expected event store {aliases[0]} or {aliases[1]}."
    name = present[0]
    epoc = epocs[name]
    if epoc.onsets is None:
        return name, None, f"{label} is missing onset timestamps in {name}."
    return name, epoc, None


def _finite_onsets(store: str, epoc: MatEpoc) -> tuple[list[tuple[int, float]], str | None]:
    times = []
    for index, raw in enumerate(epoc.onsets.tolist()):
        value = float(raw)
        if not math.isfinite(value):
            return [], f"{store} onset {index} is not a finite timestamp."
        times.append((index, value))
    return times, None


def pe1_window_text() -> str:
    """Auditable description of ``PE1_MATCH_WINDOW_S``."""
    before, after = PE1_MATCH_WINDOW_S
    return f"{before:g} s before through {after:g} s after the press"


def _within_edge_window(first: float, second: float) -> bool:
    # Inputs are sorted. Adding the tolerance before comparison includes the
    # endpoint without subtracting nearly equal floating-point timestamps.
    return second <= first + PRESS_ORDER_TIE_S


def _in_reward_window(press_s: float, reward_s: float) -> bool:
    before, after = PE1_MATCH_WINDOW_S
    return press_s - before <= reward_s <= press_s + after


def _assign_rewards(
    presses: list[tuple[float, bool, int, str]], rewards: list[tuple[int, float]]
) -> tuple[list[bool], list[str]]:
    """Match each Pe1 to at most one press: the nearest press in the window.

    An equal distance goes to the later press, so an earlier press cannot take a
    reward that is as close to a later press.
    """
    rewarded = [False] * len(presses)
    notes: list[str] = []
    for index, timestamp in rewards:
        best: tuple[tuple[float, int], int] | None = None
        for press_index, press in enumerate(presses):
            if not _in_reward_window(press[0], timestamp):
                continue
            # Smaller distance wins. On a tie, the later press (larger index) wins.
            rank = (abs(timestamp - press[0]), -press_index)
            if best is None or rank < best[0]:
                best = (rank, press_index)
        if best is None:
            notes.append(
                f"Pe1 onset {index} is outside the reward window of every lever press "
                f"({pe1_window_text()})."
            )
        else:
            rewarded[best[1]] = True
    return rewarded, notes


def normalize_mat_session(
    recording: MatRecording,
    *,
    task: str | None,
    phase: str | None,
    filename: str,
    subject_id: str | None | object = None,
    subject_from_name: bool = True,
) -> Session:
    """Build one session. PRL presses become choice events.

    FR, EXT, and PR are scored by ``score_operant_channel``. Passing those tasks
    here leaves PRL metrics blank. ``subject_from_name`` uses the filename prefix.
    When it is false, ``subject_id`` is the edited label, including a blank ID.
    """
    if task not in (None, *TASKS):
        raise ValueError("MATLAB task must be PRL, FR, EXT, PR, or unset.")
    warnings = list(recording.warnings)
    if subject_from_name:
        subject, subject_warning = subject_from_filename(filename)
    else:
        subject = subject_id if isinstance(subject_id, str) else None
        subject_warning = "Subject ID is blank." if subject is None else None
    if subject_warning and task == "prl":
        warnings.append(subject_warning)
    metadata: dict = {
        "format": "tdt_mat",
        "program": {"prl": "PRL", "fr": "FR", "ext": "EXT", "pr": "PR"}.get(task),
        "mat_task": task,
        "normalizer_version": NORMALIZER_VERSION if task == "prl" else None,
        "time_origin": "TDT recording clock",
        "time_unit": "seconds",
        "phase": phase_config(phase).phase,
        "raw_mat": recording.record(),
        "subject_filename": filename,
        "pe1_match_window_s": (
            {"before_s": PE1_MATCH_WINDOW_S[0], "after_s": PE1_MATCH_WINDOW_S[1]}
            if task == "prl"
            else None
        ),
        "mat_prl_blockers": (),
        "mat_lever_stores_present": False,
        "mat_press_count": None,
        "mat_stores": {"correct": None, "incorrect": None, "reward": None, "cue": None},
        "mat_first_cue_s": None,
        "mat_last_press_s": None,
        "mat_rate_reason": None,
        "mat_duplicate_edges": [],
    }
    if task != "prl":
        # The task message is shown in quality, review, and metric reasons.
        # It is not an import warning, so it does not hide file warnings.
        return Session(
            source_file=recording.source_file,
            subject_id=None,
            metadata=metadata,
            warnings=tuple(warnings),
        )

    blockers: list[str] = []
    rewarded: list[bool] = []
    parsed: dict[str, tuple[str, list[tuple[int, float]]]] = {}
    for role, aliases in STORE_ALIASES.items():
        name, epoc, problem = _resolve_store(recording.epocs, aliases)
        metadata["mat_stores"][role] = name
        if problem:
            blockers.append(problem)
            continue
        times, problem = _finite_onsets(name, epoc)
        if problem:
            blockers.append(problem)
            continue
        parsed[role] = (name, times)
    levers_present = "correct" in parsed and "incorrect" in parsed
    metadata["mat_lever_stores_present"] = levers_present
    presses: list[tuple[float, bool, int, str]] = []
    if levers_present and "reward" in parsed:
        for role, correct in (("correct", True), ("incorrect", False)):
            store, times = parsed[role]
            presses.extend((timestamp, correct, index, store) for index, timestamp in times)
        presses.sort(key=lambda item: (item[0], 0 if item[1] else 1, item[2]))
        deduplicated = []
        previous = None
        for press in presses:
            if previous is not None and _within_edge_window(previous[0], press[0]):
                if previous[1] != press[1]:
                    blockers.append(
                        "Two lever presses of opposite correctness occur within 1 ms, "
                        "so trial order is ambiguous."
                    )
                    break
            previous = press
            if deduplicated and _within_edge_window(deduplicated[-1][0], press[0]):
                metadata["mat_duplicate_edges"].append(
                    {"store": press[3], "store_index": press[2], "timestamp_s": press[0]}
                )
            else:
                deduplicated.append(press)
        if not blockers:
            presses = deduplicated
            metadata["mat_press_count"] = len(presses)
            _reward, reward_times = parsed["reward"]
            rewarded, reward_notes = _assign_rewards(presses, reward_times)
            warnings.extend(reward_notes)
    else:
        metadata["mat_press_count"] = None
    metadata["mat_prl_blockers"] = tuple(blockers)
    warnings.extend(blockers)
    events: list[Event] = []
    duration = None
    if not blockers and levers_present and "reward" in parsed:
        cue_name, cue, cue_problem = _resolve_store(recording.epocs, ("St1_", "St1"))
        metadata["mat_stores"]["cue"] = cue_name
        cue_times = []
        if cue_problem is None:
            cue_times, cue_problem = _finite_onsets(cue_name, cue)
            if cue_problem is None and not cue_times:
                cue_problem = "St1 has no cue timestamps."
        first_cue = min((time for _, time in cue_times), default=None)
        last_press = presses[-1][0] if presses else None
        metadata["mat_first_cue_s"] = first_cue
        metadata["mat_last_press_s"] = last_press
        if cue_problem is None:
            if last_press is None:
                cue_problem = "No lever press timestamp is available."
            elif last_press < first_cue:
                cue_problem = "Last lever press precedes the earliest St1 cue."
            else:
                elapsed = last_press - first_cue + 5
                if math.isfinite(elapsed):
                    duration = elapsed
                else:
                    cue_problem = "Cue-to-last-press duration exceeds the numeric range."
        metadata["mat_rate_reason"] = cue_problem
        if cue_problem:
            warnings.append(cue_problem)
        for trial, (timestamp, correct, store_index, store) in enumerate(presses):
            code = _CODE[(correct, rewarded[trial])]
            events.append(
                Event(
                    name="choice",
                    timestamp_s=timestamp,
                    raw_values={
                        "array": store,
                        "index": trial,
                        "store_index": store_index,
                        "value": timestamp,
                    },
                    attributes={
                        "outcome_code": code,
                        "correct": correct,
                        "rewarded": rewarded[trial],
                    },
                )
            )
    return Session(
        source_file=recording.source_file,
        subject_id=subject,
        events=tuple(events),
        duration_s=duration,
        metadata=metadata,
        warnings=tuple(dict.fromkeys(warnings)),
    )
