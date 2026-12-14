"""Read-only session review. All widget/model updates happen on the GUI thread."""

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from trial_cruncher.analysis_metadata import AnalysisMetadata
from trial_cruncher.mat_prl import PE1_MATCH_WINDOW_S, pe1_window_text
from trial_cruncher.medpc_session import DISPLAY_NOTE
from trial_cruncher.models import Event
from trial_cruncher.phase_metrics import METRIC_LABELS as PHASE_LABELS
from trial_cruncher.phase_metrics import PhaseSummary
from trial_cruncher.prl_metrics import DEFINITION_VERSION, SESSION_METRIC_LABELS, PRLSessionSummary
from trial_cruncher.processing import ImportResult


def display(value: object) -> str:
    if value is None:
        return "Unavailable"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value)


class ChoiceTableModel(QAbstractTableModel):
    HEADERS = ("C index", "Time (s)", "Correct", "Rewarded", "Code", "Raw C value", "Source line")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.events: tuple[Event, ...] = ()

    def set_events(self, events: tuple[Event, ...]) -> None:
        self.beginResetModel()
        self.events = events
        self.endResetModel()

    def rowCount(self, parent: QModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.events)

    def columnCount(self, parent: QModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.HEADERS)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        event = self.events[index.row()]
        values = (
            event.raw_values.get("index"),
            event.timestamp_s,
            event.attributes.get("correct"),
            event.attributes.get("rewarded"),
            event.attributes.get("outcome_code"),
            event.raw_values.get("value"),
            event.raw_values.get("line_number"),
        )
        return display(values[index.column()])

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return super().headerData(section, orientation, role)


class ReviewPanel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self.details = self._text_tab("Session details")
        self.metric_page = QWidget()
        metric_layout = QVBoxLayout(self.metric_page)
        self._medpc_metric_note = (
            f"Recorded-choice summaries · definition {DEFINITION_VERSION} · strict withholding.\n"
            "Proportion correct uses recorded choices, not the saved A[5] fraction."
        )
        self.metric_note = QLabel(self._medpc_metric_note)
        self.metric_note.setWordWrap(True)
        metric_layout.addWidget(self.metric_note)
        self.metric_table = QTableWidget(0, 5)
        self.metric_table.setAccessibleName("Session metrics")
        self.metric_table.setHorizontalHeaderLabels(("Metric", "Value", "Unit", "Status", "Reason"))
        self.metric_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.metric_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.metric_table.verticalHeader().hide()
        self.metric_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.metric_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        metric_layout.addWidget(self.metric_table, 2)
        self.metric_diagnostics = QPlainTextEdit()
        self.metric_diagnostics.setAccessibleName("Metric diagnostics and warnings")
        self.metric_diagnostics.setReadOnly(True)
        self.metric_diagnostics_toggle = self._add_diagnostics(
            metric_layout, self.metric_diagnostics
        )
        self.tabs.addTab(self.metric_page, "Session metrics")
        self.phase_page = QWidget()
        phase_layout = QVBoxLayout(self.phase_page)
        self.phase_label = QLabel()
        self.phase_label.setTextFormat(Qt.TextFormat.PlainText)
        self.phase_label.setWordWrap(True)
        phase_layout.addWidget(self.phase_label)
        self.phase_table = QTableWidget(0, 7)
        self.phase_table.setWordWrap(False)
        self.phase_table.verticalHeader().hide()
        self.phase_table.setHorizontalHeaderLabels(
            ["Metric", "Value", "Unit", "Numerator", "Denominator", "Status", "Reason"]
        )
        self.phase_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.phase_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.phase_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        phase_layout.addWidget(self.phase_table, 2)
        self.phase_diagnostics = QPlainTextEdit()
        self.phase_diagnostics.setReadOnly(True)
        self.phase_diagnostics_toggle = self._add_diagnostics(phase_layout, self.phase_diagnostics)
        self.tabs.addTab(self.phase_page, "Phase metrics")
        self.analysis_details = self._text_tab("Analysis metadata")
        self.choice_model = ChoiceTableModel(self)
        self.choices = QTableView()
        self.choices.setAccessibleName("Decoded choices")
        self.choices.setModel(self.choice_model)
        self.choices.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.choices.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.choices.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tabs.addTab(self.choices, "Decoded choices")
        self.warnings = self._text_tab("Warnings and checks")
        self.source = self._text_tab("Source text")
        self.clear()

    @staticmethod
    def _add_diagnostics(layout: QVBoxLayout, details: QPlainTextEdit) -> QToolButton:
        toggle = QToolButton()
        toggle.setText("Diagnostics")
        toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toggle.setArrowType(Qt.ArrowType.RightArrow)
        toggle.setCheckable(True)
        toggle.toggled.connect(details.setVisible)
        toggle.toggled.connect(
            lambda open_: toggle.setArrowType(
                Qt.ArrowType.DownArrow if open_ else Qt.ArrowType.RightArrow
            )
        )
        layout.addWidget(toggle)
        details.hide()
        layout.addWidget(details, 1)
        return toggle

    def _text_tab(self, name: str) -> QPlainTextEdit:
        widget = QPlainTextEdit()
        widget.setReadOnly(True)
        widget.setAccessibleName(name)
        self.tabs.addTab(widget, name)
        return widget

    def clear(self, message: str = "Add files, then choose Import Med-PC to review them.") -> None:
        self.summary.setText(message)
        self.details.clear()
        self.warnings.clear()
        self.source.clear()
        self.choice_model.set_events(())
        self.metric_note.setText(self._medpc_metric_note)
        self.metric_table.setRowCount(0)
        self.phase_table.setRowCount(0)
        self.phase_label.setText("No imported phase results.")
        self.phase_diagnostics.clear()
        self.analysis_details.clear()
        self.metric_diagnostics.setPlainText("No calculated metrics available.")
        self.tabs.setTabText(self.tabs.indexOf(self.choices), "Decoded choices")

    def _show_operant(self, result: ImportResult) -> None:
        from trial_cruncher.mat_operant import METRIC_LABELS as OPERANT_LABELS
        from trial_cruncher.prl_metrics import SESSION_METRIC_LABELS

        states = {
            "available": "Available",
            "available_with_warnings": "Available with warnings",
            "unavailable": "Unavailable",
        }

        rows = []
        for animal in result.animal_scores:
            if animal.summary is not None:
                rows.extend((animal, metric, OPERANT_LABELS) for metric in animal.summary.metrics)
            elif animal.prl_summary is not None:
                rows.extend(
                    (animal, metric, SESSION_METRIC_LABELS) for metric in animal.prl_summary.metrics
                )
        self.metric_table.setRowCount(len(rows))
        several = len(result.animal_scores) > 1
        for row, (animal, metric, labels) in enumerate(rows):
            value = display(metric.value)
            if isinstance(metric.value, float):
                value = f"{metric.value:.4f}"
            name = labels[metric.name]
            if several:
                name = f"{animal.session.subject_id or animal.session.session_id} · {name}"
            fields = (name, value, metric.unit, states[metric.status], "\n".join(metric.reasons))
            for column, text in enumerate(fields):
                item = QTableWidgetItem(text)
                item.setToolTip("\n".join((metric.name, *metric.reasons)))
                self.metric_table.setItem(row, column, item)
        self.metric_table.resizeRowsToContents()
        self.metric_note.setText(
            "Active presses are right-side onsets (RL). "
            "Inactive presses are left-side onsets (LL). "
            "Rewards are Rw onsets, left blank for extinction. "
            "Time zero is the earliest house-light onset. "
            "Duration is the last house-light offset minus that onset. "
            "The progressive-ratio breakpoint is the last completed step for the reward count."
        )
        lines = ["MATLAB operant scores (store onsets, not Med-PC counters):"]
        for animal in result.animal_scores:
            session = animal.session
            stores = session.metadata.get("mat_stores") or {}
            lines += [
                "",
                f"Animal {session.session_id}: {display(session.subject_id)}",
                f"Phase: {display(session.metadata.get('phase'))}",
                f"House light: {display(stores.get('house'))}",
                f"Active: {display(stores.get('active'))}",
                f"Inactive: {display(stores.get('inactive'))}",
                f"Reward: {display(stores.get('reward'))}",
                "House-light onset (TDT seconds): "
                + display(session.metadata.get("house_light_onset_s")),
                f"Duration (seconds): {display(session.duration_s)}",
            ]
        self.metric_diagnostics.setPlainText("\n".join(lines))

    def show_metrics(self, summary: PRLSessionSummary) -> None:
        states = {
            "available": "Available",
            "available_with_warnings": "Available with warnings",
            "unavailable": "Unavailable",
        }
        self.metric_table.setRowCount(len(summary.metrics))
        for row, metric in enumerate(summary.metrics):
            value = display(metric.value)
            if metric.value is not None and metric.unit in ("proportion", "choices/min"):
                value = f"{metric.value:.4f}"
            fields = (
                SESSION_METRIC_LABELS[metric.name],
                value,
                metric.unit,
                states[metric.status],
                "\n".join(metric.reasons),
            )
            for column, text in enumerate(fields):
                item = QTableWidgetItem(text)
                item.setToolTip("\n".join((metric.name, *metric.reasons, *metric.warnings)))
                self.metric_table.setItem(row, column, item)
        self.metric_table.resizeRowsToContents()
        quality = summary.diagnostics
        lines = [
            "Recorded-data diagnostics (not substitutes for withheld totals):",
            f"C present: {display(quality.c_present)}",
            f"Terminator observed: {display(quality.terminator_seen)}",
            f"Raw C entries: {display(quality.raw_c_entry_count)}",
            f"Unused array slots (retained raw): {display(quality.unused_slot_count)}",
            f"Choice records before terminator: {display(quality.observed_record_count)}",
            f"Valid decoded records: {display(quality.decoded_choice_count)}",
            f"Invalid records: {display(quality.invalid_record_count)}",
            f"Values after terminator: {display(quality.post_terminator_count)}",
            f"C index gaps: {display(quality.c_indices_have_gaps)}",
            "",
            "Warnings:",
            *(summary.metrics[0].warnings or ("None.",)),
            "",
            "Saved-count comparisons are in Warnings and checks.",
        ]
        self.metric_diagnostics.setPlainText("\n".join(lines))

    def show_phase_metrics(self, phase: PhaseSummary, *, note: str | None = None) -> None:
        self.phase_label.setText(
            note
            or (
                f"Imported phase: {phase.config.phase or 'Unassigned'} · "
                f"definition {phase.definition_version}\n"
                "One fixed contingency per file; no omissions (owner-confirmed protocol)."
            )
        )
        self.phase_table.setRowCount(len(phase.metrics))
        for row, metric in enumerate(phase.metrics):
            evidence = (
                phase.strategies[row - 4]
                if row >= 4
                else phase.diagnostics.adjusted_regressive
                if row == 3
                else None
            )
            value = display(metric.value)
            if isinstance(metric.value, float):
                value = (
                    f"{metric.value:.4f}"
                    if metric.name.endswith("proportion_correct")
                    else f"{metric.value:.4g}"
                )
            fields = (
                PHASE_LABELS[metric.name],
                value,
                metric.unit,
                display(evidence.numerator) if evidence else "—",
                display(evidence.denominator) if evidence else "—",
                "Withheld"
                if "source_integrity" in phase.reason_codes[row]
                else metric.status.replace("_", " ").capitalize(),
                "\n".join(metric.reasons),
            )
            for column, text in enumerate(fields):
                item = QTableWidgetItem(text)
                item.setToolTip("\n".join((metric.name, *metric.reasons, *metric.warnings)))
                self.phase_table.setItem(row, column, item)
        self.phase_table.resizeRowsToContents()
        d = phase.diagnostics
        status = {
            "available": "Available",
            "partially_available": "Some metrics unavailable",
            "unavailable": "Unavailable",
            "withheld": "Withheld",
            "phase_unassigned": "Phase not assigned",
        }[phase.status]
        self.phase_diagnostics.setPlainText(
            "\n".join(
                (
                    f"Phase result: {status}",
                    f"Recorded choices: {display(d.valid_choice_count)}",
                    f"Criterion reached: {display(d.criterion_reached)}",
                    f"Criterion choice (one-based): {display(d.criterion_choice_ordinal)}",
                    f"Criterion C index (zero-based): {display(d.criterion_source_index)}",
                    f"Postcriterion choices: {display(d.postcriterion_choice_count)}",
                    f"Eligible pairs: {display(d.eligible_pair_count)}",
                    (
                        "Omissions: 0 missed responses. A press with no coincident Pe1 "
                        "is an unrewarded reward omission."
                        if note
                        else "Omissions: 0 — protocol assertion, not measured from cues."
                    ),
                    f"Configuration SHA-256: {phase.config.sha256}",
                )
            )
        )

    def show_analysis_metadata(self, path: Path, a: AnalysisMetadata) -> None:
        self.analysis_details.setPlainText(
            "\n".join(
                (
                    f"Source file: {path}",
                    "Manual study annotations — independent of metric validity.",
                    "Included, Excluded, and Not reviewed records all remain in exports.",
                    "",
                    f"Condition / treatment: {a.condition or 'Unassigned'}",
                    f"Analysis inclusion: {a.inclusion_status}",
                    f"Reason: {a.inclusion_reason or 'Not assigned'}",
                    "",
                    f"Metadata version: {a.version}",
                    f"Metadata SHA-256: {a.sha256}",
                )
            )
        )

    def _show_mat_result(self, result: ImportResult) -> None:
        session, mat = result.session, result.mat_recording
        task = session.metadata.get("mat_task")
        label = "Imported MATLAB recording"
        if task == "prl":
            label = "Imported MATLAB PRL session"
        elif task in ("fr", "ext", "pr"):
            count = len(result.animal_scores) or 1
            noun = "animal" if count == 1 else "animals"
            label = f"Imported MATLAB {task.upper()} session ({count} {noun})"
        else:
            label = "MATLAB recording — choose PRL, FR, EXT, or PR"
        if session.warnings:
            label += f" with {len(session.warnings)} warning(s)"
        self.summary.setText(f"{result.source_file.name} — {label}")
        self.show_analysis_metadata(result.source_file, result.analysis_metadata)
        self.summary.setText(
            self.summary.text() + f" · Analysis: {result.analysis_metadata.inclusion_status}"
        )
        stores = session.metadata.get("mat_stores") or {}
        info = mat.record()
        task_line = {
            "prl": "PRL (selected in the import bar; the file does not record the task)",
            "fr": "FR (selected). Scores come from aHL/aRL/aLL/aRw, or b stores for animal 2.",
            "ext": "EXT (selected). Presses are counted. Rewards stay blank.",
            "pr": "PR (selected). Breakpoint is the last completed ratio from the reward count.",
        }.get(
            task,
            "Not selected. Choose PRL, FR, EXT, or PR, then import. "
            "The file does not record the task.",
        )
        self.details.setPlainText(
            "\n".join(
                (
                    f"Source file: {result.source_file}",
                    f"Selected filename: {session.metadata.get('subject_filename')}",
                    f"Subject: {display(session.subject_id)}",
                    f"MATLAB task: {task_line}",
                    f"Block: {display(mat.block_name)}",
                    f"Recording date: {display(mat.recording_date)}",
                    f"UTC start time: {display(mat.utc_start_time)}",
                    f"Imported phase: {display(result.imported_phase)}",
                    f"Rate duration (seconds): {display(session.duration_s)}",
                    f"First cue (TDT seconds): {display(session.metadata.get('mat_first_cue_s'))}",
                    "Last choice (TDT seconds): "
                    + display(session.metadata.get("mat_last_press_s")),
                    f"Correct lever store: {display(stores.get('correct'))}",
                    f"Incorrect lever store: {display(stores.get('incorrect'))}",
                    f"Reward store: {display(stores.get('reward'))}",
                    (
                        "A press is rewarded when Pe1 falls in "
                        f"{pe1_window_text()} "
                        f"(constant PE1_MATCH_WINDOW_S = {PE1_MATCH_WINDOW_S}). "
                        "Each Pe1 matches at most one press, the nearest one."
                    ),
                    f"SHA-256: {mat.source_sha256}",
                    f"Reader version: {info['reader_version']}",
                    f"Event stores: {len(mat.epocs)}",
                    "Onsets and offsets use seconds on the TDT recording clock.",
                )
            )
        )
        warnings = []
        for animal in result.animal_scores or (None,):
            scored = animal.session if animal is not None else session
            prefix = f"{scored.subject_id or scored.session_id}: " if result.animal_scores else ""
            warnings.extend(f"{prefix}{message}" for message in scored.warnings)
        self.warnings.setPlainText("\n".join(dict.fromkeys(warnings)) or "No import warnings.")
        if result.animal_scores:
            self._show_operant(result)
            return
        if task != "prl":
            return
        self.choice_model.set_events(session.events)
        choice_tab = self.tabs.indexOf(self.choices)
        self.tabs.setTabText(choice_tab, f"Decoded choices ({len(session.events)})")
        if result.summary is not None:
            self.metric_note.setText(
                "MATLAB PRL uses the same recorded-choice summaries as Med-PC.\n"
                "Trials/min uses deduplicated choices and the time from first St1 cue "
                "to last choice, plus 5 seconds."
            )
            self.show_metrics(result.summary)
            quality = result.summary.diagnostics
            self.metric_diagnostics.setPlainText(
                "\n".join(
                    (
                        "MATLAB PRL diagnostics (not substitutes for withheld totals):",
                        f"Lever stores present: {display(quality.c_present)}",
                        f"Presses observed: {display(quality.observed_record_count)}",
                        f"Valid decoded presses: {display(quality.decoded_choice_count)}",
                        f"Invalid presses: {display(quality.invalid_record_count)}",
                        "",
                        "Warnings:",
                        *(result.summary.metrics[0].warnings or ("None.",)),
                    )
                )
            )
        if result.phase_summary is not None:
            phase = result.phase_summary
            self.show_phase_metrics(
                phase,
                note=(
                    f"Imported phase: {phase.config.phase or 'Unassigned'} · "
                    f"definition {phase.definition_version}\n"
                    "Trials are CL1 and IL1 presses in time order. "
                    "The criterion is three consecutive correct presses, the same rule as Med-PC."
                ),
            )

    def _show_medpc_display(self, result: ImportResult) -> None:
        info = result.medpc_display
        if info is None:
            return
        traits = " · ".join(part for part in (info.response, info.reward) if part)
        title = info.protocol if not traits else f"{info.protocol} · {traits}"
        state = (
            f"Display only, with {len(info.warnings)} warning(s)"
            if info.warnings
            else "Display only"
        )
        self.summary.setText(f"{result.source_file.name} — {state} — {title}")
        raw = result.raw or {}
        lines = [
            f"Source file: {result.source_file}",
            DISPLAY_NOTE,
            "",
            f"Protocol: {info.protocol}",
            f"Response: {display(info.response)}",
            f"Reward: {display(info.reward)}",
            f"Program: {info.program}",
            f"Subject: {display(info.subject_id)}",
            f"Start date: {display(info.start_date)}",
            "",
            "Counters:",
        ]
        lines += [
            f"{counter.label} ({counter.variable}): {display(counter.value)}"
            for counter in info.counters
        ]
        if raw:
            lines += [
                "",
                "Original headers:",
                *[f"{key}: {value}" for key, value in raw["headers"].items()],
                "",
                f"SHA-256: {raw['source_sha256']}",
                f"Reader version: {raw['reader_version']}",
            ]
            self.source.setPlainText(raw["source_text"])
        self.details.setPlainText("\n".join(lines))
        self.warnings.setPlainText("\n".join(info.warnings) or "No import warnings.")
        self.show_analysis_metadata(result.source_file, result.analysis_metadata)
        self.summary.setText(
            self.summary.text() + f" · Analysis: {result.analysis_metadata.inclusion_status}"
        )

    def show_result(self, result: ImportResult) -> None:
        self.clear()
        raw, session = result.raw, result.session
        mat = result.mat_recording
        if result.display_only:
            self._show_medpc_display(result)
            return
        if session is not None and mat is not None and session.metadata.get("format") == "tdt_mat":
            self._show_mat_result(result)
            return
        lines = [f"Source file: {result.source_file}"]
        messages = []
        if raw is not None:
            self.source.setPlainText(raw["source_text"])
        if session is not None:
            state = (
                f"Imported with {len(session.warnings)} warning(s)"
                if session.warnings
                else "Imported"
            )
            self.metric_note.setText(self._medpc_metric_note)
            self.summary.setText(f"{result.source_file.name} — {state}")
            lines += [
                "",
                f"Program: {session.metadata['program']}",
                f"Subject: {display(session.subject_id)}",
                f"Experiment: {display(raw['headers'].get('Experiment'))}",
                f"Group: {display(raw['headers'].get('Group'))}",
                f"Box: {display(raw['headers'].get('Box'))}",
                f"Session ID: {display(session.session_id)}",
                f"Task duration (S, seconds): {display(session.duration_s)}",
                f"Choice records displayed: {len(session.events)}",
                "Choice timestamps: seconds from task start",
                "Head entries: not recorded",
                "Latency: unavailable",
                "Header times include program loading and are not task duration.",
            ]
            self.choice_model.set_events(session.events)
            self.tabs.setTabText(
                self.tabs.indexOf(self.choices), f"Decoded choices ({len(session.events)})"
            )
            if result.summary is not None:
                self.show_metrics(result.summary)
            if result.phase_summary is not None:
                self.show_phase_metrics(result.phase_summary)
            messages += list(session.warnings) or ["No import warnings."]
            messages += ["", "Saved-count consistency checks (not scientific validation):"]
            states = {True: "Match", False: "Mismatch", None: "Unavailable"}
            messages += [
                f"{key}: {states[value]}"
                for key, value in session.metadata["summary_checks"].items()
            ]
        else:
            self.summary.setText(f"{result.source_file.name} — Import failed")
            messages += [result.error or "No session was returned."]
            if raw is not None:
                messages += list(raw["warnings"])
            lines += ["", "No decoded session is available. See Warnings and checks."]
        if raw is not None:
            lines += ["", "Original headers:"]
            lines += [f"{key}: {value}" for key, value in raw["headers"].items()]
            lines += ["", "Raw scalar variables (unchanged):"]
            lines += [f"{key}: {value}" for key, value in raw["scalars"].items()]
            lines += ["", "F, J, and A[4] are raw-only; see Source text."]
            lines += [
                "",
                "Provenance:",
                f"SHA-256: {raw['source_sha256']}",
                f"Reader version: {raw['reader_version']}",
            ]
            if session is not None:
                lines += [f"Normalizer version: {session.metadata['normalizer_version']}"]
        a = result.analysis_metadata
        self.show_analysis_metadata(result.source_file, a)
        self.summary.setText(self.summary.text() + f" · Analysis: {a.inclusion_status}")
        lines += [
            "",
            "Manual analysis metadata (separate from original headers):",
            f"Condition / treatment: {a.condition or 'Unassigned'}",
            f"Analysis inclusion: {a.inclusion_status}",
            f"Reason: {a.inclusion_reason or 'Not assigned'}",
            f"Analysis metadata version: {a.version}",
            f"Analysis metadata SHA-256: {a.sha256}",
        ]
        self.details.setPlainText("\n".join(lines))
        self.warnings.setPlainText("\n".join(messages))
        if session is None:
            self.tabs.setCurrentWidget(self.warnings)
