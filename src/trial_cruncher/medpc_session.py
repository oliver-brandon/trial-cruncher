"""Labeled FR, EXT, and PR Med-PC counters for display and cross-check only.

These values are read from the session file. They are not metrics, and callers
must keep them out of aggregation and the compact export.
"""

import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, DecimalException, Inexact, localcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from trial_cruncher.mat_prl import subject_from_filename
from trial_cruncher.prl import SUPPORTED_PROGRAMS

if TYPE_CHECKING:
    from trial_cruncher.processing import ImportResult

Protocol = Literal["FR", "EXT", "PR"]
Response = Literal["lever", "nosepoke"]
Reward = Literal["pellet", "infusion"]
DISPLAY_NOTE = (
    "Display only. Med-PC reported these counters. "
    "They are not used in calculations or the compact export."
)
DISPLAY_ROLE = "Display only. Not used in metrics, aggregation, or the compact export."
_TOKEN = re.compile(r"[a-z0-9]+")
_SLASH_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\Z")
_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})\Z")
_TDT_DATE = re.compile(r"(\d{4})-([A-Za-z]{3})-(\d{1,2})\Z")
_MONTHS = {
    name: index
    for index, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"),
        1,
    )
}


@dataclass(frozen=True)
class MedPCCounter:
    variable: str
    label: str
    value: str | None


@dataclass(frozen=True)
class MedPCDisplay:
    """One interpreted FR, EXT, or PR session. Values stay as the file recorded them."""

    protocol: Protocol
    program: str
    response: Response | None
    reward: Reward | None
    subject_id: str | None
    start_date: str | None
    counters: tuple[MedPCCounter, ...]
    warnings: tuple[str, ...]
    reward_press_check: str | None = None

    def record(self) -> dict[str, Any]:
        return {
            "display_only": True,
            "protocol": self.protocol,
            "program": self.program,
            "response": self.response,
            "reward": self.reward,
            "subject_id": self.subject_id,
            "start_date": self.start_date,
            "counters": [
                {"variable": counter.variable, "label": counter.label, "value": counter.value}
                for counter in self.counters
            ],
            "warnings": list(self.warnings),
            "reward_press_check": self.reward_press_check,
            "note": DISPLAY_NOTE,
        }


def detect_protocol(program: str | None) -> Protocol | None:
    """Map an MSN name to FR, EXT, or PR. PRL programs and ambiguous names stay raw."""
    if not program or program in SUPPORTED_PROGRAMS:
        return None
    tokens = set(_TOKEN.findall(program.casefold()))
    if "prl" in tokens:
        return None
    found: list[Protocol] = []
    if "extinction" in tokens:
        found.append("EXT")
    if "acquisition" in tokens or "acq" in tokens:
        found.append("FR")
    if "pr" in tokens:
        found.append("PR")
    if len(found) != 1:
        return None
    return found[0]


def _named_trait(tokens: set[str], left: str, right: str) -> str | None:
    has_left = left in tokens or (left == "nosepoke" and {"nose", "poke"} <= tokens)
    has_right = right in tokens
    if has_left and not has_right:
        return left
    if has_right and not has_left:
        return right
    return None


def format_number(value: Decimal) -> str:
    """Render a Med-PC decimal without trailing zeros."""
    if not value:
        return "0"
    # Avoid expanding a malformed exponent into a huge fixed-point string.
    if abs(value.adjusted()) > 100:
        return str(value)
    if value == value.to_integral_value():
        return format(value, ".0f")
    text = format(value, "f")
    return text.rstrip("0").rstrip(".")


def _text(headers: Mapping[str, str], name: str) -> str | None:
    value = headers.get(name)
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _number(value: Decimal | None) -> str | None:
    return None if value is None else format_number(value)


def _scalar(raw: Mapping[str, Any], name: str) -> Decimal | None:
    value = raw.get("scalars", {}).get(name)
    return value if isinstance(value, Decimal) else None


def _index(raw: Mapping[str, Any], name: str, index: int) -> Decimal | None:
    value = raw.get("arrays", {}).get(name, {}).get(index)
    return value if isinstance(value, Decimal) else None


def _counter(warnings: list[str], variable: str, label: str, value: Decimal | None) -> MedPCCounter:
    if value is None:
        warnings.append(f"{variable}: {label} is missing; shown as unavailable.")
    return MedPCCounter(variable, label, _number(value))


def _sum(
    warnings: list[str], variable: str, label: str, parts: tuple[Decimal | None, ...]
) -> MedPCCounter:
    if any(part is None for part in parts):
        return MedPCCounter(variable, label, None)
    try:
        with localcontext() as context:
            context.traps[Inexact] = True
            total = sum(parts, Decimal(0))
    except DecimalException:
        warnings.append(f"{variable}: {label} cannot be represented exactly.")
        return MedPCCounter(variable, label, None)
    return MedPCCounter(variable, label, format_number(total))


def _ratio_list(raw: Mapping[str, Any], warnings: list[str]) -> MedPCCounter:
    values = raw.get("arrays", {}).get("L", {})
    if not isinstance(values, Mapping) or not values:
        warnings.append("L: ratio list is missing; shown as unavailable.")
        return MedPCCounter("L", "Ratio list", None)
    ordered = [values[index] for index in sorted(values) if isinstance(values[index], Decimal)]
    if len(ordered) != len(values):
        warnings.append("L: ratio list contains a non-numeric value; shown values are unchanged.")
    return MedPCCounter("L", "Ratio list", ", ".join(format_number(value) for value in ordered))


def _reward_press_check(
    ratio: Decimal | None, presses: Decimal | None, rewards: Decimal | None
) -> tuple[str, str | None]:
    """FR may record one fewer ratio-phase press than rewards. That case is not a warning."""
    if ratio != 1 or presses is None or rewards is None:
        return "not_checked", None
    if rewards == presses:
        return "match", None
    try:
        with localcontext() as context:
            context.traps[Inexact] = True
            if rewards == presses + 1:
                return "known_off_by_one", None
    except DecimalException:
        return "not_checked", "FR1 reward comparison exceeds numeric precision."
    return "disagree", "FR rewards E(6) and ratio-phase presses E(0) disagree."


def _response_counters(raw: Mapping[str, Any], warnings: list[str]) -> tuple[MedPCCounter, ...]:
    active = tuple(_index(raw, "E", index) for index in range(3))
    inactive = tuple(_index(raw, "E", index) for index in range(3, 6))
    return (
        _counter(warnings, "E(0)", "Active, ratio phase", active[0]),
        _counter(warnings, "E(1)", "Active during reward", active[1]),
        _counter(warnings, "E(2)", "Active during time-out", active[2]),
        _sum(warnings, "E(0)+E(1)+E(2)", "Active presses (total)", active),
        _counter(warnings, "E(3)", "Inactive, ratio phase", inactive[0]),
        _counter(warnings, "E(4)", "Inactive during reward", inactive[1]),
        _counter(warnings, "E(5)", "Inactive during time-out", inactive[2]),
        _sum(warnings, "E(3)+E(4)+E(5)", "Inactive presses (total)", inactive),
        _counter(warnings, "E(6)", "Rewards", _index(raw, "E", 6)),
    )


def _fr_counters(raw: Mapping[str, Any], warnings: list[str]) -> tuple[MedPCCounter, ...]:
    return (
        *_response_counters(raw, warnings),
        _counter(warnings, "E(7)", "Seconds since last reward", _index(raw, "E", 7)),
        _counter(warnings, "A", "Ratio", _scalar(raw, "A")),
        _counter(warnings, "B", "Max rewards", _scalar(raw, "B")),
        _counter(warnings, "C", "Time-out", _scalar(raw, "C")),
        _counter(warnings, "P", "Presses toward current ratio", _scalar(raw, "P")),
        _counter(warnings, "D", "Time left (min)", _scalar(raw, "D")),
    )


def _pr_counters(raw: Mapping[str, Any], warnings: list[str]) -> tuple[MedPCCounter, ...]:
    return (
        _counter(warnings, "A", "Breakpoint (current ratio)", _scalar(raw, "A")),
        *_response_counters(raw, warnings),
        _counter(warnings, "P", "Presses toward current ratio", _scalar(raw, "P")),
        _counter(warnings, "E(7)", "Seconds since last reward", _index(raw, "E", 7)),
        _counter(warnings, "B", "Max seconds without reward", _scalar(raw, "B")),
        _counter(warnings, "D", "Session timer (s)", _scalar(raw, "D")),
        _counter(warnings, "K", "Ratio-list index", _scalar(raw, "K")),
        _ratio_list(raw, warnings),
    )


def _ext_counters(raw: Mapping[str, Any], warnings: list[str]) -> tuple[MedPCCounter, ...]:
    return (
        _counter(warnings, "E(0)", "Active presses", _index(raw, "E", 0)),
        _counter(warnings, "E(1)", "Inactive presses", _index(raw, "E", 1)),
        _counter(warnings, "E(2)", "Seconds since last active press", _index(raw, "E", 2)),
        _counter(warnings, "D", "Time left (min)", _scalar(raw, "D")),
    )


def interpret_display(raw: Mapping[str, Any]) -> MedPCDisplay | None:
    """Read labeled counters when the MSN names FR, EXT, or PR. Unknown names return None."""
    headers = raw.get("headers", {})
    program = headers.get("MSN")
    protocol = detect_protocol(program if isinstance(program, str) else None)
    if protocol is None or not isinstance(program, str):
        return None
    tokens = set(_TOKEN.findall(program.casefold()))
    response = cast("Response | None", _named_trait(tokens, "nosepoke", "lever"))
    reward = cast("Reward | None", _named_trait(tokens, "pellet", "infusion"))
    warnings: list[str] = [
        warning for warning in raw.get("warnings", ()) if isinstance(warning, str)
    ]
    counters = {"FR": _fr_counters, "PR": _pr_counters, "EXT": _ext_counters}[protocol](
        raw, warnings
    )
    check = None
    if protocol == "FR":
        check, warning = _reward_press_check(
            _scalar(raw, "A"), _index(raw, "E", 0), _index(raw, "E", 6)
        )
        if warning:
            warnings.append(warning)
    return MedPCDisplay(
        protocol=protocol,
        program=program,
        response=response,
        reward=reward,
        subject_id=_text(headers, "Subject"),
        start_date=_text(headers, "Start Date"),
        counters=counters,
        warnings=tuple(warnings),
        reward_press_check=check,
    )


def subject_key(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    return text.casefold() if text else None


def parse_session_date(value: str | None) -> date | None:
    """Accept Med-PC M/D/YY dates and TDT block dates such as 2026-Jan-01."""
    if not value:
        return None
    text = value.strip()
    parsed: tuple[int, int, int] | None = None
    if match := _SLASH_DATE.fullmatch(text):
        month, day, year = (int(part) for part in match.groups())
        if year < 100:
            year += 2000 if year < 70 else 1900
        parsed = year, month, day
    elif match := _ISO_DATE.fullmatch(text):
        parsed = int(match[1]), int(match[2]), int(match[3])
    elif match := _TDT_DATE.fullmatch(text):
        month = _MONTHS.get(match[2].casefold())
        if month is None:
            return None
        parsed = int(match[1]), month, int(match[3])
    if parsed is None:
        return None
    try:
        return date(*parsed)
    except ValueError:
        return None


def _counter_number(info: MedPCDisplay, variable: str) -> Decimal | None:
    for counter in info.counters:
        if counter.variable == variable and counter.value is not None:
            try:
                return Decimal(counter.value)
            except DecimalException:
                return None
    return None


def _animal_sessions(result: "ImportResult") -> tuple:
    scores = getattr(result, "animal_scores", ())
    if scores:
        return tuple(item.session for item in scores)
    session = result.session
    if session is not None and session.metadata.get("mat_task") in ("fr", "ext", "pr"):
        return (session,)
    return ()


def operant_cross_check(info: MedPCDisplay, session) -> dict[str, Any]:
    """Compare MATLAB TTL totals with Med-PC counters. This never changes a score.

    An FR file whose Med-PC ratio-phase presses are one below its rewards
    (the known 99/100 counter glitch) does not flag a MATLAB active-press
    total that differs by that same one count when the reward totals match.
    """
    task = session.metadata.get("mat_task")
    protocol = {"fr": "FR", "ext": "EXT", "pr": "PR"}.get(task)
    if protocol is None:
        return {
            "status": "not_compared",
            "lines": ["This MATLAB session was not scored as FR, EXT, or PR."],
        }
    if info.protocol != protocol:
        return {
            "status": "not_compared",
            "lines": [
                f"MATLAB task is {protocol} and the Med-PC protocol is {info.protocol}. "
                "Totals were not compared."
            ],
        }
    totals = session.metadata.get("operant_totals")
    if not isinstance(totals, dict):
        return {"status": "not_compared", "lines": ["MATLAB totals are unavailable."]}
    if info.protocol == "EXT":
        fields = (
            ("active", "Active presses", "E(0)"),
            ("inactive", "Inactive presses", "E(1)"),
        )
    else:
        fields = (
            ("active", "Active presses", "E(0)+E(1)+E(2)"),
            ("inactive", "Inactive presses", "E(3)+E(4)+E(5)"),
            ("rewards", "Rewards", "E(6)"),
        )
    compared: dict[str, tuple[Decimal, Decimal] | None] = {}
    lines: list[str] = []
    skipped = False
    for key, label, variable in fields:
        raw = totals.get(key)
        medpc_value = _counter_number(info, variable)
        if raw is None or medpc_value is None:
            skipped = True
            lines.append(f"{label}: not compared (a total is unavailable).")
            compared[key] = None
            continue
        try:
            mat_value = Decimal(raw)
        except DecimalException:
            skipped = True
            lines.append(f"{label}: not compared (the MATLAB total is not numeric).")
            compared[key] = None
            continue
        compared[key] = (mat_value, medpc_value)
    rewards = compared.get("rewards")
    rewards_match = rewards is not None and rewards[0] == rewards[1]
    mismatches = 0
    for key, label, _variable in fields:
        pair = compared.get(key)
        if pair is None or pair[0] == pair[1]:
            continue
        mat_value, medpc_value = pair
        if (
            key == "active"
            and rewards_match
            and info.protocol == "FR"
            and info.reward_press_check == "known_off_by_one"
            and abs(mat_value - medpc_value) == 1
        ):
            continue
        mismatches += 1
        lines.append(
            f"{label}: MATLAB {format_number(mat_value)}, Med-PC {format_number(medpc_value)}."
        )
    if mismatches:
        status = "mismatch"
    elif skipped:
        status = "not_compared"
    else:
        status = "match"
        lines.append("MATLAB totals match these Med-PC counters.")
    return {"status": status, "lines": lines}


def _subjects_of(result: "ImportResult") -> tuple[str, ...]:
    if result.error:
        return ()
    if result.display_only:
        key = subject_key(result.medpc_display.subject_id)
        return (key,) if key else ()
    sessions = _animal_sessions(result)
    if sessions:
        keys = [subject_key(session.subject_id) for session in sessions]
        return tuple(dict.fromkeys(key for key in keys if key))
    if result.session and result.session.subject_id:
        key = subject_key(result.session.subject_id)
        return (key,) if key else ()
    if result.mat_recording:
        filename_subject, _warning = subject_from_filename(result.source_file.name)
        key = subject_key(filename_subject)
        return (key,) if key else ()
    return ()


def _subject_of(result: "ImportResult") -> str | None:
    subjects = _subjects_of(result)
    return subjects[0] if subjects else None


def paired_paths(results: Mapping[Path, "ImportResult"]) -> dict[Path, tuple[Path, ...]]:
    """Find all cross-check candidates without assuming a unique recording per day."""
    displays = defaultdict(list)
    mats = defaultdict(list)
    for path, result in results.items():
        if result.display_only:
            group = displays
            recorded = result.medpc_display.start_date
        elif result.mat_recording and result.session and not result.error:
            group = mats
            recorded = result.mat_recording.recording_date
        else:
            continue
        day = parse_session_date(recorded)
        if day is None:
            continue
        for subject in _subjects_of(result):
            group[subject, day].append(path)

    matches = {}
    for key in displays.keys() & mats.keys():
        medpc_paths, mat_paths = tuple(displays[key]), tuple(mats[key])
        matches.update(dict.fromkeys(medpc_paths, mat_paths))
        matches.update(dict.fromkeys(mat_paths, medpc_paths))
    return matches


def display_cards(
    results: Mapping[Path, "ImportResult"], selected: Path | None
) -> list[dict[str, Any]]:
    """Cards for the selected recording's subject. Unpaired Med-PC files are included."""
    if selected is None or selected not in results:
        return []
    current = results[selected]
    subjects = set(_subjects_of(current))
    if not subjects:
        chosen = [current] if current.display_only else []
    else:
        chosen = [
            result
            for result in results.values()
            if result.display_only and _subject_of(result) in subjects
        ]
    if not chosen:
        return []
    pairs = paired_paths(results)
    cards = []
    for result in sorted(
        chosen,
        key=lambda item: (
            parse_session_date(item.medpc_display.start_date) or date.min,
            str(item.source_file),
        ),
    ):
        info: MedPCDisplay = result.medpc_display
        mates = pairs.get(result.source_file, ())
        subject = subject_key(info.subject_id)
        checks = []
        for mate in mates:
            paired = results.get(mate)
            if paired is None:
                continue
            for session in _animal_sessions(paired):
                if subject_key(session.subject_id) != subject:
                    continue
                checks.append(operant_cross_check(info, session))
        if not checks:
            cross_check = {"status": "not_compared", "lines": []}
        else:
            lines = [line for check in checks for line in check["lines"]]
            if any(check["status"] == "mismatch" for check in checks):
                status = "mismatch"
            elif any(check["status"] == "not_compared" for check in checks):
                status = "not_compared"
            else:
                status = "match"
            cross_check = {"status": status, "lines": lines}
        cards.append(
            {
                "path": str(result.source_file),
                "source_file": result.source_file.name,
                "subject": info.subject_id,
                "date": info.start_date,
                "protocol": info.protocol,
                "response": info.response,
                "reward": info.reward,
                "program": info.program,
                "paired_with": [path.name for path in mates],
                "highlight": result.source_file == selected
                or result.source_file in pairs.get(selected, ()),
                "rows": [
                    {
                        "variable": counter.variable,
                        "label": counter.label,
                        "value": counter.value,
                    }
                    for counter in info.counters
                ],
                "warnings": list(info.warnings),
                "mat_cross_check": cross_check,
                "note": DISPLAY_NOTE,
            }
        )
    return cards
