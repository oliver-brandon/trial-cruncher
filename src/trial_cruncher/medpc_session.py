"""Labeled FR, EXT, and PR Med-PC counters for display and cross-check only.

These values are read from the session file. They are not metrics, and callers
must keep them out of aggregation and the compact export.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast

from trial_cruncher.mat_prl import subject_from_filename
from trial_cruncher.prl import SUPPORTED_PROGRAMS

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
    if value == value.to_integral_value():
        return str(int(value))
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
    total = sum(parts, Decimal(0))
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
    if presses is None or rewards is None:
        return "not_checked", None
    if rewards == presses:
        return "match", None
    if rewards == presses + 1:
        return "known_off_by_one", None
    if ratio == 1:
        return (
            "disagree",
            "FR rewards E(6) and ratio-phase presses E(0) disagree.",
        )
    return "not_checked", None


def _fr_counters(raw: Mapping[str, Any], warnings: list[str]) -> tuple[MedPCCounter, ...]:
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
        _counter(warnings, "E(7)", "Seconds since last reward", _index(raw, "E", 7)),
        _counter(warnings, "A", "Ratio", _scalar(raw, "A")),
        _counter(warnings, "B", "Max rewards", _scalar(raw, "B")),
        _counter(warnings, "C", "Time-out", _scalar(raw, "C")),
        _counter(warnings, "P", "Presses toward current ratio", _scalar(raw, "P")),
        _counter(warnings, "D", "Time left (min)", _scalar(raw, "D")),
    )


def _pr_counters(raw: Mapping[str, Any], warnings: list[str]) -> tuple[MedPCCounter, ...]:
    active = tuple(_index(raw, "E", index) for index in range(3))
    inactive = tuple(_index(raw, "E", index) for index in range(3, 6))
    return (
        _counter(warnings, "A", "Breakpoint (current ratio)", _scalar(raw, "A")),
        _counter(warnings, "E(0)", "Active, ratio phase", active[0]),
        _counter(warnings, "E(1)", "Active during reward", active[1]),
        _counter(warnings, "E(2)", "Active during time-out", active[2]),
        _sum(warnings, "E(0)+E(1)+E(2)", "Active presses (total)", active),
        _counter(warnings, "E(3)", "Inactive, ratio phase", inactive[0]),
        _counter(warnings, "E(4)", "Inactive during reward", inactive[1]),
        _counter(warnings, "E(5)", "Inactive during time-out", inactive[2]),
        _sum(warnings, "E(3)+E(4)+E(5)", "Inactive presses (total)", inactive),
        _counter(warnings, "E(6)", "Rewards", _index(raw, "E", 6)),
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


def _is_display(result: Any) -> bool:
    return (
        getattr(result, "medpc_display", None) is not None
        and result.session is None
        and not result.error
    )


def _subject_of(result: Any) -> str | None:
    if result is None or getattr(result, "error", None):
        return None
    if _is_display(result):
        return subject_key(result.medpc_display.subject_id)
    session = getattr(result, "session", None)
    subject = getattr(session, "subject_id", None) if session is not None else None
    if subject:
        return subject_key(subject)
    source = getattr(result, "source_file", None)
    if getattr(result, "mat_recording", None) is not None and source is not None:
        filename_subject, _warning = subject_from_filename(source.name)
        return subject_key(filename_subject)
    raw = getattr(result, "raw", None)
    if raw:
        return subject_key(raw["headers"].get("Subject"))
    return None


def _date_of(result: Any) -> date | None:
    if result is None or getattr(result, "error", None):
        return None
    if _is_display(result):
        return parse_session_date(result.medpc_display.start_date)
    recording = getattr(result, "mat_recording", None)
    if recording is not None:
        return parse_session_date(getattr(recording, "recording_date", None))
    raw = getattr(result, "raw", None)
    if raw:
        return parse_session_date(raw["headers"].get("Start Date"))
    return None


def paired_paths(results: Mapping[Path, Any]) -> dict[Path, tuple[Path, ...]]:
    """Pair display-only Med-PC files with MAT files that share subject and session date."""
    displays = [result for result in results.values() if _is_display(result)]
    mats = [
        result
        for result in results.values()
        if result.mat_recording is not None and result.session is not None and not result.error
    ]
    matches: dict[Path, list[Path]] = {path: [] for path in results}
    for medpc in displays:
        subject, session_date = _subject_of(medpc), _date_of(medpc)
        if subject is None or session_date is None:
            continue
        for mat in mats:
            if _subject_of(mat) == subject and _date_of(mat) == session_date:
                matches[medpc.source_file].append(mat.source_file)
                matches[mat.source_file].append(medpc.source_file)
    return {path: tuple(paths) for path, paths in matches.items()}


def display_cards(results: Mapping[Path, Any], selected: Path | None) -> list[dict[str, Any]]:
    """Cards for the selected recording's subject. Unpaired Med-PC files are included."""
    if selected is None or selected not in results:
        return []
    current = results[selected]
    subject = _subject_of(current)
    if subject is None:
        chosen = [current] if _is_display(current) else []
    else:
        chosen = [
            result
            for result in results.values()
            if _is_display(result) and _subject_of(result) == subject
        ]
    pairs = paired_paths(results)
    cards = []
    for result in sorted(
        chosen,
        key=lambda item: (
            _date_of(item) or date.min,
            str(item.source_file),
        ),
    ):
        info: MedPCDisplay = result.medpc_display
        mates = pairs.get(result.source_file, ())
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
                "note": DISPLAY_NOTE,
            }
        )
    return cards
