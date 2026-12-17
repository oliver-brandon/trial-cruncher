"""Bulk CSV/TSV assignment parsing, ambiguity guards, and atomic cross-field saves."""

import json
import os

import pytest
from qt_helpers import javascript, wait_until

from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.bulk_assignments import parse_bulk_assignments
from trial_cruncher.exporters import export_import_results
from trial_cruncher.gui.web_assignments import (
    assignment_page,
    bulk_import_assignments,
    save_assignments,
)
from trial_cruncher.gui.web_shell import WebShell
from trial_cruncher.gui.window import MainWindow
from trial_cruncher.processing import import_medpc_file


def test_csv_tsv_bom_matching_tiers_and_master_key_subset(tmp_path):
    day1 = tmp_path / "day1" / "M17_acq.mat"
    day2 = tmp_path / "day2" / "M17_rev.mat"
    dup1 = tmp_path / "cohortA" / "same.txt"
    dup2 = tmp_path / "cohortB" / "same.txt"
    for p in (day1, day2, dup1, dup2):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("placeholder", encoding="utf-8")
    paths = [day1, day2, dup1, dup2]

    tsv = (
        "\ufeffFile\tPhase\tTreatment\tSubject ID override\tInclusion\tReason\n"
        "M17_acq\tAcquisition\tVehicle\tM17\tInclude\t\n"
        f"{day2}\tReversal\tDrug\t\tExclude\tTechnical timeout\n"
        "cohortA/same.txt\tAcquisition\tVehicle\tA01\tNot reviewed\t\n"
        "not_in_this_batch.mat\tReversal\tDrug\tM99\tInclude\t\n"
    )
    parsed = parse_bulk_assignments(tsv, paths)
    assert parsed["matched_count"] == 3
    assert parsed["unmatched_count"] == 1
    assert parsed["unmatched_examples"] == ["not_in_this_batch.mat"]
    assert parsed["present_fields"] == [
        "phase",
        "condition",
        "subject_id",
        "included",
        "inclusion_reason",
    ]
    by_id = {item["id"]: item["fields"] for item in parsed["updates"]}
    assert by_id[str(day1)] == {
        "phase": "Acquisition",
        "condition": "Vehicle",
        "subject_id": "M17",
        "included": True,
        "inclusion_reason": None,
    }
    assert by_id[str(day2)]["included"] is False
    assert by_id[str(day2)]["inclusion_reason"] == "Technical timeout"
    assert by_id[str(dup1)]["subject_id"] == "A01"

    # Ambiguous basename across folders fails closed with row number.
    with pytest.raises(ValueError, match=r"Row 2.*multiple folders"):
        parse_bulk_assignments("File,Phase\nsame.txt,Acquisition\n", paths)

    # Duplicate rows matching the same file fail closed.
    with pytest.raises(ValueError, match=r"Row 3.*multiple rows match"):
        parse_bulk_assignments("File,Phase\nM17_acq.mat,Acquisition\nM17_acq,Reversal\n", paths)

    # Invalid inclusion label fails closed.
    with pytest.raises(ValueError, match=r"Row 2.*unrecognized Inclusion"):
        parse_bulk_assignments("File,Inclusion\nM17_acq.mat,Maybe\n", paths)

    # Zero matching rows fails closed.
    with pytest.raises(ValueError, match="No rows in the table matched"):
        parse_bulk_assignments("File,Phase\nother.mat,Acquisition\n", paths)


def test_id_matches_only_effective_subject_across_sessions(tmp_path):
    fixed, repeat, other = [tmp_path / name for name in ("fixed.txt", "repeat.txt", "other.txt")]
    raw = {fixed: "M18", repeat: "M17", other: "M18"}
    parsed = parse_bulk_assignments(
        "ID,Treatment\nM17,Vehicle\nM18,Drug\nM99,Placebo",
        list(raw),
        source_subjects=raw,
        effective_subjects={fixed: "M17", repeat: "M17", other: "M18"},
    )
    assert {item["id"]: item["fields"]["condition"] for item in parsed["updates"]} == {
        str(fixed): "Vehicle",
        str(repeat): "Vehicle",
        str(other): "Drug",
    }
    assert parsed["unmatched_count"] == 1
    assert parsed["unmatched_examples"] == ["M99"]


def test_stale_id_is_unmatched_unless_it_identifies_another_animal(app, phase_input):
    fixed, other = [phase_input(name=name) for name in ("fixed.txt", "other.txt")]
    window = MainWindow()
    try:
        window.metadata_assignments = {fixed: AnalysisMetadata(subject_id="M17")}
        for path in (fixed, other):
            path.write_text(path.read_text().replace("Subject: 0007", "Subject: M18"))
            window.import_results[path] = import_medpc_file(path, "Acquisition")
        window.selected_files = {fixed, other}
        parsed = bulk_import_assignments(window, "ID,Treatment\nM18,Drug")
        assert parsed["updates"] == [{"id": str(other), "fields": {"condition": "Drug"}}]

        window.selected_files = {fixed}
        with pytest.raises(ValueError, match=r"No rows.*M18"):
            bulk_import_assignments(window, "ID,Treatment\nM18,Drug")
    finally:
        window.close()


@pytest.mark.parametrize("ids", [("M17", "M18"), ("M18", "M17"), ("M17", "M17")])
def test_overlapping_id_rows_fail_in_either_order(tmp_path, ids):
    fixed = tmp_path / "fixed.txt"
    with pytest.raises(ValueError, match=r"Row [23].*filename"):
        parse_bulk_assignments(
            f"ID,Treatment\n{ids[0]},Vehicle\n{ids[1]},Drug",
            [fixed],
            source_subjects={fixed: "M18"},
            effective_subjects={fixed: "M17"},
        )


@pytest.mark.parametrize(
    ("prefix", "ids"),
    [
        ("shared", ("M17", "M18")),
        ("20261201", ("M17", "M18")),
        ("20261201", ("20261201", "20261201")),
        ("2026-12-01", ("M17", "2026-12-01")),
    ],
)
def test_ambiguous_raw_subject_requires_filename(tmp_path, prefix, ids):
    paths = [tmp_path / f"{prefix}_{subject}.mat" for subject in ("M17", "M18")]
    with pytest.raises(ValueError, match=r"Row 2.*ambiguous.*filename"):
        parse_bulk_assignments(
            f"ID,Phase\n{prefix},Acquisition",
            paths,
            source_subjects=dict.fromkeys(paths, prefix),
            effective_subjects=dict(zip(paths, ids, strict=True)),
        )


@pytest.mark.parametrize("delimiter", [",", "\t"])
@pytest.mark.parametrize("last_row", [("b", "Drug"), ("b", "Drug", "yes", "extra")])
def test_incorrect_width_rejects_whole_table(tmp_path, delimiter, last_row):
    rows = [("File", "Treatment", "Inclusion"), ("a", "Vehicle", "yes"), last_row]
    with pytest.raises(ValueError, match=rf"Row 3.*expected 3 columns, found {len(last_row)}"):
        parse_bulk_assignments(
            "\n".join(delimiter.join(row) for row in rows), [tmp_path / "a", tmp_path / "b"]
        )


@pytest.mark.parametrize("delimiter", [",", "\t"])
def test_explicit_trailing_blanks_clear_only_present_fields(tmp_path, delimiter):
    text = delimiter.join(["File", "Treatment", "Inclusion", "Reason"]) + "\na" + delimiter * 3
    parsed = parse_bulk_assignments(text, [tmp_path / "a"])
    assert parsed["updates"][0]["fields"] == {
        "condition": None,
        "included": None,
        "inclusion_reason": None,
    }


def test_subject_only_key_and_reimporting_exported_data_csv(app, phase_input, tmp_path):
    a = phase_input((1, 1, 1), name="a.txt")
    b = phase_input((7, 1, 1), name="b.txt")
    b.write_text(b.read_text().replace("Subject: 0007", "Subject: 0008"))
    results = {
        a: import_medpc_file(a, "Acquisition"),
        b: import_medpc_file(b, "Acquisition"),
    }
    window = MainWindow()
    try:
        window.selected_files = {a, b}
        window.import_results = dict(results)
        window.overview.set_files((a, b), window.import_results)

        # Subject-only key assigns treatment across matching animal recordings.
        by_subject = bulk_import_assignments(
            window, "ID,Treatment,Inclusion\n0007,Vehicle,yes\n0008,Drug,true\n"
        )
        assert by_subject["matched_count"] == 2
        updates = {item["id"]: item["fields"] for item in by_subject["updates"]}
        assert updates[str(a)] == {"condition": "Vehicle", "included": True}
        assert updates[str(b)] == {"condition": "Drug", "included": True}

        # Export compact data.csv, edit one row's ID/Phase/Treatment, and re-import it!
        out = export_import_results(
            window.import_results, [a, b], tmp_path, "csv", profile="compact"
        )
        csv_text = (out / "data.csv").read_text(encoding="utf-8")
        # Change 0008 -> M08_fixed, while leaving 0007 unchanged.
        edited = csv_text.replace("0008,Acquisition,", "M08_fixed,Reversal,Drug")
        roundtrip = bulk_import_assignments(window, edited)
        rt_updates = {item["id"]: item["fields"] for item in roundtrip["updates"]}
        assert rt_updates[str(a)]["subject_id"] is None  # Unchanged raw ID stays non-overridden.
        assert rt_updates[str(b)]["subject_id"] == "M08_fixed"
        assert rt_updates[str(b)]["phase"] == "Reversal"
        assert rt_updates[str(b)]["condition"] == "Drug"
    finally:
        window.close()


def test_atomic_cross_kind_save_rolls_back_on_validation_error(app, phase_input):
    a = phase_input(name="a.txt")
    window = MainWindow()
    try:
        window.selected_files = {a}
        window.import_results = {a: import_medpc_file(a, "Acquisition")}
        window.overview.set_files((a,), window.import_results)
        (row,) = assignment_page(window, 0, 1)["rows"]

        bad_payload = {
            "kind": "both",
            "phase_changes": [{"id": str(a), "before": "", "value": "Reversal"}],
            "metadata_changes": [
                {
                    "id": str(a),
                    "before": row["metadata"],
                    "value": {**row["metadata"], "included": False, "inclusion_reason": None},
                }
            ],
        }
        with pytest.raises(ValueError, match="reason"):
            save_assignments(window, bad_payload)
        assert window.phase_assignments == {}
        assert window.metadata_assignments == {}
        assert window.import_results[a].imported_phase == "Acquisition"

        good_payload = {
            "kind": "both",
            "phase_changes": [{"id": str(a), "before": "", "value": "Reversal"}],
            "metadata_changes": [
                {
                    "id": str(a),
                    "before": row["metadata"],
                    "value": {
                        **row["metadata"],
                        "condition": "Drug",
                        "subject_id": "M42",
                        "included": True,
                    },
                }
            ],
        }
        save_assignments(window, good_payload)
        assert window.phase_assignments == {a: "Reversal"}
        assert window.import_results[a].imported_phase == "Reversal"
        assert window.metadata_assignments[a] == AnalysisMetadata(
            "Drug", True, None, subject_id="M42"
        )
        assert window.import_results[a].effective_subject_id == "M42"
    finally:
        window.close()


@pytest.mark.skipif(
    os.environ.get("TRIAL_CRUNCHER_WEBENGINE_TESTS") != "1",
    reason="Requires the embedded Chromium runtime",
)
def test_web_editor_paste_tsv_stages_and_saves_phase_and_metadata(app, phase_input):
    a = phase_input((1, 1, 1), name="rat1.txt")
    b = phase_input((7, 7, 1), name="rat2.txt")
    shell = WebShell()
    shell.show()

    def js(code):
        return javascript(app, shell.page, code)

    try:
        wait_until(app, lambda: js("Boolean(window.trialReady)"), timeout=20)
        shell.controller.add_paths([str(a), str(b)])
        wait_until(app, lambda: js("document.querySelectorAll('#batch-table tbody tr').length===2"))
        js("document.querySelector('[data-action=\"metadata\"]').click()")
        wait_until(app, lambda: js("document.querySelectorAll('#assignments tbody tr').length===2"))
        js("document.querySelector('#assignments .bulk-import summary').click()")
        js(
            "document.querySelector('.bulk-import-text').value = "
            "'File,Treatment,Inclusion\\nrat1.txt,Vehicle,Include\\nrat2.txt,Drug';"
            "document.querySelector('#assignments [data-bulk-apply]').click()"
        )
        wait_until(
            app,
            lambda: js(
                "document.querySelector('#assignments [role=alert]').textContent.includes('Row 3')"
            ),
        )
        assert js("document.querySelector('#assignments .primary').disabled")
        tsv = (
            "File\tPhase\tTreatment\tSubject ID override\tInclusion\n"
            "rat1.txt\tAcquisition\tVehicle\tR01\tInclude\n"
            "absent.txt\tAcquisition\tVehicle\tR03\tInclude\n"
            "rat2.txt\tReversal\tDrug\tR02\t"
        )
        js(
            f"const box = document.querySelector('#assignments textarea.bulk-import-text');"
            f"box.value = {json.dumps(tsv)};"
            f"document.querySelector('#assignments [data-bulk-apply]').click();"
        )
        wait_until(
            app,
            lambda: js(
                "document.querySelector('.bulk-import-status')?.textContent.includes('Staged 2')"
            ),
        )
        assert js("!document.querySelector('.bulk-cross-kind').hidden")
        assert js(
            "document.querySelector('.bulk-import-status').textContent.includes('absent.txt')"
        )
        js("document.querySelector('#assignments .primary').click()")
        wait_until(app, lambda: js("!document.querySelector('#assignments')"))
        assert shell.controller.phase_assignments == {a: "Acquisition", b: "Reversal"}
        assert shell.controller.metadata_assignments[a].subject_id == "R01"
        assert shell.controller.metadata_assignments[b].condition == "Drug"
        assert shell.controller.metadata_assignments[b].included is None
    finally:
        shell.close()
        app.processEvents()
