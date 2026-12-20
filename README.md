# Trial Cruncher

**From raw trials to analysis-ready data.**

Trial Cruncher is a Python desktop application for behavioral neuroscience
research. It is intended to turn raw experiment files into traceable subject, session,
trial, and group datasets for personal research and broader laboratory use. Tasks do
not need to have trials.

**Lab members analyzing PRL data:** start with the
[lab handoff guide](docs/lab-handoff.md). It covers installing the desktop app,
importing Med-PC and MATLAB recordings, reviewing scores, and exporting results.

## Quick start for a recording batch

1. In **Import**, add the files or folder and assign phases and treatments. For MATLAB PRL batches, check **Score MATLAB as PRL**. Choose **Import recordings**.
2. In **Review → Sessions**, hover over a PRL metric for its evidence or click the value to highlight contributing trials. Select a row and choose **Inspect recording** to explore the [timeline](#explore-a-prl-recording) and source details.
3. In **Export**, edit **Folder name** if desired, then choose **Save Excel workbook…**. Start with **Data**, use **Trials** for each choice, and use **Metadata** to look up a recording or a blank result. Raw MATLAB event stores and arrays are under **Detailed exports**.

## Current functionality

- Installable `src/` package and help/version command line interface.
- Embedded Qt WebEngine workspace with native file and folder selection, configurable extensions,
  optional recursive discovery, duplicate removal, and clear selection. Review Med-PC
  sessions and TDT MATLAB recordings in the same batch.
- Batch session overview with numeric sorting, text/program/quality filters, explicit
  missing and withheld values, and click-through review of each source.
- Batch phase-results comparison with error/criterion, win-stay, and lose-shift
  layouts, numerator/denominator columns, phase/status and metadata filters, and numeric sorting.
- Filesystem discovery in a background worker, with visible discovery messages and
  structured JSON logs on standard error when a console is available.
- Canonical event/session/trial records and small reader, normalizer, metric, and
  exporter interfaces for future implementations.
- A read-only Med-PC text reader and PRL normalizer for the confirmed `PRL_BO`,
  `PRL_OPTO`, and `PRL_OPTO_CORSTIM` programs, with choice decoding, source provenance, and saved-count
  consistency checks. Use the GUI, `--inspect-medpc FILE`, or the Python API.
- A read-only reader for classic TDTbin2mat MATLAB recordings, with raw event-store
  review, `--inspect-mat FILE`, and opt-in PRL behavioral scoring (**Score MATLAB as PRL**).
- Background imports with progress, per-file failure isolation, and cancellation
  after the current file. Completed results remain available for review.
- Manual condition/treatment and Include/Exclude/Not reviewed
  assignments with exclusion reasons, saved in projects and retained in all exports.
- Save/load `.tcproj.json` projects with per-file phases, fixed analysis configuration,
  source hashes, and discovery settings; changed sources require re-import.
- Background CSV and Excel export to new folders with source metadata, warnings, missing values,
  and a manifest accounting for failed/unimported inputs.
- Synthetic unit tests, offscreen GUI integration tests, Ruff, and GitHub Actions.

**Med-PC and supported MATLAB import review are available in the GUI, CLI, and Python API.**
GUI CSV and Excel export of sessions and choices is available with provenance and an export
manifest. Seven PRL session-summary metrics are implemented with the approved strict
withholding policy. Eight phase-level accuracy, error, and strategy metrics are also
implemented with user-assigned phases and explicit criterion/denominator evidence.
Med-PC trials per minute uses validated recorded choices and S. The separately
defined MATLAB rate uses cue-to-last-choice timing plus five seconds.
Extensions identify candidates only. Other formats/programs require representative
example files and documented schemas. Synthetic tests verify software behavior, not
scientific validity. See [Med-PC support and confirmed rules](docs/medpc.md) and
[MATLAB recording support](docs/matlab.md).

## Planned capabilities

Additional MATLAB layouts, including v7.3; task-specific normalization
and event identification; configurable and documented behavioral metrics; trial,
session, subject, and group tables; and CSV/Excel export with reproducibility metadata.
Behavioral scoring focuses on probabilistic reversal learning (PRL) across the
three confirmed Med-PC programs and supported MATLAB recordings.

The eventual workflow is **Import Files → Select Paradigm → Configure Metrics →
Process Batch → Review Results → Export Tables**. The desktop currently supports file
selection, Med-PC and TDT MATLAB import review, seven PRL session summaries, eight phase metrics,
manual phase assignment, and CSV/Excel export. Additional task configuration and
metric families remain future work.

## Install and update

The desktop distribution targets Windows x64 and Apple Silicon Macs. Use the
Windows installer or the signed macOS package from
[Releases](https://github.com/oliver-brandon/trial-cruncher/releases).
Installed copies check for updates automatically and offer **Help → Check for
Updates…**. Ubuntu uses a Git checkout and a virtual environment.
See the [lab handoff guide](docs/lab-handoff.md) for install and day-to-day
analysis steps, [desktop release setup](docs/desktop-releases.md) for packaging,
and [Ubuntu installation](docs/ubuntu-source.md).

## Installation from source

Use Python 3.12 or newer in a virtual environment. From the repository directory:

```sh
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e .
trial-cruncher --help
trial-cruncher --version
trial-cruncher --gui
# Inspect one supported Med-PC session without launching Qt:
trial-cruncher --inspect-medpc "data/your-session.txt"
# Inspect one supported TDT MATLAB recording without launching Qt:
trial-cruncher --inspect-mat "data/your-recording.mat"
```

`trial-cruncher-gui` also launches the desktop window. `python -m trial_cruncher`
supports the same CLI options. Some Linux systems name Python `python3` and require
their `python3-venv` package to create virtual environments. A graphical desktop and
Qt's platform libraries are needed for interactive GUI use. The PySide6 distribution
includes Qt WebEngine and Qt WebChannel. The application loads its bundled HTML, CSS,
and JavaScript on launch and works offline.

The standard installation includes SciPy and supports Med-PC and classic TDT MATLAB
import, projects, and both export formats. MATLAB v7.3 input is not supported by the
current reader.

The top tabs group controls by task. Start in **Import** to add recordings, assign
phases and metadata, and run **Import recordings**. **File options…** opens the extension
filter, subfolder setting, and Clear selection. After an import with usable results,
the window advances from Import to **Review**. The **Sessions** table shows File and Quality, followed by the same recording columns as the exported Data sheet. Select a row
for details, then choose **Export results…** for CSV or Excel.
**Project** holds open, save, and source-check controls.

Use the **Split view** selector at the upper right to choose **Batch only** or
**Detail only** for full-height tables. Switching back restores both panes and
keeps the selected recording. In split view, drag the divider to resize either pane.
The app remembers the main window’s position, size, and maximized state between launches.
On Wayland, the compositor controls window placement. The layout mode and split ratio are saved locally. Use arrow keys on the divider
for keyboard resizing. Drag a table header’s right edge to resize its column.
Large batches and decoded choice tables use page controls. **Diagnostics** beneath
a metric table opens its supporting counts and warnings.
**Messages** on the status bar opens the file and project log.

Choose **Add files…** or **Add folder…**. Defaults are `.mat`, `.txt`, `.med`, and `.mpc`;
change the comma-separated extension field for other naming conventions. Extensions
are case-insensitive. They apply to subsequent additions; **Clear selection** and
re-add to filter an existing selection. Folder traversal ignores files with other
extensions. Explicit mismatches, inaccessible paths, and skipped directory symlinks
appear under **Messages**. Symlinked folders must be selected explicitly.

Use **Session metadata…** to assign condition/treatment, an optional **Subject ID override** (useful when a header was mistyped or a MATLAB filename starts with a date prefix), and study inclusion. Raw source IDs remain preserved in `Metadata` (**Source ID**), detailed `source_subject_id` provenance, and the animal-analysis audit. Exclusions require a reason; the default is Not reviewed. Save
applies these annotations immediately, including to already reviewed results, without
changing calculations. Excluded recordings remain in exports with their flags.
See [manual analysis metadata](docs/analysis-metadata.md).

Click **Assign phases…** to label each file as Acquisition, Reversal, or a custom
phase (for example, Reversal 2). In either editor, open **Import CSV / paste…** to load a CSV/TSV key file or paste rows directly from Excel or Google Sheets (matching by full path, relative folder/filename, stem, or saved effective animal ID, and staging both Phase and metadata columns together when present). You can also search by source path, then click
individual checkboxes or filenames to build a selection. Shift-click extends a range.
The header checkbox selects all matching recordings across pages.
Choose the phase or metadata value, then click **Apply to selected**. The button shows
the number of selected files. **Apply to all files** is also available. Saving phases updates already imported recordings immediately in memory without re-reading files from disk; unimported files apply their assigned phases on the next **Import recordings**. Blank phases leave phase metrics unavailable.
Each supported Med-PC PRL file has one fixed contingency under the confirmed no-omission protocol. Under **More views → Session diagnostics**, the overview shows one row per file
with subject, program, recorded date, duration, seven metrics, and quality status. Sort
by clicking column headings; combine search, program, and quality filters to find
sessions needing attention. Click a Med-PC row to review it below:

- **Session details:** identifiers, task duration from `S`, original headers, and provenance.
- **Session metrics:** summary cards above the complete table of five choice/outcome counts, proportion correct, and Med-PC trials
  per minute, with status,
  withholding reasons, and separate recorded-data diagnostics.
- **Phase metrics:** phase accuracy, perseverative/regressive errors, adjusted error
  proportion, and four win-stay/lose-shift probabilities, with criterion and
  numerator/denominator evidence. Undefined ratios remain unavailable.
- **Decoded choices:** source array index, time, correct/rewarded outcome, raw value,
  and source line. Missing decoded values display as **Unavailable**, not zero.
- **Warnings and checks:** per-file problems and saved-count comparisons.
- **Source text:** the read-only original decoded export text.

Check **Score MATLAB as PRL** on the Import tab to calculate PRL metrics for
the MATLAB recordings in a batch. Leave it unchecked for **Events only** review.
Both modes show **MAT events**, session details, analysis metadata, and warnings.
See [MATLAB recording support](docs/matlab.md).

Quality distinguishes Available, Events only, Warnings, Withheld,
Unavailable metrics, Failed,
and unimported/pending files. Missing values remain **Unavailable**, withheld metrics
say **Withheld**, and real zeroes stay numeric. A failed file does not stop other imports.
See [batch overview](docs/batch-overview.md) for status meanings and sorting rules.
Unsupported formats/programs, `.MPC` program source, and `._*` sidecars are
reported as failures if included. **Cancel after current file** keeps completed
results and leaves the remaining files unimported. Re-importing re-reads all listed
files and replaces their previous results; **Clear selection** clears the in-memory
review and overview filters. Closing during import cancels remaining files and waits for the current file.

**Overview filters affect the view only: import and export use the full batch.**
The visible/total count makes hidden rows explicit. Dates retain the source header
text and sort as text; no calendar format is inferred.

Choose **More views → Phase results** in the upper batch area to compare behavioral metrics across
sessions. Select **Errors and criterion**, **Win-stay**, **Lose-shift**, **Session rate**, or **All metrics**
to see the relevant values and denominators together. Search or filter by imported
phase/status; click a row for details. Zero denominators remain zero while undefined
ratios say **Unavailable**. See [batch phase results](docs/batch-phase-results.md).

## Explore a PRL recording

Open **Trials** in the inspector for a Med-PC or scored MATLAB recording. The
timeline and table use the same one-based trial numbers as the compact export.
Hover over a marker to see the choice, outcome, time, source position and rolling
accuracy. Click to keep that trial selected. Use Left/Right, Home or End to move
through the visible page. Click a trial row to find its marker.

- Green markers on the upper row are correct choices. Red markers on the lower
  row are incorrect. Filled markers indicate reward and hollow markers indicate
  no reward.
- The dashed line follows the third consecutive correct choice in the first
  qualifying run. Errors before that boundary are perseverative and errors after
  it are regressive. If the criterion is never reached, all errors are
  perseverative. Assign a phase and re-import to see these classifications.
- The purple curve shows the proportion correct in the last **5** choices by
  default. Set the window to 1–100 trials. The curve starts at the first complete
  window and continues across pages. See the [definition and example](docs/metrics.md#rolling-proportion-correct-in-the-trial-inspector).

Choose **Highlight** or click a metric value in the batch or inspector. A value
of **0.0000 (0/1)** means zero successes in one opportunity. **Unavailable (0/0)**
means there were no opportunities. Orange rings mark contributing trials or
successful pair starts. Thin light rings show other eligible observations.
Expand the list to read trial numbers or pairs such as **7→8**. The first trial
provides the choice and reward that qualify the pair. The last trial cannot start
a pair. Counts cover the full recording, while the highlights and list cover the
current page of up to 100 trials.

For a withheld choice sequence, review **Warnings and checks** and the source
records. MATLAB **Events only** imports keep their raw event inspector. The
timeline, highlights, and rolling window are review controls. The compact CSV
and Excel exports retain their original numeric columns and values.

## Export results

Use **Export results…** to choose CSV or Excel and a parent folder. The application
suggests `YYYYMMDD-trial-cruncher-export-projectname` using the local date and saved
project filename. Unsaved projects use `unsaved`. You can replace the suggestion.
If the name already exists, the app creates a new folder ending in `-2`, `-3`, etc.
The concise Data table contains one row per
successfully imported recording, including rows hidden by filters and recordings
marked Excluded or Not reviewed. Failed and unimported paths appear in the metadata.

Data contains ID, Phase, Treatment, proportion correct, perseverative and regressive
errors, adjusted regressive proportion, four win-stay/lose-shift probabilities, trials
to criterion, and trials per minute. Proportion correct is a fraction from 0 to 1.
Trials to criterion is the ordinal of the choice completing three consecutive correct
choices. Trials/min is 60 × recorded choices / task duration. Med-PC duration is S.
MATLAB PRL duration is the last choice timestamp minus the first St1 cue timestamp plus five seconds.

The default CSV export contains `data.csv`, `trials.csv`, `metadata.csv`, and
`manifest.json`. The Excel export contains `results.xlsx` (sheets **Data**, **Trials**,
and **Metadata**) and `manifest.json`. With an active plan, check **Include animal analysis** on the **Export** tab to add
one **Animal Comparison** sheet to the workbook or all four analysis tables to CSV.
The core recording columns stay the same whether the batch
is Med-PC, MATLAB, or both, and every Data row has a Source file. MATLAB event stores
and raw arrays are not in this export.
Open **Detailed exports** when you need the wide session, choice, and phase tables,
the MATLAB inventory and arrays, or the animal analysis tables. Where those tables
repeat a Data or Trials fact, they use the same column name and the same 1/0 Choice
and Outcome encoding.

An empty metric means it could not be calculated. A numeric zero is a result.
Metadata records warnings and reasons for unavailable metrics, plus source identifiers
and analysis settings. The source hashes are checked before and after export. Changed
or unavailable sources require re-import.

Discovery never writes to inputs. It does not check content validity or readability
beyond filesystem metadata. Full resolved paths are displayed and may appear in logs;
review logs before sharing them outside the laboratory.

The Excel workbook keeps every recording's choices on one **Trials** sheet, with
the subject in the ID column. Choice is 1 for a correct choice and 0 for an incorrect
choice. Outcome is 1 for rewarded and 0 for unrewarded. An unknown choice or outcome
stays blank. A Metadata sheet carries the source and calculation details. See
[Excel export and safeguards](docs/excel-export.md).

## Pool animals and compare conditions

Assign a condition, phase, and **Include** to the intended recording for each
animal × condition × phase. Open **Animal analysis…**, choose within- or between-subjects,
and select the conditions and phases. **Apply and preview** renders an interactive **Visual comparison plot** (showing individual animal markers, paired trajectories across phases or treatments, and pooled ratio-of-sums bars with live hover/keyboard readouts) above the pooled
evidence, individual animal values, side-by-side comparisons, and source audit tables.
The metric tables group rows by metric by default. Click a column heading for a quick sort,
or open **Sort rules** to set the first sort column and add tie-breakers, each ascending
or descending. Each results table remembers its own rules. Choose **Save project** to
keep the plan and these display preferences between launches. The optional **Animal Comparison**
sheet contains the **Condition comparison** data from the preview. Detailed
exports always include all four analysis tables when a plan is active. See [aggregation and pairing](docs/aggregation-pairing-spec.md).

## Save and reopen an analysis

Use **Save project** to store the selected paths, phase assignments, analysis
configuration, source hashes, manual analysis metadata/inclusion, and discovery settings in a `.tcproj.json` file.
**Open project…** restores the setup and reports changed or missing sources. Click
**Import recordings** after opening to rebuild results; project files contain setup,
not cached calculations. **Check sources** refreshes source status without importing.
Both exports verify source content and require re-import of changed files.
See [saved projects and source verification](docs/projects.md).

## Testing

```sh
python -m pip install -e '.[test]'
pytest
ruff check .
ruff format --check .
```

Set `TRIAL_CRUNCHER_WEBENGINE_TESTS=1` to include embedded-renderer workflow tests.
GUI tests use Qt's offscreen platform automatically. On Linux without Qt runtime
libraries, install your distribution's EGL/OpenGL packages before running GUI tests
(Ubuntu CI uses `libegl1` and `libopengl0`). See [testing](docs/testing.md).

## Structure

```text
src/trial_cruncher/
  cli.py, __main__.py       CLI entry points; lazy GUI import
  discovery.py             Read-only discovery and per-path issues
  logging_config.py        Structured application logging
  models.py                Canonical records and calculated results
  readers.py               Content detection and raw extraction contract
  medpc.py                 Med-PC text extraction and raw provenance
  matlab.py                TDT MATLAB event-store extraction and provenance
  normalization.py         Raw-to-canonical conversion contract
  prl.py                   Confirmed PRL choice decoding and count validation
  processing.py            GUI-independent single-file import results/errors
  paradigms.py              Explicit task configuration
  metrics.py               Task-specific calculation contract
  prl_metrics.py           Approved PRL summaries and strict eligibility diagnostics
  phase_metrics.py         Phase errors/strategies, configuration, and ratio evidence
  projects.py              Validated project setup and atomic local saves
  source_tracking.py       Content fingerprints and stale-source checks
  tables.py                Versioned session/choice table schemas
  exporters.py             Exclusive-create CSV writer and CSV/Excel export bundles
  excel.py                 Literal Excel cells, quality sheet, and provenance chunks
  gui/                     Desktop shell, WebChannel bridge, Qt models and workers
  gui/web/                 Bundled HTML, CSS and JavaScript workspace
tests/                     Synthetic core and offscreen GUI checks
docs/                      Architecture, metric standards, testing, lab handoff
.github/workflows/ci.yml    Python 3.12/3.14 lint and test jobs
```

Animal aggregation and condition pairing are available through **Animal analysis…**. See [architecture](docs/architecture.md) and
[metric conventions](docs/metrics.md).

## Project status and next milestones

1. Expand independent validation beyond the seven supplied partial sessions. Five
   timeouts and two manual stops now pass local consistency checks, with unused
   trailing slots preserved raw under a versioned exclusion rule. See
   [partial-session validation](docs/partial-session-validation.md).
2. Review the seven implemented PRL summaries against additional independent examples.
3. Validate animal-level comparisons on a representative experiment with reviewed treatment assignments.
4. Add broader task configuration and trial-timing/latency metrics where source timestamps support them.

Trial Cruncher is released under the [MIT License](LICENSE). Created and maintained by Brandon Oliver.
