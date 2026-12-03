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

NORMALIZER_VERSION = "1"
TASKS = frozenset({"prl", "fr"})
# TDTbin2mat names a 4-character epoc store with its trailing underscore.
# Bare names are accepted when the underscored store is absent.
STORE_ALIASES = {
    "correct": ("CL1_", "CL1"),
    "incorrect": ("IL1_", "IL1"),
    "reward": ("Pe1_", "Pe1"),
}
# Fixtures and the MATLAB reader tests round-trip onset doubles unchanged, and
# none of them pair a Pe1 timestamp with a lever press at a systematic offset.
# Coincidence is therefore exact equality, plus this absolute tolerance so a
# floating-point rounding of a seconds-scale timestamp still counts as the same
# instant. It is not a behavioral or hardware coincidence window.
PE1_MATCH_ATOL_S = 1e-9
CHOOSE_TASK = (
    "Choose PRL or FR for this MATLAB file. The file does not record which task "
    "was run, so PRL metrics were not calculated."
)
FR_UNSUPPORTED = (
    "FR MATLAB sessions are not supported yet. PRL metrics were not calculated. "
    "FR store names differ from CL1, IL1, and Pe1."
)
_CODE = {outcome: code for code, outcome in CHOICE_OUTCOMES.items()}


def mat_phase_config(phase: str | None) -> PhaseConfig:
    """Same phase label rules, with the MATLAB press-sequence profile recorded."""
    base = phase_config(phase)
    return PhaseConfig(
        base.phase,
        base.assignment_source,
        base.version,
        "mat-prl-press-sequence-v1",
        "2026-12-03",
        (
            "User selected PRL. CL1 and IL1 onsets, merged in time, are the trials. "
            "A Pe1 onset within 1e-9 seconds marks that press rewarded. "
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


def _within(left: float, right: float) -> bool:
    return abs(left - right) <= PE1_MATCH_ATOL_S


def normalize_mat_session(
    recording: MatRecording, *, task: str | None, phase: str | None, filename: str
) -> Session:
    """Build one session. PRL presses become choice events; FR and unset do not."""
    if task not in (None, *TASKS):
        raise ValueError("MATLAB task must be PRL, FR, or unset.")
    warnings = list(recording.warnings)
    subject, subject_warning = subject_from_filename(filename)
    if subject_warning and task == "prl":
        warnings.append(subject_warning)
    metadata: dict = {
        "format": "tdt_mat",
        "program": {"prl": "PRL", "fr": "FR"}.get(task),
        "mat_task": task,
        "normalizer_version": NORMALIZER_VERSION if task == "prl" else None,
        "time_origin": "TDT recording clock",
        "time_unit": "seconds",
        "phase": phase_config(phase).phase,
        "raw_mat": recording.record(),
        "subject_filename": filename,
        "pe1_match_atol_s": PE1_MATCH_ATOL_S if task == "prl" else None,
        "mat_prl_blockers": (),
        "mat_lever_stores_present": False,
        "mat_press_count": None,
        "mat_stores": {"correct": None, "incorrect": None, "reward": None},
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
        metadata["mat_press_count"] = len(presses)
        for earlier, later in zip(presses, presses[1:], strict=False):
            if earlier[1] != later[1] and _within(earlier[0], later[0]):
                blockers.append(
                    "Two lever presses of opposite correctness fall within "
                    f"{PE1_MATCH_ATOL_S:g} seconds, so trial order is ambiguous."
                )
                break
        rewarded = [False] * len(presses)
        _reward, reward_times = parsed["reward"]
        for index, timestamp in reward_times:
            hits = [i for i, press in enumerate(presses) if _within(press[0], timestamp)]
            if len(hits) > 1:
                blockers.append(
                    f"Pe1 onset {index} is within {PE1_MATCH_ATOL_S:g} seconds of "
                    f"{len(hits)} lever presses, so the rewarded press is ambiguous."
                )
            elif len(hits) == 1:
                rewarded[hits[0]] = True
            else:
                warnings.append(
                    f"Pe1 onset {index} does not coincide with a lever press "
                    f"(tolerance {PE1_MATCH_ATOL_S:g} seconds)."
                )
    else:
        metadata["mat_press_count"] = None
    metadata["mat_prl_blockers"] = tuple(blockers)
    warnings.extend(blockers)
    events: list[Event] = []
    duration = None
    if not blockers and levers_present and "reward" in parsed:
        if presses:
            duration = max(press[0] for press in presses)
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
