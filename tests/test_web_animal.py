"""Animal analysis web adapter exercises the same asynchronous analysis worker."""

import pytest
from qt_helpers import wait_until

from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.gui.web_animal import apply, configuration, page
from trial_cruncher.gui.window import MainWindow


def test_analysis_preview_and_disable(app, phase_input):
    window = MainWindow()
    path = phase_input()
    try:
        window.add_paths([str(path)])
        wait_until(app, lambda: window._worker is None)
        window.phase_assignments = {path: "Reversal"}
        window.metadata_assignments = {path: AnalysisMetadata("A", included=True)}
        window.import_selected_files()
        wait_until(app, lambda: window._import_worker is None)
        assert configuration(window)["conditions"] == ["A"]
        apply(
            window,
            {
                "design": "within-subjects",
                "conditions": ["A"],
                "phases": ["Reversal"],
            },
        )
        wait_until(app, lambda: window._analysis_worker is None)
        assert configuration(window)["ready"]
        result = page(window, "animal_metrics.csv", 0, 10)
        assert result["rows"] and result["total"] >= len(result["rows"])
        with pytest.raises(ValueError):
            page(window, "other.csv", 0, 10)
        window.apply_metadata_assignments({path: AnalysisMetadata("B", included=True)})
        assert not configuration(window)["ready"]
        with pytest.raises(ValueError, match="unavailable"):
            page(window, "animal_metrics.csv", 0, 10)
        apply(window, None)
        assert window.analysis_plan is None
    finally:
        window.close()


def test_changed_source_invalidates_preview(app, phase_input):
    window = MainWindow()
    path = phase_input()
    try:
        window.add_paths([str(path)])
        wait_until(app, lambda: window._worker is None)
        window.phase_assignments = {path: "Reversal"}
        window.metadata_assignments = {path: AnalysisMetadata("A", included=True)}
        window.import_selected_files()
        wait_until(app, lambda: window._import_worker is None)
        apply(
            window,
            {
                "design": "within-subjects",
                "conditions": ["A"],
                "phases": ["Reversal"],
            },
        )
        wait_until(app, lambda: window._analysis_worker is None)
        window.invalidate_animal_preview()
        path.write_text(path.read_text() + "\n")
        apply(
            window,
            {
                "design": "within-subjects",
                "conditions": ["A"],
                "phases": ["Reversal"],
            },
        )
        wait_until(app, lambda: window._analysis_worker is None)
        state = configuration(window)
        assert not state["ready"]
        assert "re-import" in state["error"].lower()
        assert path in window._source_issues
    finally:
        window.close()


def test_comparison_displays_assigned_conditions_values_and_reasons(app, phase_input):
    from trial_cruncher.aggregation import AnalysisPlan, build_analysis
    from trial_cruncher.processing import import_medpc_file

    results = {}

    def add(subject, condition, codes, *, excluded=False):
        path = phase_input(codes, name=f"file-{len(results)}.txt")
        path.write_text(path.read_text().replace("Subject: 0007", f"Subject: {subject}"))
        annotation = AnalysisMetadata(
            condition, included=not excluded, inclusion_reason="Retest" if excluded else None
        )
        results[path] = import_medpc_file(path, "Reversal", annotation)

    add("001", "Vehicle_control", (7, 7))
    add("001", "Drug_A", (1, 1))
    add("002", "Vehicle_control", (1, 7))
    add("002", "Vehicle_control", (1,))
    add("002", "Drug_A", (7,), excluded=True)
    add("003", "Vehicle_control", (1, 7))
    plan = AnalysisPlan("within-subjects", ("Vehicle_control", "Drug_A"), ("Reversal",))
    window = MainWindow()
    try:
        window.analysis_plan = plan
        window._web_analysis_tables = build_analysis(plan, results, list(results))
        shown = page(window, "condition_comparison.csv", 0, 100)
        columns = shown["headers"]
        vehicle = columns.index('["Vehicle_control", "Reversal"]')
        drug = columns.index('["Drug_A", "Reversal"]')
        subject = columns.index("ID")
        metric = columns.index("metric")
        groups = columns.index("treatment_group")
        assert shown["display_headers"][groups] == "Assigned conditions"
        assert shown["display_headers"][vehicle] == '["Vehicle_control", "Reversal"]'
        checked = set()
        for row_number, row in enumerate(shown["rows"]):
            if row[subject] == "001" and row[metric] == "Phase proportion correct":
                assert row[groups] == "Drug_A, Vehicle_control"
                assert float(row[vehicle]) == 0.0
                assert float(row[drug]) == 1.0
                checked.add("zero")
            if row[subject] == "002" and row[metric] == "Phase proportion correct":
                assert "Multiple Included" in row[vehicle]
                assert len(shown["cell_details"][row_number][vehicle].splitlines()) == 2
                assert row[drug] == "Excluded"
                assert "Source:" in shown["cell_details"][row_number][drug]
                checked.add("ambiguous")
            if row[subject] == "003" and row[metric] == "Phase proportion correct":
                assert row[drug] == "Missing selected recording"
                checked.add("missing")
            if row[subject] == "001" and row[metric] == "Win-stay, correct lever":
                assert "No eligible conditioning choices" in row[vehicle]
                assert shown["cell_details"][row_number][vehicle]
                checked.add("unavailable")
        assert checked == {"zero", "ambiguous", "missing", "unavailable"}
        between = AnalysisPlan("between-subjects", ("Vehicle_control", "Drug_A"), ("Reversal",))
        window._web_analysis_tables = build_analysis(between, results, list(results))
        comparison = page(window, "condition_comparison.csv", 0, 100)
        row = next(
            row
            for row in comparison["rows"]
            if row[subject] == "003" and row[metric] == "Phase proportion correct"
        )
        assert row[drug] == "Outside group"
        audit = page(window, "analysis_audit.csv", 0, 10)
        assert audit["headers"][:5] == [
            "ID",
            "Treatment",
            "Phase",
            "recording_proportion_correct",
            "disposition",
        ]
    finally:
        window.close()


def test_animal_sort_uses_raw_values_before_pagination_and_missing_last(app):
    import json

    import pandas as pd

    from trial_cruncher.gui.web_bridge import WebBridge

    window = MainWindow()
    window._web_analysis_tables = {
        "animal_metrics.csv": pd.DataFrame(
            [
                {"ID": f"{i:03}", "metric": "rate", "value": value, "Treatment": cond}
                for i, (value, cond) in enumerate(
                    [(None, "A"), (10.000001, "B"), (2.0, "B"), (2.0, "A")] * 30
                )
            ],
            dtype=object,
        )
    }
    bridge = WebBridge(window)
    try:
        rules = [
            {"column": "value", "descending": True},
            {"column": "Treatment", "descending": False},
        ]
        assert json.loads(bridge.animalSort("animal_metrics.csv", json.dumps(rules)))["ok"]
        first = page(window, "animal_metrics.csv", 0, 50)
        second = page(window, "animal_metrics.csv", 50, 50)
        last = page(window, "animal_metrics.csv", 100, 50)
        col = first["headers"].index("value")
        assert float(first["rows"][0][col]) == pytest.approx(10.000001, abs=0.00001)
        assert all(row[col] == "" for row in last["rows"][-20:])
        assert first["sort_rules"] == second["sort_rules"] == rules
        combined = first["rows"] + second["rows"] + last["rows"]
        condition = first["headers"].index("Treatment")
        # 30 larger numbers sort first. Tied numeric values span both pages,
        # so the secondary treatment ordering exercises the full table.
        assert [(float(r[col]), r[condition]) for r in combined[30:90]] == (
            [(2.0, "A")] * 30 + [(2.0, "B")] * 30
        )
        subject = first["headers"].index("ID")
        assert [r[subject] for r in combined[30:60]] == [f"{i:03}" for i in range(3, 120, 4)]
        assert json.loads(bridge.animalSort("animal_metrics.csv", json.dumps(rules * 2))).get(
            "error"
        )
        assert json.loads(bridge.animalResetSort("animal_metrics.csv"))["ok"]
        assert "animal_metrics.csv" not in window.analysis_sorts
    finally:
        window.close()


def test_animal_chart_projection_pairing_axes_and_metrics(app, phase_input):
    from trial_cruncher.aggregation import AnalysisPlan, build_analysis
    from trial_cruncher.gui.web_animal import chart
    from trial_cruncher.processing import import_medpc_file

    results = {}

    def add(subject, condition, phase, codes):
        p = phase_input(codes, name=f"{subject}_{condition}_{phase}.txt")
        p.write_text(p.read_text().replace("Subject: 0007", f"Subject: {subject}"))
        results[p] = import_medpc_file(p, phase, AnalysisMetadata(condition, included=True))

    add("001", "Vehicle", "Acquisition", (1, 1, 1, 7))
    add("001", "Vehicle", "Reversal", (1, 7, 7, 7))
    add("001", "Drug", "Acquisition", (1, 1, 1, 1))
    add("001", "Drug", "Reversal", (1, 1, 1, 2, 7))
    add("002", "Vehicle", "Acquisition", (1, 7, 1, 1))
    add("002", "Drug", "Acquisition", (1, 1, 7, 7))

    plan = AnalysisPlan("within-subjects", ("Vehicle", "Drug"), ("Acquisition", "Reversal"))
    window = MainWindow()
    try:
        window.analysis_plan = plan
        window._web_analysis_tables = build_analysis(plan, results, list(results))

        by_phase = chart(window, "", "phase")
        assert by_phase["metric"] == "prl.phase.proportion_correct"
        assert by_phase["can_choose_axis"] is True
        assert by_phase["pair_axis"] == "phase"
        assert (by_phase["y_min"], by_phase["y_max"]) == (0.0, 1.0)
        assert by_phase["ticks"] == [0, 0.25, 0.5, 0.75, 1]
        assert [c["label"] for c in by_phase["cells"]] == [
            "Vehicle · Acquisition",
            "Vehicle · Reversal",
            "Drug · Acquisition",
            "Drug · Reversal",
        ]
        a1 = next(a for a in by_phase["animals"] if a["id"] == "001")
        assert a1["segments"] == [[0, 1], [2, 3]]
        assert a1["points"][0]["value"] == pytest.approx(0.75)
        assert a1["points"][0]["fraction"] == "3/4"

        by_cond = chart(window, "prl.phase.proportion_correct", "condition")
        assert by_cond["pair_axis"] == "condition"
        assert [c["label"] for c in by_cond["cells"]] == [
            "Vehicle · Acquisition",
            "Drug · Acquisition",
            "Vehicle · Reversal",
            "Drug · Reversal",
        ]
        a2 = next(a for a in by_cond["animals"] if a["id"] == "002")
        assert a2["segments"] == [[0, 1]]  # Complete pair in Acquisition, missing Reversal

        crit = chart(window, "criterion_choice_ordinal", "phase")
        assert crit["unit"] == "trial"
        assert crit["has_pooled"] is False
        a1_crit = next(a for a in crit["animals"] if a["id"] == "001")
        assert a1_crit["points"][0]["value"] == 3
        assert a1_crit["points"][1]["value"] is None
        assert "not reached" in a1_crit["points"][1]["reason"]

        with pytest.raises(ValueError, match="Unknown analysis metric"):
            chart(window, "unknown.metric", "")
    finally:
        window.close()


@pytest.mark.parametrize("peak", [0, 1, 2, 3, 4, 5])
def test_animal_chart_integer_ticks(app, phase_input, peak):
    from trial_cruncher.aggregation import AnalysisPlan, build_analysis
    from trial_cruncher.gui.web_animal import chart
    from trial_cruncher.processing import import_medpc_file

    path = phase_input((7,) * peak + (1, 1, 1))
    result = import_medpc_file(path, "Reversal", AnalysisMetadata("A", included=True))
    window = MainWindow()
    try:
        window.analysis_plan = AnalysisPlan("within-subjects", ("A",), ("Reversal",))
        window._web_analysis_tables = build_analysis(window.analysis_plan, {path: result}, [path])
        for metric, value in [
            ("prl.incorrect_choice_count", peak),
            ("criterion_choice_ordinal", peak + 3),
        ]:
            data = chart(window, metric)
            assert data["animals"][0]["points"][0]["value"] == value
            ticks = data["ticks"]
            assert ticks == sorted(set(ticks))
            assert all(isinstance(tick, int) for tick in ticks)
            assert ticks[0] == 0 and ticks[-1] == data["y_max"] >= value
    finally:
        window.close()


def test_web_animal_visual_plot_and_compact_export_toggle(app, phase_input, tmp_path, monkeypatch):
    import json
    import os

    from openpyxl import load_workbook
    from PySide6.QtWidgets import QFileDialog
    from qt_helpers import javascript

    from trial_cruncher.gui.web_shell import WebShell

    if os.environ.get("TRIAL_CRUNCHER_WEBENGINE_TESTS") != "1":
        pytest.skip("Requires the embedded Chromium runtime")

    a = phase_input((7, 7, 1, 1, 1), name="a_veh.txt")
    b = phase_input((1, 7, 7, 7), name="a_drug.txt")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    shell = WebShell()
    shell.show()
    ctrl = shell.controller

    def js(code):
        return javascript(app, shell.page, code)

    def click(selector):
        query = f"document.querySelector({json.dumps(selector)})"
        wait_until(app, lambda: js(f"!!{query} && !{query}.disabled"), timeout=15)
        js(f"{query}.click()")

    try:
        wait_until(app, lambda: js("Boolean(window.trialReady)"), timeout=20)
        ctrl.add_paths([str(a), str(b)])
        wait_until(app, lambda: not ctrl._is_working())
        ctrl.phase_assignments = {a: "Reversal", b: "Reversal"}
        ctrl.metadata_assignments = {
            a: AnalysisMetadata("Vehicle", included=True),
            b: AnalysisMetadata("Drug", included=True),
        }
        click("[data-action=import]")
        wait_until(
            app, lambda: len(ctrl.import_results) == 2 and not ctrl._is_working(), timeout=15
        )

        click("[data-action=animal-analysis]")
        wait_until(app, lambda: js("!!document.querySelector('#animal-dialog')"))
        js(
            "(() => {"
            "const d = document.querySelector('#animal-dialog');"
            "d.querySelector('select').value = 'within-subjects';"
            "d.querySelectorAll('fieldset input[type=checkbox]').forEach(c => {"
            " c.checked = true; });"
            "d.querySelector('button.primary').click();"
            "})()"
        )
        wait_until(
            app,
            lambda: js("document.querySelectorAll('#animal-dialog .animal-dot').length === 2"),
            timeout=15,
        )
        assert js("document.querySelectorAll('#animal-dialog .animal-pair-line').length === 1")
        assert js("document.querySelectorAll('#animal-dialog .chart-pool-mark').length === 2")
        js("document.querySelector('#animal-dialog .animal-dot').dispatchEvent(new Event('click'))")
        readout = js("document.querySelector('#animal-dialog .animal-chart-readout').textContent")
        assert "ID 0007" in readout and "0.6000" in readout and "0.2500" in readout
        js(
            "const metric = document.querySelector('.animal-chart-metric');"
            "metric.value = 'criterion_choice_ordinal';"
            "metric.dispatchEvent(new Event('change'))"
        )
        wait_until(app, lambda: js("document.querySelectorAll('.animal-dot').length === 1"))
        labels = js("Array.from(document.querySelectorAll('.chart-tick'), t => t.textContent)")
        grid = js(
            "Array.from(document.querySelectorAll('.chart-grid'), l => +l.getAttribute('y1'))"
        )
        dot_y = js("+document.querySelector('.animal-dot').getAttribute('cy')")
        ticks = [int(label) for label in labels]
        assert ticks == sorted(set(ticks))
        # Criterion was reached at trial 5. Project each label from the plotted dot and baseline.
        for tick, y in zip(ticks, grid, strict=True):
            assert y == pytest.approx(grid[0] + (dot_y - grid[0]) * tick / 5)
        js("document.querySelector('#animal-dialog').close()")
        wait_until(app, lambda: js("!document.querySelector('#animal-dialog')"))

        click("[data-workflow=export]")
        wait_until(app, lambda: js("!document.querySelector('#include-animal-analysis').disabled"))
        assert "Animal Comparison" in js("document.querySelector('#compact-analysis-option').title")
        click("#include-animal-analysis")
        js("document.querySelector('#export-folder-name').value = 'with-animal-sheets'")
        click("[data-action=export-excel]")
        wait_until(
            app,
            lambda: (
                bool(list(tmp_path.glob("with-animal-sheets/results.xlsx")))
                and not ctrl._is_working()
            ),
            timeout=20,
        )
        book = load_workbook(tmp_path / "with-animal-sheets" / "results.xlsx", read_only=True)
        assert book.sheetnames == ["Data", "Trials", "Metadata", "Animal Comparison"]
        assert book["Animal Comparison"]["A2"].value == "0007"
        manifest = json.loads((tmp_path / "with-animal-sheets" / "manifest.json").read_text())
        assert manifest["sheets"] == book.sheetnames
        assert manifest["aggregation"]["tables"] == ["Animal Comparison"]
        book.close()
    finally:
        shell.close()
        app.processEvents()
