"""Versioned project setup, strict validation, and atomic local saves."""

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from trial_cruncher import __version__, phase_metrics, prl_metrics
from trial_cruncher.analysis_metadata import AnalysisMetadata, analysis_metadata_from_dict
from trial_cruncher.analysis_plan import AnalysisPlan
from trial_cruncher.analysis_sort import validate_analysis_sorts
from trial_cruncher.discovery import normalize_extensions
from trial_cruncher.mat_animals import FileAnimals, file_animals_from_dict
from trial_cruncher.prl import CHOICE_STORAGE_POLICY, NORMALIZER_VERSION
from trial_cruncher.source_tracking import SourceCheck, check_sources, source_sha256

PROJECT_FORMAT = "trial-cruncher-project"
PROJECT_VERSION = "6"
MATLAB_TASKS = (None, "prl", "fr", "ext", "pr")
PROJECT_SUFFIX = ".tcproj.json"
MAX_PROJECT_BYTES = 16 * 1024 * 1024
_HASH = re.compile(r"[0-9a-f]{64}")


def analysis_configuration() -> dict[str, Any]:
    """Explicit fixed policies; these are restored by compatibility, not guessed."""
    return {
        "reader_version": "1",
        "normalizer_version": NORMALIZER_VERSION,
        "choice_storage_policy": CHOICE_STORAGE_POLICY,
        "session_definition_set": prl_metrics.DEFINITION_SET,
        "session_definition_version": prl_metrics.DEFINITION_VERSION,
        "session_policy": prl_metrics.ELIGIBILITY_POLICY,
        "phase_definition_set": phase_metrics.DEFINITION_SET,
        "phase_definition_version": phase_metrics.DEFINITION_VERSION,
        "phase_policy": phase_metrics.POLICY,
        "phase_profile": {
            k: v
            for k, v in asdict(phase_metrics.phase_config(None)).items()
            if k not in ("phase", "assignment_source")
        },
    }


@dataclass(frozen=True)
class ProjectSource:
    path: Path
    phase: str | None
    sha256: str | None
    analysis_metadata: AnalysisMetadata = AnalysisMetadata()
    mat_animals: FileAnimals | None = None


@dataclass(frozen=True)
class Project:
    sources: tuple[ProjectSource, ...]
    extensions: tuple[str, ...]
    recursive: bool
    configuration_updated: bool = False
    configuration_update_message: str | None = None
    analysis_plan: AnalysisPlan | None = None
    analysis_sorts: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    mat_task: str | None = None


@dataclass(frozen=True)
class ProjectResult:
    project: Project
    path: Path
    file_sha256: str
    checks: tuple[SourceCheck, ...]


def _keys(value: Any, keys: set[str], label: str) -> None:
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError(f"Invalid {label} fields.")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate project field: {key}")
        result[key] = value
    return result


def _parse(payload: bytes, project_path: Path) -> Project:
    if len(payload) > MAX_PROJECT_BYTES:
        raise ValueError("Project exceeds the 16 MiB size limit.")
    try:
        obj = json.loads(payload.decode("utf-8"), object_pairs_hook=_no_duplicates)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Project is not valid UTF-8 JSON.") from exc
    _keys(
        obj,
        {
            "format",
            "schema_version",
            "application_version",
            "saved_at_utc",
            "analysis_configuration",
            "discovery",
            "sources",
        }
        | (
            {"analysis_plan"}
            if isinstance(obj, dict) and obj.get("schema_version") in ("3", "4", "5", "6")
            else set()
        )
        | (
            {"analysis_sorts"}
            if isinstance(obj, dict) and obj.get("schema_version") in ("4", "5", "6")
            else set()
        )
        | (
            {"mat_task"}
            if isinstance(obj, dict) and obj.get("schema_version") in ("5", "6")
            else set()
        ),
        "project",
    )
    if obj["format"] != PROJECT_FORMAT or obj["schema_version"] not in (
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
    ):
        raise ValueError("Unsupported project format or version.")
    current_configuration = analysis_configuration()
    percentage_configuration = {
        **current_configuration,
        "session_definition_version": "2",
        "phase_definition_version": "1",
    }
    proportion_configuration = {**current_configuration, "session_definition_version": "3"}
    update_message = (
        "Updated accuracy to proportions and added the Med-PC session rate."
        if obj["analysis_configuration"] == percentage_configuration
        else "Added the Med-PC session rate."
        if obj["analysis_configuration"] == proportion_configuration
        else None
    )
    if obj["analysis_configuration"] != current_configuration and update_message is None:
        raise ValueError(
            "Project analysis configuration is incompatible with this version. "
            "No settings were applied; use a compatible application "
            "or an explicitly reviewed migration."
        )
    if obj["schema_version"] == "1":
        update_message = " ".join(
            filter(
                None,
                (
                    update_message,
                    "Added manual analysis metadata; inclusion is not reviewed until assigned.",
                ),
            )
        )
    configuration_updated = update_message is not None
    if not isinstance(obj["application_version"], str) or not isinstance(obj["saved_at_utc"], str):
        raise ValueError("Project version and save time must be text.")
    try:
        if datetime.fromisoformat(obj["saved_at_utc"]).tzinfo is None:
            raise ValueError
    except ValueError as exc:
        raise ValueError("Project save time must include a time zone.") from exc
    discovery = obj["discovery"]
    _keys(discovery, {"extensions", "recursive"}, "discovery")
    if (
        not isinstance(discovery["extensions"], list)
        or not all(isinstance(v, str) for v in discovery["extensions"])
        or type(discovery["recursive"]) is not bool
    ):
        raise ValueError("Invalid project discovery settings.")
    extensions = tuple(sorted(normalize_extensions(discovery["extensions"])))
    if not isinstance(obj["sources"], list):
        raise ValueError("Project sources must be a list.")
    resolved_project = project_path.resolve()
    sources, seen = [], set()
    for item in obj["sources"]:
        keys = {"path", "phase", "sha256"}
        if obj["schema_version"] in ("2", "3", "4", "5", "6"):
            keys.add("analysis_metadata")
        if obj["schema_version"] == "6":
            keys.add("mat_animals")
        _keys(item, keys, "source")
        if "analysis_metadata" in item:
            metadata = item["analysis_metadata"]
            expected_metadata = {"condition", "included", "inclusion_reason", "version"}
            if obj["schema_version"] in ("2", "3"):
                expected_metadata |= {"cohort", "session_order"}
                expected_version = "1"
            else:
                expected_version = "2"
            _keys(metadata, expected_metadata, "analysis metadata")
            if metadata["version"] != expected_version:
                raise ValueError("Unsupported project analysis metadata version.")
        annotation = (
            analysis_metadata_from_dict(item["analysis_metadata"])
            if "analysis_metadata" in item
            else AnalysisMetadata()
        )
        if not isinstance(item["path"], str) or "\x00" in item["path"]:
            raise ValueError("Invalid source path.")
        path = Path(item["path"])
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("Project source paths must be absolute, without parent traversal.")
        if path in seen:
            raise ValueError("Duplicate source paths are not allowed.")
        if path.resolve() == resolved_project:
            raise ValueError("A project cannot use itself as a source recording.")
        seen.add(path)
        phase = phase_metrics.phase_config(item["phase"]).phase
        if phase != item["phase"]:
            raise ValueError("Project phase labels must be normalized text or null.")
        digest = item["sha256"]
        if digest is not None and (not isinstance(digest, str) or not _HASH.fullmatch(digest)):
            raise ValueError("Source SHA-256 must be 64 lowercase hex digits or null.")
        animals = None
        if "mat_animals" in item and item["mat_animals"] is not None:
            animals = file_animals_from_dict(item["mat_animals"])
        sources.append(ProjectSource(path, phase, digest, annotation, animals))
    version = obj["schema_version"]
    if version == "3":
        legacy_plan = obj["analysis_plan"]
        if not isinstance(legacy_plan, dict) or legacy_plan.get("definition_version") != "1":
            raise ValueError("Invalid legacy analysis plan.")
        if "cohort" not in legacy_plan:
            raise ValueError("Legacy analysis plan requires a cohort.")
    if version in ("4", "5", "6") and obj["analysis_plan"] is not None:
        current_plan = obj["analysis_plan"]
        if not isinstance(current_plan, dict) or current_plan.get("definition_version") != "2":
            raise ValueError("Invalid project analysis plan version.")
        if "cohort" in current_plan:
            raise ValueError("Invalid project analysis plan fields.")
    plan = (
        AnalysisPlan.restore(obj["analysis_plan"])
        if version in ("3", "4", "5", "6") and obj["analysis_plan"] is not None
        else None
    )
    mat_task = obj.get("mat_task") if version in ("5", "6") else None
    if mat_task not in MATLAB_TASKS:
        raise ValueError("MATLAB task must be PRL, FR, EXT, PR, or null.")
    if version in ("2", "3"):
        note = "Removed cohort and session order from project metadata."
        if version == "3" and plan is not None:
            old_cohort = obj["analysis_plan"]["cohort"]
            included_groups = {
                item["analysis_metadata"]["cohort"]
                for item in obj["sources"]
                if item["analysis_metadata"]["included"] is True
                and item["analysis_metadata"]["condition"] in plan.conditions
                and item["phase"] in plan.phases
            }
            # V3 also withheld a subject with conflicting cohort labels anywhere
            # in the batch. Saved sources do not contain the recorded Subject ID.
            mixed_labels = any(
                item["analysis_metadata"]["cohort"] not in (None, old_cohort)
                for item in obj["sources"]
            )
            if included_groups - {old_cohort} or (old_cohort in included_groups and mixed_labels):
                plan = None
                note += (
                    " Animal analysis was disabled because removing cohort could broaden "
                    "the selection; review included recordings and configure analysis again."
                )
        update_message = " ".join(filter(None, (update_message, note)))
        configuration_updated = True
    sorts = validate_analysis_sorts(obj.get("analysis_sorts", {}))
    return Project(
        tuple(sources),
        extensions,
        discovery["recursive"],
        configuration_updated,
        update_message,
        plan,
        sorts,
        mat_task,
    )


def _read_payload(path: Path) -> bytes:
    if not path.is_file() or path.stat().st_size > MAX_PROJECT_BYTES:
        raise ValueError("Project must be a regular file of at most 16 MiB.")
    with path.open("rb") as stream:
        return stream.read(MAX_PROJECT_BYTES + 1)


def load_project(path: Path) -> ProjectResult:
    path = path.absolute()
    payload = _read_payload(path)
    project = _parse(payload, path)
    checks = check_sources({s.path: s.sha256 for s in project.sources})
    return ProjectResult(project, path, hashlib.sha256(payload).hexdigest(), checks)


def _protect_sources(destination: Path, sources: Sequence[ProjectSource]) -> None:
    resolved_destination = destination.resolve()
    try:
        dest_stat = destination.stat()
    except FileNotFoundError:
        dest_stat = None
    for source in sources:
        if resolved_destination == source.path.resolve():
            raise ValueError("A project cannot overwrite a source recording.")
        if dest_stat is not None:
            try:
                source_stat = source.path.stat()
            except FileNotFoundError:
                continue
            if os.path.samestat(dest_stat, source_stat):
                raise ValueError("A project cannot replace an alias of a source recording.")


def save_project(
    path: Path,
    paths: Sequence[Path],
    phases: Mapping[Path, str],
    baseline_hashes: Mapping[Path, str | None],
    *,
    extensions: Sequence[str],
    recursive: bool,
    expected_project_sha256: str | None = None,
    analysis_metadata: Mapping[Path, AnalysisMetadata] | None = None,
    analysis_plan: AnalysisPlan | None = None,
    analysis_sorts: Mapping[str, list[dict[str, Any]]] | None = None,
    mat_task: str | None = None,
    mat_animals: Mapping[Path, FileAnimals] | None = None,
) -> ProjectResult:
    """Save setup only. Existing baselines never advance merely because of a save.

    Creation is exclusive. Replacement requires the previously loaded/saved project
    hash and refuses external edits. Atomic publication never truncates the old file.
    """
    path = path.absolute()
    if not path.name.endswith(PROJECT_SUFFIX):
        raise ValueError(f"Use the {PROJECT_SUFFIX} extension for projects.")
    if path.is_symlink():
        raise ValueError("Saving over a symbolic link is not supported.")
    animal_labels = mat_animals or {}
    if any(not isinstance(item, FileAnimals) for item in animal_labels.values()):
        raise ValueError("MATLAB animal labels must be FileAnimals records.")
    sources = tuple(
        ProjectSource(
            p.absolute(),
            phase_metrics.phase_config(phases.get(p)).phase,
            baseline_hashes.get(p),
            (analysis_metadata or {}).get(p, AnalysisMetadata()),
            animal_labels.get(p),
        )
        for p in sorted(set(paths), key=str)
    )
    _protect_sources(path, sources)
    if any(not isinstance(s.analysis_metadata, AnalysisMetadata) for s in sources):
        raise ValueError("Analysis metadata must contain validated AnalysisMetadata records.")
    if mat_task not in MATLAB_TASKS:
        raise ValueError("MATLAB task must be PRL, FR, EXT, PR, or null.")
    checks = check_sources({s.path: s.sha256 for s in sources})
    observed = {c.path: c.current_sha256 for c in checks}
    sources = tuple(
        ProjectSource(
            s.path, s.phase, s.sha256 or observed[s.path], s.analysis_metadata, s.mat_animals
        )
        for s in sources
    )
    checks = tuple(
        SourceCheck(
            c.path,
            c.current_sha256,
            c.current_sha256,
            "unchanged",
            "Fingerprint recorded; import required before export.",
        )
        if c.status == "unverified" and c.current_sha256 is not None
        else c
        for c in checks
    )
    payload = (
        json.dumps(
            {
                "format": PROJECT_FORMAT,
                "schema_version": PROJECT_VERSION,
                "analysis_plan": analysis_plan.record() if analysis_plan else None,
                "analysis_sorts": validate_analysis_sorts(dict(analysis_sorts or {})),
                "application_version": __version__,
                "saved_at_utc": datetime.now(UTC).isoformat(),
                "analysis_configuration": analysis_configuration(),
                "discovery": {
                    "extensions": sorted(normalize_extensions(extensions)),
                    "recursive": recursive,
                },
                "mat_task": mat_task,
                "sources": [
                    {
                        "path": str(s.path),
                        "phase": s.phase,
                        "sha256": s.sha256,
                        "analysis_metadata": asdict(s.analysis_metadata),
                        "mat_animals": None if s.mat_animals is None else s.mat_animals.record(),
                    }
                    for s in sources
                ],
            },
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")
    project = _parse(payload, path)

    def check_destination(*, validate_existing: bool) -> None:
        _protect_sources(path, sources)
        if path.is_symlink():
            raise ValueError("Saving over a symbolic link is not supported.")
        if expected_project_sha256 is None:
            if path.exists():
                raise FileExistsError(
                    "Destination exists. Use Save for the open project, or a new filename."
                )
        else:
            if validate_existing:
                existing = _read_payload(path)
                digest = hashlib.sha256(existing).hexdigest()
            else:
                # Final check also detects edits/replacements during the read.
                digest = source_sha256(path)
            if digest != expected_project_sha256:
                raise ValueError(
                    "Project changed outside this window; reopen it or Save As a new file."
                )

            if validate_existing:
                _parse(existing, path)

    lock = path.with_name(f".{path.name}.lock")
    lock_fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(lock_fd)
    temp = None
    try:
        check_destination(validate_existing=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        temp = Path(temp_name)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        check_destination(validate_existing=False)
        if expected_project_sha256 is None:
            os.link(temp, path)  # Atomic and exclusive, including concurrent creators.
        else:
            os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
        lock.unlink()
    return ProjectResult(project, path, hashlib.sha256(payload).hexdigest(), checks)
