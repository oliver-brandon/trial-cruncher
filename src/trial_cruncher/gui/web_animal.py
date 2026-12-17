"""Web-facing animal analysis configuration and paged review."""

import json
import math
from pathlib import Path

import pandas as pd

from trial_cruncher.analysis_plan import AnalysisPlan
from trial_cruncher.analysis_sort import SHEETS
from trial_cruncher.gui.animal_analysis import METRIC_TITLES, AnalysisModel
from trial_cruncher.gui.window import MainWindow


def configuration(window: MainWindow) -> dict:
    annotations = window.metadata_assignments.values()
    plan = window.analysis_plan
    tables = window._web_analysis_tables
    audit = tables["analysis_audit.csv"] if tables is not None else None
    return {
        "selected_count": int(audit["disposition"].eq("selected").sum())
        if audit is not None
        else 0,
        "audit_count": len(audit) if audit is not None else 0,
        "conditions": sorted(
            {a.condition for a in annotations if a.condition}
            | (set(plan.conditions) if plan else set())
        ),
        "phases": sorted(
            {
                r.phase_summary.config.phase
                for r in window.import_results.values()
                if r.phase_summary and r.phase_summary.config.phase
            }
            | (set(plan.phases) if plan else set()),
            key=lambda label: ({"acquisition": 0, "reversal": 1}.get(label.casefold(), 2), label),
        ),
        "plan": plan.record() if plan else None,
        "busy": window._analysis_worker is not None,
        "ready": getattr(window, "_web_analysis_tables", None) is not None,
        "error": getattr(window, "_web_analysis_error", None),
    }


def apply(window: MainWindow, payload: object) -> None:
    if payload is None:
        window.apply_analysis_plan(None, web=True)
        return
    if not isinstance(payload, dict) or set(payload) != {
        "design",
        "conditions",
        "phases",
    }:
        raise ValueError("Invalid analysis configuration.")
    conditions, phases = payload.get("conditions"), payload.get("phases")
    if not isinstance(conditions, list) or not isinstance(phases, list):
        raise ValueError("Invalid analysis selections.")
    plan = AnalysisPlan(payload.get("design"), tuple(conditions), tuple(phases))
    available = configuration(window)
    if not set(plan.conditions).issubset(available["conditions"]) or not set(plan.phases).issubset(
        available["phases"]
    ):
        raise ValueError("Analysis selections are no longer available.")
    window.apply_analysis_plan(plan, web=True)


def _assigned_conditions(evidence_json: str) -> str | None:
    return _assigned_conditions_from_cells(json.loads(evidence_json))


def _assigned_conditions_from_cells(evidence: dict) -> str | None:
    conditions = {json.loads(key)[0] for key, info in evidence.items() if info["sources"]}
    return ", ".join(sorted(conditions)) or None


def _recording_accuracy(window, source_file):
    result = window.import_results.get(Path(source_file))
    if result and result.summary:
        return next(m for m in result.summary.metrics if m.name == "prl.proportion_correct")
    return None


def _sorted_positions(window, table, frame, rules):
    signature = tuple((r["column"], r["descending"]) for r in rules)
    cached = window._web_sort_cache.get(table)
    if cached is not None and cached[0] is frame and cached[1] == signature:
        return cached[2]

    # Only sort the requested keys. Individual evidence JSON can be wide and is
    # needed only for the displayed page unless it is explicitly a sort key.
    keys = {}
    directions = []
    for column, descending in signature:
        if column == "recording_proportion_correct" and table == "analysis_audit.csv":
            values = frame["Source file"].map(lambda path: _recording_accuracy(window, path))
            values = values.map(lambda m: m.value if m is not None else None)
        elif column == "treatment_group" and table == "condition_comparison.csv":
            values = frame["cell_evidence_json"].map(_assigned_conditions)
        elif column == "metric" and column in frame:
            values = frame[column].replace(METRIC_TITLES)
        elif column in frame:
            values = frame[column]
        else:
            continue  # A condition/phase column may be outside the current scope.
        keys[column] = values.reset_index(drop=True)
        directions.append(not descending)

    positions = (
        pd.DataFrame(keys)
        .sort_values(list(keys), ascending=directions, na_position="last", kind="stable")
        .index
        if keys
        else range(len(frame))
    )
    window._web_sort_cache[table] = (frame, signature, positions)
    return positions


def page(window: MainWindow, table: str, offset: int, limit: int) -> dict:
    tables = window._web_analysis_tables
    if not tables or table not in SHEETS or table not in tables:
        raise ValueError("Analysis results are unavailable.")
    if offset < 0 or not 1 <= limit <= 250:
        raise ValueError("Invalid page.")
    frame = tables[table]
    rules = window.analysis_sorts.get(table)
    if rules is None:
        rules = [
            {"column": key, "descending": False}
            for key in ("metric", "Phase", "ID", "Treatment")
            if key in frame
        ]
    positions = _sorted_positions(window, table, frame, rules)

    preferred = {
        "pooled_metrics.csv": [
            "Treatment",
            "Phase",
            "metric",
            "pooled_value",
            "valid_animal_n",
            "sum_numerator",
            "sum_denominator",
            "unit",
        ],
        "analysis_audit.csv": [
            "ID",
            "Treatment",
            "Phase",
            "disposition",
            "Source file",
            "Inclusion",
            "Inclusion reason",
            "import_status",
            "import_error",
        ],
        "condition_comparison.csv": [
            "ID",
            "treatment_group",
            "metric",
            *(key for key in frame.columns if key.startswith("[")),
        ],
        "animal_metrics.csv": [
            "ID",
            "Treatment",
            "Phase",
            "metric",
            "value",
            "unit",
            "status",
            "reasons",
            "Source file",
        ],
    }
    front = [name for name in preferred.get(table, ()) if name in frame.columns]
    columns = front + [name for name in frame.columns if name not in front]
    subset = frame.iloc[positions[offset : offset + limit]].loc[:, columns]
    model = AnalysisModel(subset)
    rows = [
        [model.data(model.index(row, column)) for column in range(len(columns))]
        for row in range(len(subset))
    ]
    display_headers = [name if name.startswith("[") else name.replace("_", " ") for name in columns]
    cell_details = [["" for _ in columns] for _ in rows]
    if table == "condition_comparison.csv":
        _comparison_cells(subset, columns, display_headers, rows, cell_details)
    elif table == "analysis_audit.csv":
        # Show the reviewed recording even when a repeat prevents its use in the comparison.
        col = columns.index("disposition")
        columns.insert(col, "recording_proportion_correct")
        display_headers.insert(col, "Recording proportion correct")
        for i, path in enumerate(subset["Source file"]):
            result = window.import_results.get(Path(path))
            value, reason = "Import required", ""
            if result and result.error:
                value, reason = "Import failed", result.error
            elif result and result.summary:
                metric = _recording_accuracy(window, path)
                value = "Unavailable" if metric.value is None else str(metric.value)
                reason = "\n".join(metric.reasons)
            rows[i].insert(col, value)
            cell_details[i].insert(col, reason)
    return {
        "sort_rules": rules,
        "headers": columns,
        "display_headers": display_headers,
        "rows": rows,
        "cell_details": cell_details,
        "total": len(frame),
        "offset": offset,
    }


_PLOT_METRIC_ORDER = (
    "prl.phase.proportion_correct",
    "prl.phase.perseverative_errors",
    "prl.phase.regressive_errors",
    "prl.phase.adjusted_regressive_error_proportion",
    "prl.phase.win_stay_correct",
    "prl.phase.lose_shift_correct",
    "prl.phase.win_stay_incorrect",
    "prl.phase.lose_shift_incorrect",
    "criterion_choice_ordinal",
    "prl.medpc_trials_per_minute",
    "prl.mat_trials_per_minute",
    "prl.proportion_correct",
    "prl.choice_count",
    "prl.correct_choice_count",
    "prl.incorrect_choice_count",
    "prl.rewarded_choice_count",
    "prl.unrewarded_choice_count",
)


def _nice_ceiling(peak: float, integer_only: bool) -> float:
    if peak <= 0 or not math.isfinite(peak):
        return 4.0 if integer_only else 1.0
    target = peak * 1.1
    exponent = math.floor(math.log10(target))
    base = 10**exponent
    for step in (1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        candidate = step * base
        # Four equal intervals must each span a whole number of trials.
        if candidate >= target and (not integer_only or candidate % 4 == 0):
            return float(candidate)
    ceiling = math.ceil(target / 4.0) * 4.0 if integer_only else 10.0 * base
    return float(max(4.0 if integer_only else 1.0, ceiling))


def chart(window: MainWindow, metric: str = "", pair_axis: str = "") -> dict:
    """Project paired/grouped animal observations and approved pools for visual plotting."""
    tables = window._web_analysis_tables
    plan = window.analysis_plan
    if not tables or plan is None:
        raise ValueError("Analysis results are unavailable.")
    comp = tables["condition_comparison.csv"]
    indiv = tables["animal_metrics.csv"]
    pooled = tables["pooled_metrics.csv"]

    present_in_comp = set(comp["metric"].dropna().unique()) if "metric" in comp else set()
    present_in_pool = set(pooled["metric"].dropna().unique()) if "metric" in pooled else set()
    available_ids = [
        m
        for m in _PLOT_METRIC_ORDER
        if m == "criterion_choice_ordinal" or m in present_in_comp or m in present_in_pool
    ]
    if not available_ids:
        available_ids = ["prl.phase.proportion_correct"]

    selected_metric = metric or available_ids[0]
    if selected_metric not in available_ids:
        raise ValueError("Unknown analysis metric.")

    titles = {**METRIC_TITLES, "criterion_choice_ordinal": "Trials to criterion"}
    metric_options = [{"id": m, "label": titles.get(m, m)} for m in available_ids]

    can_choose_axis = (
        plan.design == "within-subjects" and len(plan.conditions) > 1 and len(plan.phases) > 1
    )
    default_axis = (
        "condition"
        if plan.design == "within-subjects" and len(plan.phases) == 1 and len(plan.conditions) > 1
        else "phase"
        if len(plan.phases) > 1
        else "none"
    )
    if pair_axis in ("phase", "condition"):
        if pair_axis == "condition" and plan.design != "within-subjects":
            active_axis = default_axis
        elif pair_axis == "condition" and len(plan.conditions) < 2:
            active_axis = default_axis
        elif pair_axis == "phase" and len(plan.phases) < 2:
            active_axis = default_axis
        else:
            active_axis = pair_axis
    else:
        active_axis = default_axis

    if active_axis == "condition":
        cell_pairs = [(c, p) for p in plan.phases for c in plan.conditions]
    else:
        cell_pairs = [(c, p) for c in plan.conditions for p in plan.phases]

    cell_index = {pair: idx for idx, pair in enumerate(cell_pairs)}

    pooled_lookup: dict[tuple[str, str], dict] = {}
    if selected_metric != "criterion_choice_ordinal" and not pooled.empty:
        pool_sub = pooled[pooled["metric"] == selected_metric]
        for record in pool_sub.to_dict("records"):
            pooled_lookup[record["Treatment"], record["Phase"]] = {
                "value": float(record["pooled_value"])
                if record["pooled_value"] is not None
                else None,
                "numerator": record["sum_numerator"],
                "denominator": record["sum_denominator"],
                "numerator_unit": record["numerator_unit"],
                "denominator_unit": record["denominator_unit"],
                "valid_animal_n": int(record["valid_animal_n"]),
                "zero_opportunity_n": int(record["zero_opportunity_n"]),
                "reason": record["reason"] or "",
            }

    indiv_lookup: dict[tuple[str, str, str], dict] = {}
    unit = "trial" if selected_metric == "criterion_choice_ordinal" else "proportion"
    lookup_metric = (
        "prl.phase.proportion_correct"
        if selected_metric == "criterion_choice_ordinal"
        else selected_metric
    )
    if not indiv.empty:
        sub = indiv[indiv["metric"] == lookup_metric]
        for record in sub.to_dict("records"):
            if selected_metric != "criterion_choice_ordinal" and record.get("unit"):
                unit = str(record["unit"])
            if selected_metric == "criterion_choice_ordinal":
                val = record.get("Trials to criterion")
                reached = record.get("criterion_reached")
                reason = (
                    "Criterion of three consecutive correct choices was not reached."
                    if val is None and reached is False
                    else "; ".join(json.loads(record["reasons"]))
                    if val is None and record.get("reasons")
                    else ""
                )
                fraction = ""
            else:
                val = record["value"]
                num, den = record.get("numerator"), record.get("denominator")
                fraction = f"{num}/{den}" if num is not None and den is not None else ""
                reason = "; ".join(json.loads(record["reasons"])) if record.get("reasons") else ""
            indiv_lookup[record["ID"], record["Treatment"], record["Phase"]] = {
                "value": float(val) if isinstance(val, float) else val,
                "fraction": fraction,
                "source": Path(record["Source file"]).name if record.get("Source file") else "",
                "source_file": record.get("Source file") or "",
                "reason": reason,
            }
    if selected_metric != "criterion_choice_ordinal" and pooled_lookup:
        pool_rows = pooled[pooled["metric"] == selected_metric]
        if not pool_rows.empty and pool_rows.iloc[0]["unit"]:
            unit = str(pool_rows.iloc[0]["unit"])

    animals_out = []
    numeric_values: list[float] = []
    comp_sub = comp[comp["metric"] == lookup_metric] if not comp.empty else pd.DataFrame()
    for record in comp_sub.to_dict("records"):
        subject_id = record["ID"]
        evidence = json.loads(record["cell_evidence_json"])
        assigned_group = _assigned_conditions_from_cells(evidence) or ""
        points = []
        for c, p in cell_pairs:
            json_key = json.dumps([c, p], ensure_ascii=False)
            if json_key not in evidence:
                points.append(None)
                continue
            obs = indiv_lookup.get((subject_id, c, p))
            if obs is not None:
                if obs["value"] is not None:
                    numeric_values.append(float(obs["value"]))
                points.append(obs)
            else:
                info = evidence[json_key]
                srcs = info.get("sources") or []
                points.append(
                    {
                        "value": None,
                        "fraction": "",
                        "source": Path(srcs[0]).name if srcs else "",
                        "source_file": srcs[0] if srcs else "",
                        "reason": " · ".join(info.get("reasons") or []) or "Unavailable",
                    }
                )

        segments = []
        if active_axis == "phase" and len(plan.phases) > 1:
            for c in plan.conditions:
                group_indices = [cell_index[c, p] for p in plan.phases if (c, p) in cell_index]
                valid_pts = [
                    idx
                    for idx in group_indices
                    if points[idx] is not None and points[idx]["value"] is not None
                ]
                for a_idx, b_idx in zip(valid_pts, valid_pts[1:], strict=False):
                    segments.append([a_idx, b_idx])
        elif active_axis == "condition" and len(plan.conditions) > 1:
            for p in plan.phases:
                group_indices = [cell_index[c, p] for c in plan.conditions if (c, p) in cell_index]
                valid_pts = [
                    idx
                    for idx in group_indices
                    if points[idx] is not None and points[idx]["value"] is not None
                ]
                for a_idx, b_idx in zip(valid_pts, valid_pts[1:], strict=False):
                    segments.append([a_idx, b_idx])

        animals_out.append(
            {
                "id": subject_id,
                "group": assigned_group,
                "points": points,
                "segments": segments,
            }
        )

    cells_out = []
    for idx, (c, p) in enumerate(cell_pairs):
        if len(plan.conditions) > 1 and len(plan.phases) > 1:
            label = f"{c} · {p}"
        elif len(plan.phases) > 1:
            label = p
        else:
            label = c
        pool_info = pooled_lookup.get((c, p))
        if pool_info and pool_info["value"] is not None:
            numeric_values.append(float(pool_info["value"]))
        valid_n = sum(
            1
            for animal in animals_out
            if animal["points"][idx] is not None and animal["points"][idx]["value"] is not None
        )
        group_key = p if active_axis == "condition" else c
        cells_out.append(
            {
                "index": idx,
                "condition": c,
                "phase": p,
                "group_key": group_key,
                "label": label,
                "valid_n": valid_n,
                "pooled": pool_info,
            }
        )

    if unit in ("proportion", "probability"):
        y_min, y_max = 0.0, 1.0
        decimals = 4
    else:
        integer_only = unit in ("count", "trial")
        y_min = 0.0
        y_max = _nice_ceiling(max(numeric_values, default=0.0), integer_only)
        decimals = 0 if integer_only else 2
    if decimals == 0:
        ticks = [step * (int(y_max) // 4) for step in range(5)]
    else:
        ticks = [y_min + (y_max - y_min) * step / 4.0 for step in range(5)]

    return {
        "design": plan.design,
        "metric": selected_metric,
        "metric_label": titles.get(selected_metric, selected_metric),
        "metrics": metric_options,
        "unit": unit,
        "decimals": decimals,
        "y_min": y_min,
        "y_max": y_max,
        "ticks": ticks,
        "pair_axis": active_axis,
        "can_choose_axis": can_choose_axis,
        "has_pooled": bool(pooled_lookup),
        "cells": cells_out,
        "animals": animals_out,
    }


def _comparison_cells(subset, columns, headers, rows, details):
    treatment = columns.index("treatment_group")
    headers[treatment] = "Assigned conditions"
    cells = [(i, key) for i, key in enumerate(columns) if key.startswith("[")]
    for row, notes, record in zip(rows, details, subset.to_dict("records"), strict=True):
        evidence = json.loads(record["cell_evidence_json"])
        row[treatment] = _assigned_conditions_from_cells(evidence) or ""
        for i, key in cells:
            if key not in evidence:
                row[i] = "Outside group"
                continue
            info = evidence[key]
            if record[key] is None:
                # The analysis engine has already distinguished repeats, missing
                # partners and metric-specific unavailability. Preserve its reason.
                row[i] = " · ".join(info["reasons"]) or "Unavailable"
            else:
                row[i] = str(record[key])
            notes[i] = "\n".join(f"Source: {path}" for path in info["sources"])
