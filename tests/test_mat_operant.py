"""FR, EXT, and PR MATLAB scores, filename prefills, and Med-PC cross-check."""

import csv
import json
from pathlib import Path

from scipy.io import savemat

from trial_cruncher.compact_results import data_reasons, data_values
from trial_cruncher.exporters import export_import_results
from trial_cruncher.mat_animals import prefill_file, set_animal_count, set_animal_field
from trial_cruncher.mat_names import parse_mat_filename, phase_task_hint
from trial_cruncher.mat_operant import PR_RATIOS, breakpoint_for
from trial_cruncher.medpc_session import display_cards, operant_cross_check
from trial_cruncher.processing import import_medpc_file, import_recording
from trial_cruncher.projects import load_project, save_project


def _write(path: Path, epocs: dict, date: str = "2026-Jan-03") -> None:
    savemat(path, {"data": {"info": {"date": date}, "epocs": epocs}})


def _pulse(onsets, offset=None):
    data = {"onset": list(onsets)}
    if offset is not None:
        data["offset"] = list(offset)
    return data


def _row(result, animal=None):
    from trial_cruncher.compact_results import DATA_COLUMNS

    return dict(zip(DATA_COLUMNS, data_values(result, animal), strict=True))


def _session(path, **counts):
    """One animal. House light runs from 10 s to 70 s unless overridden."""
    house = counts.pop("house", ([10.0], [70.0]))
    epocs = {"aHL_": _pulse(*house)}
    for role, name in (("active", "aRL_"), ("inactive", "aLL_"), ("reward", "aRw_")):
        if role in counts:
            epocs[name] = _pulse(counts[role])
    _write(path, epocs)
    return path


def test_filename_prefills_and_does_not_guess():
    example = "2222_FR1-3_Treatment_3333_Ext1_Treatment.mat"
    one, two = parse_mat_filename(example, animals=2)
    assert (one.subject_id, one.phase, one.treatment) == ("2222", "FR1-3", "Treatment")
    assert (two.subject_id, two.phase, two.treatment) == ("3333", "Ext1", "Treatment")

    blank_treatment = parse_mat_filename("2222_FR1-3_NA_3333_Ext1_na.mat", animals=2)
    assert blank_treatment[0].treatment is None
    assert blank_treatment[1].treatment is None
    assert blank_treatment[0].phase == "FR1-3"

    assert parse_mat_filename("2771_2772_block.mat", animals=2) == (
        parse_mat_filename("nope.mat", animals=2)
    )
    assert parse_mat_filename("2771_2772_block.mat", animals=2)[0].subject_id is None
    assert (
        parse_mat_filename("2222_FR1-3_Treatment_3333_Ext1_Treatment_extra.mat", animals=2)[
            1
        ].subject_id
        is None
    )

    (single,) = parse_mat_filename("M17_day2_block.mat", animals=1)
    assert single.subject_id == "M17"
    assert single.phase is None and single.treatment is None
    assert parse_mat_filename(example, animals=1)[0].subject_id == "2222"


def test_user_edits_win_over_the_filename_and_are_saved(tmp_path):
    name = "2222_FR1-3_Treatment_3333_Ext1_Treatment.mat"
    labels = set_animal_count(prefill_file(name, 1), name, 2)
    assert labels.labels[0].subject_id == "2222"
    edited = set_animal_field(labels, 1, "subject_id", "9999")
    edited = set_animal_field(edited, 0, "treatment", "Kept")
    again = set_animal_count(edited, name, 2)
    assert again.labels[1].subject_id == "9999"
    assert again.labels[0].treatment == "Kept"
    assert again.labels[0].phase == "FR1-3"

    source = tmp_path / name
    _session(source, active=[12.0], inactive=[], reward=[12.0])
    # Second animal needs its own stores for a full score; the override is what matters.
    project = tmp_path / "study.tcproj.json"
    saved = save_project(
        project,
        [source],
        {},
        {},
        extensions=[".mat"],
        recursive=False,
        mat_animals={source: edited},
    )
    loaded = load_project(project).project.sources[0].mat_animals
    assert loaded.labels[1].subject_id == "9999"
    assert loaded.labels[0].treatment == "Kept"
    assert saved.project.sources[0].mat_animals == loaded

    result = import_recording(source, mat_task="fr", animals=loaded)
    assert result.animal_scores[1].session.subject_id == "9999"
    assert result.animal_scores[0].analysis_metadata.condition == "Kept"


def test_ttl_mapping_duration_latency_and_rates(tmp_path):
    path = _session(
        tmp_path / "M17_fr.mat",
        active=[12.0, 22.0],
        inactive=[30.0],
        reward=[12.5],
    )
    result = import_recording(path, "Acquisition", mat_task="fr")
    row = _row(result)
    assert row["ID"] == "M17"
    assert row["Phase"] == "Acquisition"
    assert row["Active presses"] == 2
    assert row["Inactive presses"] == 1
    assert row["Rewards"] == 1
    assert row["Session duration (s)"] == 60
    assert row["Latency to first active press (s)"] == 2
    assert row["Active presses/min"] == 2
    assert row["Inactive presses/min"] == 1
    assert row["Breakpoint"] is None
    event = result.session.events[0]
    assert event.name == "active_press"
    assert event.timestamp_s == 2
    assert event.raw_values["value"] == 12.0
    assert result.summary is None
    assert result.session.metadata["time_origin"] == "house light onset"


def test_bare_store_names_and_ambiguous_aliases(tmp_path):
    path = tmp_path / "bare.mat"
    _write(
        path,
        {
            "aHL": _pulse([0.0], [30.0]),
            "aRL": _pulse([5.0]),
            "aLL": _pulse([]),
            "aRw": _pulse([5.0, 9.0]),
        },
    )
    result = import_recording(path, mat_task="fr")
    assert _row(result)["Active presses"] == 1
    assert _row(result)["Rewards"] == 2

    both = tmp_path / "both.mat"
    _write(
        both,
        {
            "aHL_": _pulse([0.0], [30.0]),
            "aRL_": _pulse([1.0]),
            "aRL": _pulse([2.0]),
            "aLL_": _pulse([]),
            "aRw_": _pulse([]),
        },
    )
    ambiguous = import_recording(both, mat_task="fr")
    assert _row(ambiguous)["Active presses"] is None
    assert "aRL_" in data_reasons(ambiguous)["Active presses"]


def test_two_animal_split_uses_a_and_b_stores(tmp_path):
    path = tmp_path / "2222_FR1-3_Treatment_3333_Ext1_Treatment.mat"
    _write(
        path,
        {
            "aHL_": _pulse([10.0], [70.0]),
            "aRL_": _pulse([12.0, 20.0, 30.0]),
            "aLL_": _pulse([15.0]),
            "aRw_": _pulse([12.0]),
            "bHL_": _pulse([100.0], [160.0]),
            "bRL_": _pulse([110.0]),
            "bLL_": _pulse([120.0, 130.0]),
            "bRw_": _pulse([110.0, 140.0]),
        },
    )
    labels = prefill_file(path.name, 2)
    result = import_recording(path, mat_task="fr", animals=labels)
    assert len(result.animal_scores) == 2
    first, second = (_row(result, animal) for animal in result.animal_scores)
    assert first["ID"] == "2222"
    assert first["Phase"] == "FR1-3"
    assert first["Treatment"] == "Treatment"
    assert first["Active presses"] == 3
    assert first["Rewards"] == 1
    assert second["ID"] == "3333"
    assert second["Phase"] == "Ext1"
    assert second["Active presses"] == 1
    assert second["Inactive presses"] == 2
    assert second["Rewards"] == 2
    assert second["Latency to first active press (s)"] == 10
    assert result.session.subject_id == "2222"
    assert result.animal_scores[1].session.metadata["mat_channel"] == "b"

    folder = export_import_results({path: result}, [path], tmp_path, profile="compact")
    with (folder / "data.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [row["ID"] for row in rows] == ["2222", "3333"]
    assert rows[0]["Active presses"] == "3"
    assert rows[1]["Active presses"] == "1"
    with (folder / "trials.csv").open(newline="") as stream:
        assert list(csv.DictReader(stream)) == []


def test_extinction_rewards_are_blank_and_breakpoint_follows_the_ratio_list(tmp_path):
    ext = _session(tmp_path / "E9_ext.mat", active=[11.0, 12.0], inactive=[13.0], reward=[11.0])
    extinction = import_recording(ext, mat_task="ext")
    assert _row(extinction)["Active presses"] == 2
    assert _row(extinction)["Rewards"] is None
    assert data_reasons(extinction)["Rewards"] == "Extinction does not score rewards."
    assert all(event.name != "reward" for event in extinction.session.events)

    assert breakpoint_for(0) == (None, "No ratio was completed.")
    assert [breakpoint_for(index)[0] for index in range(1, len(PR_RATIOS) + 1)] == list(PR_RATIOS)
    pr = _session(
        tmp_path / "P4_pr.mat",
        active=[11.0] * 4,
        inactive=[],
        reward=[12.0, 20.0, 30.0, 40.0],
    )
    scored = import_recording(pr, mat_task="pr")
    assert _row(scored)["Rewards"] == 4
    assert _row(scored)["Breakpoint"] == 5
    none = import_recording(
        _session(tmp_path / "P0_pr.mat", active=[], inactive=[], reward=[]), mat_task="pr"
    )
    assert _row(none)["Breakpoint"] is None
    assert "No ratio was completed" in data_reasons(none)["Breakpoint"]


def _medpc(path: Path, program: str, values: list[int], **scalars) -> Path:
    lines = [
        "File: synthetic",
        "Start Date: 01/03/26",
        "Subject: M17",
        f"MSN: {program}",
    ]
    lines += [f"{name}: {value}" for name, value in scalars.items()]
    lines.append("E:")
    lines.append("  0: " + " ".join(str(value) for value in values))
    path.write_text("\n".join(lines) + "\n")
    return path


def test_cross_check_flags_mismatches_and_skips_the_fr_off_by_one(tmp_path):
    mat = _session(
        tmp_path / "M17_fr.mat",
        active=[12.0] * 100,
        inactive=[],
        reward=[12.0] * 100,
    )
    scored = import_recording(mat, mat_task="fr")
    glitch = import_medpc_file(
        _medpc(
            tmp_path / "glitch.txt",
            "Acquisition nosepoke pellet",
            [99, 0, 0, 0, 0, 0, 100],
            A=1,
        )
    )
    check = operant_cross_check(glitch.medpc_display, scored.session)
    assert check["status"] == "match"
    assert check["lines"] == ["MATLAB totals match these Med-PC counters."]

    mismatch = import_medpc_file(
        _medpc(
            tmp_path / "mismatch.txt",
            "Acquisition nosepoke pellet",
            [4, 1, 0, 2, 0, 0, 3],
            A=1,
        )
    )
    flagged = operant_cross_check(mismatch.medpc_display, scored.session)
    assert flagged["status"] == "mismatch"
    assert any(line.startswith("Active presses:") for line in flagged["lines"])
    assert any(line.startswith("Rewards:") for line in flagged["lines"])

    ext_mat = import_recording(
        _session(tmp_path / "M17_ext.mat", active=[11.0] * 9, inactive=[12.0, 13.0], reward=[11.0]),
        mat_task="ext",
    )
    ext_file = import_medpc_file(
        _medpc(tmp_path / "ext.txt", "Extinction nosepoke pellet", [9, 2, 0])
    )
    assert operant_cross_check(ext_file.medpc_display, ext_mat.session)["status"] == "match"

    results = {
        mat: scored,
        glitch.source_file: glitch,
        mismatch.source_file: mismatch,
    }
    cards = display_cards(results, mat)
    by_file = {card["source_file"]: card for card in cards}
    assert by_file["glitch.txt"]["mat_cross_check"]["status"] == "match"
    assert by_file["mismatch.txt"]["mat_cross_check"]["status"] == "mismatch"
    folder = export_import_results(results, list(results), tmp_path, profile="compact")
    with (folder / "data.csv").open(newline="") as stream:
        exported = list(csv.DictReader(stream))
    assert [row["Source file"] for row in exported] == [str(mat.resolve())]
    manifest = json.loads((folder / "manifest.json").read_text())
    assert {item["status"] for item in manifest["inputs"]} == {"exported", "display_only"}


def test_phase_names_do_not_choose_the_task():
    assert phase_task_hint("Ext1", "fr") == "Phase Ext1 looks like EXT, not FR."
    assert phase_task_hint("FR1-3", "fr") is None
    assert phase_task_hint("Treatment", "ext") is None
    assert phase_task_hint("PRL", "fr") == "Phase PRL looks like PRL, not FR."


def test_mixed_fr_and_ext_file_uses_each_animals_task_and_saves_the_override(tmp_path):
    path = tmp_path / "2222_FR1-3_Treatment_3333_Ext1_Treatment.mat"
    _write(
        path,
        {
            "aHL_": _pulse([10.0], [70.0]),
            "aRL_": _pulse([12.0, 14.0, 16.0, 18.0]),
            "aLL_": _pulse([]),
            "aRw_": _pulse([12.0, 16.0]),
            "bHL_": _pulse([10.0], [70.0]),
            "bRL_": _pulse([12.0, 20.0, 30.0]),
            "bLL_": _pulse([15.0]),
            "bRw_": _pulse([12.0]),
        },
    )
    labels = prefill_file(path.name, 2)
    both_fr = import_recording(path, mat_task="fr", animals=labels)
    # Ext1 is only a phase label, so animal 2 is still FR until an override is set.
    assert both_fr.animal_scores[1].session.metadata["mat_task"] == "fr"
    assert _row(both_fr, both_fr.animal_scores[1])["Rewards"] == 1

    edited = set_animal_field(labels, 1, "task", "ext")
    mixed = import_recording(path, mat_task="fr", animals=edited)
    fr_animal, ext_animal = mixed.animal_scores
    assert fr_animal.session.metadata["mat_task"] == "fr"
    assert fr_animal.session.metadata["mat_file_task"] == "fr"
    assert ext_animal.session.metadata["mat_task"] == "ext"
    assert ext_animal.session.metadata["phase"] == "Ext1"
    assert _row(mixed, fr_animal)["Rewards"] == 2
    assert _row(mixed, fr_animal)["Active presses"] == 4
    assert _row(mixed, ext_animal)["Active presses"] == 3
    assert _row(mixed, ext_animal)["Inactive presses"] == 1
    assert _row(mixed, ext_animal)["Rewards"] is None
    assert data_reasons(mixed, ext_animal)["Rewards"] == "Extinction does not score rewards."

    project = tmp_path / "mixed.tcproj.json"
    save_project(
        project,
        [path],
        {},
        {},
        extensions=[".mat"],
        recursive=False,
        mat_task="fr",
        mat_animals={path: edited},
    )
    loaded = load_project(project).project
    assert loaded.mat_task == "fr"
    assert loaded.sources[0].mat_animals.labels[0].task is None
    assert loaded.sources[0].mat_animals.labels[1].task == "ext"
    again = import_recording(path, mat_task=loaded.mat_task, animals=loaded.sources[0].mat_animals)
    assert again.animal_scores[1].session.metadata["mat_task"] == "ext"

    fr_medpc = _medpc(
        tmp_path / "fr.txt",
        "Acquisition nosepoke pellet",
        [4, 0, 0, 0, 0, 0, 2],
        A=1,
    )
    fr_medpc.write_text(fr_medpc.read_text().replace("Subject: M17", "Subject: 2222"))
    ext_medpc = _medpc(tmp_path / "ext.txt", "Extinction nosepoke pellet", [3, 1, 0])
    ext_medpc.write_text(ext_medpc.read_text().replace("Subject: M17", "Subject: 3333"))
    fr_result = import_medpc_file(fr_medpc)
    ext_result = import_medpc_file(ext_medpc)
    assert operant_cross_check(fr_result.medpc_display, fr_animal.session)["status"] == "match"
    assert operant_cross_check(ext_result.medpc_display, ext_animal.session)["status"] == "match"
    # The extinction animal is not compared as if it were FR.
    assert (
        operant_cross_check(fr_result.medpc_display, ext_animal.session)["status"] == "not_compared"
    )
    cards = {
        card["source_file"]: card
        for card in display_cards({path: mixed, fr_medpc: fr_result, ext_medpc: ext_result}, path)
    }
    assert cards["fr.txt"]["mat_cross_check"]["status"] == "match"
    assert cards["ext.txt"]["mat_cross_check"]["status"] == "match"

    folder = export_import_results({path: mixed}, [path], tmp_path, profile="compact")
    with (folder / "data.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [(row["ID"], row["Rewards"]) for row in rows] == [("2222", "2"), ("3333", "")]


def test_prl_subject_override_does_not_split_the_session(tmp_path):
    path = tmp_path / "H8_block.mat"
    savemat(
        path,
        {
            "data": {
                "epocs": {
                    "CL1_": {"onset": [1.0]},
                    "IL1_": {"onset": []},
                    "Pe1_": {"onset": [1.0]},
                }
            }
        },
    )
    labels = set_animal_field(prefill_file(path.name, 1), 0, "subject_id", "OVERRIDE")
    result = import_recording(path, mat_task="prl", animals=labels)
    assert result.animal_scores == ()
    assert result.session.subject_id == "OVERRIDE"
    assert result.summary is not None
    assert len(result.session.events) == 1
