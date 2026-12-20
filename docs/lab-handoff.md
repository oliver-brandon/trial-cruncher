# Lab handoff: analyzing PRL data with Trial Cruncher

This guide is for lab members who will run Trial Cruncher after Brandon leaves.
It is written for people who analyze data, without assuming programming
experience. Trial Cruncher reads lab PRL recordings, shows the scores, and
writes spreadsheet files you can open in Excel.

PRL means probabilistic reversal learning: the animal chooses between two
options, rewards are not guaranteed, and the better option can switch later in
the session.

Keep this file with the lab copy of the app. Technical details for people who
maintain the software are in the other `docs/` files and in [README.md](../README.md).

## What you need

- A Windows x64 computer, or an Apple Silicon Mac (M1 or later).
- The installer from [GitHub Releases](https://github.com/oliver-brandon/trial-cruncher/releases).
- Your Med-PC PRL files and/or MATLAB `.mat` PRL files. Keep the original
  recordings. Trial Cruncher never changes them.
- A folder where you can save project files and export folders.

Intel Macs, Windows ARM computers, and Ubuntu are not covered by the desktop
installers. Ask whoever maintains the repository if you must run on those
machines.

## Install on Windows

1. Open [Releases](https://github.com/oliver-brandon/trial-cruncher/releases).
2. Download the latest `Trial-Cruncher-v…-Windows.exe` file. For version 0.4.0
   that file is `Trial-Cruncher-v0.4.0-Windows.exe`.
3. Run the installer. Windows may show a SmartScreen warning because the
   installer is unsigned. Choose **More info**, then **Run anyway**, if you
   trust this lab download.
4. Open **Trial Cruncher** from the Start menu.

Use the installer. The portable `.zip` is a separate download and is not the
copy that updates itself.

## Install on macOS

1. Open [Releases](https://github.com/oliver-brandon/trial-cruncher/releases).
2. Download the latest `Trial-Cruncher-v…-macOS.pkg` file. For version 0.4.0
   that file is `Trial-Cruncher-v0.4.0-macOS.pkg`.
3. Open the package and follow the installer. The Mac package is signed and
   notarized.
4. Open **Trial Cruncher** from Applications.

## Automatic updates (Velopack)

Installed copies use Velopack, the built-in updater.

- The app checks for a newer version a few seconds after it opens, then every
  six hours.
- You can also choose **Help → Check for Updates…**.
- When an update is ready, an orange button appears on the status bar, such as
  **Update 0.4.0**. Click it, read the notes, then download and restart.
- Save your project and wait for import or export to finish before updating.
  The app will ask you to do that if work is still open.
- If the computer is offline, the automatic check can fail quietly. Use
  **Help → Check for Updates…** when you are back online.

A source checkout or a portable unzipped copy is not managed by the updater.
If **Help → Check for Updates…** says this launch is not managed by the
updater, install from the Windows `.exe` or Mac `.pkg` instead.

## Which files Trial Cruncher can read

| File | What it is | What Trial Cruncher does |
| --- | --- | --- |
| Med-PC PRL export (`.txt`, `.med`, or another text export) | A session from `PRL_BO`, `PRL_OPTO`, or `PRL_OPTO_CORSTIM` | Scores the session as PRL |
| MATLAB `.mat` from TDTbin2mat | A classic MATLAB v5 TDT recording | Shows raw events, or scores PRL if you check **Score MATLAB as PRL** |
| MATLAB v7.3 / HDF5 `.mat` | A newer MATLAB save format | Not supported yet. That file fails with a clear error; the rest of the batch can continue |
| `.MPC` program source, `._*` sidecar files | Not session data | Reported as failures if they are included |

Default file extensions are `.mat`, `.txt`, `.med`, and `.mpc`. Open
**File options…** if your Med-PC files use another extension. Check
**Include subfolders** when a folder contains nested session folders.

### How animal IDs are read

- Med-PC uses the `Subject` header in the file.
- MATLAB uses the filename text before the first underscore. `M17_day2_block.mat`
  becomes `M17`. A name with no underscore uses the whole filename without `.mat`.
- If a header or filename is wrong, set **Subject ID override** in
  **Session metadata…**. The original ID stays in Metadata as **Source ID**.

## Day-to-day workflow

The top tabs are **Import**, **Review**, **Export**, and **Project**. Work
left to right.

### 1. Load sessions

1. Open **Import**.
2. Choose **Add files…** or **Add folder…**.
3. Optional: **Assign phases…** and **Session metadata…** (see below). You can
   also do this after import.
4. For a MATLAB PRL batch, check **Score MATLAB as PRL**. Leave it unchecked
   to inspect raw MATLAB events only. The checkbox applies to every MATLAB file
   in the batch on the next import.
5. Choose **Import recordings**. Wait for the progress bar. One bad file does
   not stop the others.
6. After a successful import, the window moves to **Review**.

**Cancel after current file** keeps finished files and leaves the rest
unimported. **Clear selection** under **File options…** empties the batch.

### 2. Assign phases, treatments, and inclusion

Phase and treatment are labels **you** enter. Trial Cruncher does not guess
them from filenames or Med-PC headers.

**Assign phases…**

- Label each file **Acquisition**, **Reversal**, or a custom name such as
  **Reversal 2**.
- Phase metrics stay blank until a phase is assigned. Session counts and
  Trials/min do not need a phase.
- Saving a phase updates already imported recordings immediately.

**Session metadata…**

- **Condition / treatment**: the group or drug label, such as `Vehicle`.
- **Subject ID override**: use this when the source ID is wrong.
- **Inclusion**: **Not reviewed**, **Include**, or **Exclude**. Exclude needs a
  reason. Animal analysis uses **Include** recordings only.
- Excluded files still appear in the export, with their flags.

To fill many rows at once:

1. Open **Assign phases…** or **Session metadata…**.
2. Open **Import CSV / paste…**.
3. Choose a CSV/TSV file, or paste rows from Excel or Google Sheets.
4. Recognized headers are **File** (or **ID**), **Phase**, **Treatment**,
   **Subject ID override**, **Inclusion**, and **Reason**.
5. Choose **Stage imported rows**, check the staged values, then
   **Save assignments**.

Use a **File** column when two sessions share an ID. An **ID** column matches
every session with that saved animal ID.

You can also select rows with the checkboxes, Shift-click a range, choose a
field, and use **Apply to selected** or **Apply to all files**.

### 3. Review scores and the trial timeline

On **Review → Sessions**, each row is one recording. Columns match the export
**Data** sheet: **File**, **Quality**, **ID**, **Phase**, **Treatment**, then
the PRL scores.

**Quality** labels you will see:

| Label | Meaning |
| --- | --- |
| Available | Scores are present and the file has no warnings |
| Warnings | Scores are present, but the file has warnings. Hover the cell |
| Withheld | Trial Cruncher refused to score because the choice record is incomplete or disagrees with saved counts |
| Unavailable metrics | At least one score could not be calculated |
| Events only | MATLAB file imported without **Score MATLAB as PRL** |
| Failed | The file could not be read as a supported recording |
| Not imported / Pending | The file has not finished importing |

A blank score means the value could not be calculated. A real zero stays `0`.
Hover a metric for the reason it is blank.

To inspect one recording:

1. Select the row.
2. Choose **Inspect recording**.
3. Open **Trials** for a Med-PC or scored MATLAB session.

On **Trials**:

- Green markers on the upper row are correct choices. Red markers on the lower
  row are incorrect.
- Filled markers are rewarded. Hollow markers are unrewarded.
- The dashed line is the trial that completed the first run of three
  consecutive correct choices. Errors before that line are perseverative.
  Errors after it are regressive. If the animal never reaches that run, every
  error is perseverative.
- **Rolling proportion correct** shows accuracy over the last 5 trials by
  default. You can set the window from 1 to 100.
- Hover a marker for the choice, outcome, time, and rolling accuracy. Click to
  keep that trial selected. Use Left/Right, Home, or End to move through the
  page. Click a trial row to find its marker.
- Choose **Highlight**, or click a metric in the batch table, to see which
  trials counted. **0.0000 (0/1)** means zero successes in one opportunity.
  **Unavailable (0/0)** means there were no opportunities.

Other inspector tabs:

- **Session details**: IDs, duration, and source information.
- **Session metrics**: recorded, correct, incorrect, rewarded, and unrewarded
  choices, proportion correct, and trials per minute.
- **Phase metrics**: phase accuracy, perseverative and regressive errors,
  adjusted regressive proportion, and win-stay / lose-shift.
- **Analysis metadata**: the treatment, inclusion, and reason you entered.
- **Decoded choices**: Med-PC choice list.
- **MAT events**: raw MATLAB event stores.
- **Warnings and checks**: problems and saved-count comparisons.
- **Source text**: the original Med-PC text.

Use **More views → Session diagnostics** or **Phase results** when you need the
older technical tables. Filters change only what you see. Import and export
still use the full batch.

### 4. Run animal-level analysis

Do this after treatments, phases, and **Include** are set.

1. On **Review**, choose **Animal analysis…**.
2. Choose **Design**: **between-subjects** or **within-subjects**.
3. Check the **Conditions** and **Phases** to include.
4. Choose **Apply and preview**.
5. Review the **Visual comparison plot**, pooled metrics, animal values,
   condition comparison, and analysis audit.
6. Use **Sort rules** if you need a custom table order.
7. Choose **Save project** so the plan is kept.

Animal analysis uses one **Include** recording per animal × treatment × phase.
If two Included files occupy the same cell, the preview asks you to pick one.
Date and import order never choose a winner for you.

If the dialog says to assign a condition or phase, go back to
**Session metadata…** or **Assign phases…**, save, and import again if needed.

### 5. Save and reopen a project

A project file (`.tcproj.json`) stores the file list, phases, treatments,
inclusion, MATLAB scoring checkbox, and animal-analysis plan. Calculated
scores are rebuilt when you import again.

1. Open **Project**.
2. Choose **Save project**. The first save asks for a new `.tcproj.json` file.
3. Later, choose **Open project…**, review any missing or changed files, then
   **Import recordings** again. You must re-import after opening a project.
4. **Check sources** looks for moved or edited recordings without importing.
5. **Save project as…** writes a second project file.

Keep project files next to the recordings. If the data folder moves, the
project cannot find the files by filename alone.

### 6. Export results

1. Open **Export**.
2. Edit **Folder name** if you want. The default looks like
   `YYYYMMDD-trial-cruncher-export-projectname`.
3. Choose **Save Excel workbook…** for most lab work, or **Save CSV tables…**.
4. If you ran animal analysis, check **Include animal analysis** to add the
   comparison sheet or tables.
5. Pick a parent folder. Trial Cruncher always creates a **new** folder. If the
   name already exists, it adds `-2`, `-3`, and so on. Earlier exports and
   source recordings stay untouched.

**Detailed exports** are for troubleshooting: wide session/choice/phase tables,
raw MATLAB event stores and arrays, and all four animal-analysis tables.

#### Excel workbook

The default workbook `results.xlsx` has:

| Sheet | What it contains |
| --- | --- |
| **Data** | One row per successfully imported recording |
| **Trials** | One row per recorded choice |
| **Metadata** | Source IDs, hashes, warnings, and reasons for blank scores |
| **Animal Comparison** | Only if you checked **Include animal analysis**. Same numbers as the preview’s **Condition comparison** table |

CSV export writes `data.csv`, `trials.csv`, `metadata.csv`, and `manifest.json`.
With animal analysis included, it also writes `pooled_metrics.csv`,
`condition_comparison.csv`, `animal_metrics.csv`, and `analysis_audit.csv`.

#### Data columns

| Column | Meaning |
| --- | --- |
| ID | Animal ID. Uses the override if you set one |
| Phase | Phase you assigned |
| Treatment | Treatment you assigned |
| Proportion correct | Correct choices ÷ recorded choices, from 0 to 1 |
| Perseverative errors | Incorrect choices before the first run of three correct choices |
| Regressive errors | Incorrect choices after that criterion |
| Adjusted regressive proportion | Regressive errors ÷ choices after the criterion |
| Win-stay correct | Stay on the same option after a rewarded correct choice |
| Lose-shift correct | Switch after an unrewarded correct choice |
| Win-stay incorrect | Stay after a rewarded incorrect choice |
| Lose-shift incorrect | Switch after an unrewarded incorrect choice |
| Trials to criterion | Trial number that completed the first run of three correct choices |
| Trials/min | Whole-session rate. Med-PC uses duration `S`. MATLAB uses last press minus first cue, plus 5 seconds |
| Source file | Path of the recording |

#### Trials columns

| Column | Meaning |
| --- | --- |
| Source file | Recording path |
| ID | Animal ID |
| Phase | Assigned phase |
| Treatment | Assigned treatment |
| Trial | Choice number, starting at 1 |
| Choice | `1` correct, `0` incorrect, blank if unknown |
| Outcome | `1` rewarded, `0` unrewarded, blank if unknown |

Events-only MATLAB files appear on **Data** and **Metadata** and have no
**Trials** rows.

#### Metadata columns you will use most

**Source file**, **ID**, **Source ID**, **Phase**, **Treatment**, **Inclusion**,
**Inclusion reason**, **Warnings**, **Error**, **Metric unavailability**,
**Format** (`Med-PC` or `MATLAB (TDT)`), and **Pe1 window** (MATLAB PRL only).

An empty metric means it could not be calculated. Look at **Metric
unavailability** or **Warnings** before treating a blank as a problem with the
animal.

## Troubleshooting

**A file failed to import.** Open **Messages** on the status bar and
**Warnings and checks** for that row. Common causes: MATLAB v7.3, a `.MPC`
file, an unsupported Med-PC program, or a damaged export. Fix or remove that
file and import again.

**MATLAB scores are blank and Quality says Events only.** Check
**Score MATLAB as PRL**, then **Import recordings** again.

**Phase scores are blank.** Assign a phase, save, and confirm the Sessions
table shows the phase. Session proportion correct can still be present.

**Animal analysis is empty or blocked.** Each recording you want in the
comparison needs a treatment, a phase, and **Include**. Two Included files for
the same animal, treatment, and phase must be resolved by hand.

**The animal ID looks wrong.** MATLAB IDs come from the filename before the
first underscore. Date-prefixed names such as `2026-12-01_M17.mat` will not
yield `M17`. Set **Subject ID override**, or rename copies of the files (never
the only original) so the ID is first.

**A bulk paste did not match.** Use **File** with the filename or full path.
An **ID** match uses the saved effective ID, including any override. Every row
must have the same number of cells as the header. Leave a trailing comma if
the last cell is blank.

**Warnings on an otherwise usable file.** Hover **Quality** or open
**Warnings and checks**. Warnings stay with the export. They do not delete the
scores unless Quality is **Withheld**.

**Export says the source changed.** The recording was edited or replaced after
import. Re-import, then export again.

**Check for updates does nothing useful.** Confirm you installed the `.exe` or
`.pkg`, the computer is online, and no import/export is running. Save the
project first.

**The project cannot find files.** Restore the original folder path, or add
the files again and save a new project.

## Report a problem

Open an issue at
[github.com/oliver-brandon/trial-cruncher/issues](https://github.com/oliver-brandon/trial-cruncher/issues).

Include:

- Trial Cruncher version (the update notes, or the installer filename)
- Windows or macOS
- What you clicked
- The **Messages** text, and the Quality / warning text if you have it
- Whether the file is Med-PC or MATLAB, and whether **Score MATLAB as PRL**
  was checked

Share identifiable animal records on a public issue only after the lab
approves that file. A screenshot of the warning is often enough.

## Optional command-line checks

Most lab work uses the window. If someone asks you to inspect one file without
opening the scores:

```text
trial-cruncher --inspect-medpc "path\to\session.txt"
trial-cruncher --inspect-mat "path\to\recording.mat"
```

On a desktop install, use `trial-cruncher-cli.exe` next to the Windows app, or
`Contents/Resources/bin/trial-cruncher-cli` inside the Mac app bundle.
`--inspect-mat` lists MATLAB event stores. It does not calculate PRL scores.
`--inspect-medpc` prints decoded Med-PC choices and warnings.
