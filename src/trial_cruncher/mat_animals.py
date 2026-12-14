"""Per-file MATLAB animal labels. User edits win over filename prefills."""

from dataclasses import dataclass, replace
from typing import Any

from trial_cruncher.mat_names import AnimalPrefill, parse_mat_filename

LABEL_FIELDS = ("subject_id", "phase", "treatment")
MAX_LABEL_LENGTH = 200


@dataclass(frozen=True)
class FileAnimals:
    """Labels shown for one MATLAB file, plus which fields the user edited.

    ``edited`` entries are ``"count"`` or ``"<index>.<field>"``. A field that is
    not listed is still a prefill and can be replaced when the animal count changes.
    """

    count: int = 1
    labels: tuple[AnimalPrefill, ...] = (AnimalPrefill(),)
    edited: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if self.count not in (1, 2) or len(self.labels) != self.count:
            raise ValueError("MATLAB animal labels must cover one or two animals.")
        for key in self.edited:
            if key == "count":
                continue
            index, _dot, field = key.partition(".")
            if field not in LABEL_FIELDS or index not in {str(i) for i in range(self.count)}:
                raise ValueError(f"Unknown MATLAB animal edit: {key}.")

    def record(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "edited": sorted(self.edited),
            "labels": [
                {
                    "subject_id": label.subject_id,
                    "phase": label.phase,
                    "treatment": label.treatment,
                }
                for label in self.labels
            ],
        }


def prefill_file(filename: str, count: int = 1) -> FileAnimals:
    """Build labels from the filename. Nothing is marked as a user edit."""
    return FileAnimals(count, parse_mat_filename(filename, animals=count))


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("MATLAB animal labels must be text or blank.")
    text = value.strip()
    if not text:
        return None
    if len(text) > MAX_LABEL_LENGTH:
        raise ValueError(f"MATLAB animal labels must be at most {MAX_LABEL_LENGTH} characters.")
    return text


def set_animal_count(current: FileAnimals, filename: str, count: int) -> FileAnimals:
    """Switch between one and two animals. Edited fields keep their values."""
    if count not in (1, 2):
        raise ValueError("MATLAB animal count must be 1 or 2.")
    parsed = parse_mat_filename(filename, animals=count)
    labels = []
    for index, pref in enumerate(parsed):
        old = current.labels[index] if index < len(current.labels) else AnimalPrefill()
        values = {}
        for field in LABEL_FIELDS:
            if f"{index}.{field}" in current.edited:
                values[field] = getattr(old, field)
            else:
                values[field] = getattr(pref, field)
        labels.append(AnimalPrefill(**values))
    edited = {key for key in current.edited if key == "count" or int(key[0]) < count}
    edited.add("count")
    return FileAnimals(count, tuple(labels), frozenset(edited))


def set_animal_field(
    current: FileAnimals, index: int, field: str, value: str | None
) -> FileAnimals:
    """Record one user edit. Blank text clears the field and still counts as an edit."""
    if field not in LABEL_FIELDS or not 0 <= index < current.count:
        raise ValueError("Unknown MATLAB animal field.")
    labels = list(current.labels)
    labels[index] = replace(labels[index], **{field: _clean(value)})
    return FileAnimals(current.count, tuple(labels), current.edited | {f"{index}.{field}"})


def file_animals_from_dict(value: Any) -> FileAnimals:
    """Restore saved labels. Saved values are kept even when the filename would differ."""
    if not isinstance(value, dict) or set(value) != {"count", "edited", "labels"}:
        raise ValueError("Invalid MATLAB animal labels.")
    count = value["count"]
    if count not in (1, 2) or not isinstance(value["labels"], list):
        raise ValueError("Invalid MATLAB animal labels.")
    if len(value["labels"]) != count:
        raise ValueError("MATLAB animal labels must cover one or two animals.")
    labels = []
    for item in value["labels"]:
        if not isinstance(item, dict) or set(item) != set(LABEL_FIELDS):
            raise ValueError("Invalid MATLAB animal label.")
        labels.append(
            AnimalPrefill(
                _clean(item["subject_id"]),
                _clean(item["phase"]),
                _clean(item["treatment"]),
            )
        )
    edited = value["edited"]
    if not isinstance(edited, list) or not all(isinstance(key, str) for key in edited):
        raise ValueError("Invalid MATLAB animal edits.")
    return FileAnimals(count, tuple(labels), frozenset(edited))
