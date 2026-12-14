"""Filename prefills for MATLAB animal labels.

The filename is not the source of truth. ``parse_mat_filename`` only suggests
values. Callers show them as editable fields and keep user edits across a reparse.
Change ``TWO_ANIMAL_FIELDS`` to adjust the two-animal pattern in one place.
"""

import re
from dataclasses import dataclass

from trial_cruncher.mat_prl import subject_from_filename

# Exactly these six underscore-separated tokens, in order:
# ID, phase, treatment, ID, phase, treatment.
# Example: 2222_FR1-3_Treatment_3333_Ext1_Treatment
TWO_ANIMAL_FIELDS = ("subject_id", "phase", "treatment", "subject_id", "phase", "treatment")
# A treatment token of NA, in any case, means that animal has no treatment.
NO_TREATMENT = "na"


@dataclass(frozen=True)
class AnimalPrefill:
    subject_id: str | None = None
    phase: str | None = None
    treatment: str | None = None
    # None means "use the file's MATLAB task". The filename parser never sets this.
    task: str | None = None


# A phase label can look like a protocol. The first token is checked in this order
# so "PRL" is not read as "PR" and "Ext1" is not read as a word that merely contains "ext".
_PHASE_TASKS = (("prl", "prl"), ("ext", "ext"), ("fr", "fr"), ("pr", "pr"))
_TASK_NAMES = {"prl": "PRL", "fr": "FR", "ext": "EXT", "pr": "PR"}


def implied_task(phase: str | None) -> str | None:
    """Return prl, fr, ext, or pr when the phase label obviously names one.

    ``FR1-3`` and ``Ext1`` match. Ordinary labels such as Treatment do not.
    This never chooses a task; callers only use it for a hint.
    """
    if not phase:
        return None
    token = re.split(r"[^A-Za-z0-9]+", phase.strip(), maxsplit=1)[0].casefold()
    for prefix, task in _PHASE_TASKS:
        if token == prefix or (token.startswith(prefix) and token[len(prefix) :].isdigit()):
            return task
    return None


def phase_task_hint(phase: str | None, task: str | None) -> str | None:
    """A short note when the phase label names a different protocol than ``task``."""
    implied = implied_task(phase)
    if implied is None or task is None or implied == task:
        return None
    return f"Phase {phase} looks like {_TASK_NAMES[implied]}, not {_TASK_NAMES[task]}."


def _stem(filename: str) -> str:
    return filename[:-4] if filename.lower().endswith(".mat") else filename


def _token(value: str) -> str | None:
    """A pattern token must be non-empty and have no surrounding whitespace."""
    if not value or value != value.strip():
        return None
    return value


def parse_mat_filename(filename: str, *, animals: int) -> tuple[AnimalPrefill, ...]:
    """Return one prefill per animal. Names that do not match stay blank.

    One animal uses the existing rule: the filename text before the first
    underscore, or the whole stem when there is no underscore. Phase and
    treatment are not read from a one-animal name.

    Two animals require exactly ``TWO_ANIMAL_FIELDS`` tokens. Anything else,
    including a one-animal name or extra suffixes, returns two blank prefills.
    The literal treatment token NA means no treatment. Phase text is kept as written.
    """
    if animals not in (1, 2):
        raise ValueError("MATLAB animal count must be 1 or 2.")
    if animals == 1:
        subject, _warning = subject_from_filename(filename)
        return (AnimalPrefill(subject_id=subject),)
    parts = _stem(filename).split("_")
    if len(parts) != len(TWO_ANIMAL_FIELDS):
        return (AnimalPrefill(), AnimalPrefill())
    tokens = [_token(part) for part in parts]
    if any(token is None for token in tokens):
        return (AnimalPrefill(), AnimalPrefill())

    def field(index: int) -> str | None:
        token = tokens[index]
        assert token is not None
        if TWO_ANIMAL_FIELDS[index] == "treatment" and token.casefold() == NO_TREATMENT:
            return None
        return token

    return (
        AnimalPrefill(field(0), field(1), field(2)),
        AnimalPrefill(field(3), field(4), field(5)),
    )
