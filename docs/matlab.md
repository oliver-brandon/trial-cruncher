# MATLAB recordings

Trial Cruncher imports a supported TDT MATLAB file as one recording. Add it with
**Import → Add files…** or **Add folder…**, optionally assign a phase, treatment,
and inclusion status, then choose **Import recordings**. A batch may contain both
MATLAB and Med-PC files. Select the MATLAB row in **Review → Sessions** and choose
**Inspect recording**. The **MAT events** inspector lets you select an event store
and browse its onset, offset, or data array. The session details identify the source,
its hash, and available recording metadata.

The MAT reader exposes the recorded event arrays. Store names are not used to guess
the task. On the Import tab, choose **MATLAB task** before import: **PRL**, **FR**,
**EXT**, or **PR**. The file does not contain that choice. Leaving the task unset
leaves scores blank. Each MATLAB row in the Sessions list has an animals control
and editable ID, phase, and treatment fields. The filename only fills those in.
A one-animal name prefills the ID as the text before the first underscore. A
two-animal name prefills both animals only when it is exactly
`ID_phase_treatment_ID_phase_treatment` (`NA` in a treatment position means no
treatment). Any other two-animal name stays blank. Edits you type replace the
prefill and are saved with the project.

Import warnings for a readable file are kept with the session. They appear in
**Review → Warnings and checks** (and in the session summary when any are present),
in the overview **Warnings** column, tooltips, and search text, and in export
metadata: the manifest input `warnings`, `sessions.csv` `warnings_json`, the compact
**Metadata** Warnings column, and the Excel **Quality** `warnings_json` field. The
same messages are stored on the recording inventory (`warnings` in the inspect JSON
and in `mat_recording`). Until a task is chosen, overview quality is **Choose task**.
A MATLAB PRL import uses the same quality labels
as Med-PC: **Available**, **Warnings**, **Withheld**, or **Unavailable metrics**.
FR, EXT, and PR use those labels for the TTL scores below. Extinction rewards and
a progressive-ratio breakpoint with no completed ratio stay blank on purpose.
Sessions with import warnings also appear under **Warnings** and **Needs attention**.

## Supported file and fields

The current reader accepts a classic MATLAB v5-format file containing the scalar
`data` structure produced by TDTbin2mat. It reads `data.epocs`, a structure whose
fields are named event stores. Each recognized store is a scalar structure. Optional
numeric `onset`, `offset`, and `data` fields are kept when present. Onsets and
offsets must be vectors. Their values are seconds on the TDT recording clock. The
data field may be a numeric array of any shape. The reader keeps each array's values
and order, including zeros, duplicates, and nonfinite values. It records missing
arrays separately from arrays that are present but empty, and retains the data
array's shape. The fields are reviewed independently, without assuming that their
lengths match.

A store with none of `onset`, `offset`, and `data` is skipped. The rest of the file
still imports, and the warning names that store. The store is omitted from the event
inventory and from `mat_event_stores`. A `data.epocs` structure with zero stores
imports with a warning. A store that is not a structure, a non-numeric field, or an
onset or offset that is not a vector still fails that file.

When present and textual, `data.info.blockname`, `data.info.date`, and
`data.info.utcStartTime` are recorded as source text. Empty text is recorded as
missing, without a warning. A non-text value is dropped and the warning names the
field. The recorded source path is the resolved path, including a symlink target,
matching Med-PC. Export tables use that same resolved path for the recording, so
the manifest, sessions, event stores, arrays, compact Data and Metadata, and animal
analysis audit all identify the same recording. If two selected paths resolve to the
same imported MAT recording, export asks you to select one and review its assignments.
Source checks still hash the path that was
selected, which may be a symlink or contain `..`. Source SHA-256, reader version,
time unit, clock origin, store inventory, and these warnings are retained for
provenance. Other MAT variables and
fields, such as photometry streams and snippets, remain in the original source file
and are outside this event-store view. The input is never modified.

A file that is not a MATLAB file, a MATLAB v7.3 or HDF5 file, or a v5 file whose
top-level structure is not a scalar `data` struct with a `data.epocs` struct still
fails that file with a clear error. The rest of the batch can continue. SciPy
`MatReadWarning` during the read also fails that file. Other warning categories,
including `DeprecationWarning`, do not.

## File size and memory

SciPy can skip top-level variables other than `data`
(`loadmat(..., variable_names=["data"])` and `MatFile5Reader.get_variables`).
That does not avoid the photometry streams: TDTbin2mat stores them inside the one
`data` variable, and the v5 reader materializes each struct field while reading that
variable. There is no supported field filter on `MatFile5Reader` or its Cython
matrix reader, so a partial load would be a separate MAT parser. The reader therefore
still copies the whole file to a temporary snapshot and loads the whole `data` struct.

The snapshot is about one copy of the file on temporary disk. The loaded struct,
including streams, is additional RAM of about the same size again when those arrays
are stored uncompressed, so the rough cost is twice the file size. The snapshot
hash is still the SHA-256 of the bytes that were decoded. A source larger than
500 MB (`LARGE_MAT_FILE_BYTES`, 500 × 1024 × 1024 bytes) imports with a warning that
states that cost. The file is still read; the warning does not skip it or change
the hash.

Inspect the same inventory without starting the desktop interface:

```sh
trial-cruncher --inspect-mat "data/your-recording.mat"
```

The command prints JSON with the source path and hash, available recording metadata,
per-store array counts and data shape, and any import warnings. It returns exit
code 0 on success and 1 on a read or format failure. Warnings do not change the
exit code. It does not calculate behavioral metrics or print the array values.

## FR, EXT, and PR behavior

Choose **FR**, **EXT**, or **PR**, then import. One animal reads the `a` stores.
Two animals split the file: `a` is the first animal and `b` is the second. Each
store onset is one event. Lever and reward offsets are not extra presses. Time
zero is the earliest house-light onset. Session duration is the last house-light
offset minus that onset, when an offset falls at or after the onset. Counts do
not use the Med-PC ratio, time-out, or session limit.

| Store | Meaning |
|---|---|
| `aHL_` or `aHL` (`bHL_` / `bHL` for animal 2) | House light. Onset is program start |
| `aRw_` or `aRw` | Reward |
| `aRL_` or `aRL` | Active choice: right lever or nosepoke |
| `aLL_` or `aLL` | Inactive choice: left lever or nosepoke |

TDTbin2mat usually keeps the trailing underscore. The bare name is used only when
the underscored store is absent. Both forms together make that store ambiguous.
These names are the ones supplied for these rigs. Other spellings are not read.

Scored columns, in the same export style as the PRL columns: Active presses,
Inactive presses, Rewards, Session duration (s), Latency to first active press (s),
Active presses/min, Inactive presses/min, and, for PR, Breakpoint. Rates are
`60 × presses / duration`. Extinction rewards are blank, not zero, even if a
reward store has events. The breakpoint is the last completed step in
`1, 2, 3, 5, 8, 12, 18, 27, 40, 60, 90, 135, 200, 300, 450, 675, 1000`, indexed
by the reward count. Zero rewards leaves the breakpoint blank.

The file's MATLAB task is the default for every animal. On a two-animal row,
each animal can override that default to PRL, FR, EXT, or PR. The phase text
stays a label and never selects the task. If the phase label obviously names a
different protocol, the row shows a short hint. Exports, metrics, and the
Med-PC cross-check use each animal's effective task.

A paired Med-PC file (same subject and date) is compared in **Med-PC session
info**. FR and PR compare active presses with `E(0)+E(1)+E(2)`, inactive presses
with `E(3)+E(4)+E(5)`, and rewards with `E(6)`. EXT compares active presses with
`E(0)` and inactive presses with `E(1)`. A mismatch is a flag on that card. It
does not change the MATLAB score, and the Med-PC counters still do not enter
metrics or the compact export. An FR file whose ratio-phase presses are one below
its rewards (the known 99/100 counter glitch) does not flag a MATLAB active-press
total that differs by that same one count when the reward totals match.

## PRL behavior

Choose **MATLAB task: PRL**, then import. Each file is one session. The mapping
below is the one confirmed for these TDT stores. It is not inferred from the file,
and it is not applied when the task is FR or unset.

| Store | Meaning |
|---|---|
| `CL1_` or `CL1` | Correct lever-press timestamps (`onset`) |
| `IL1_` or `IL1` | Incorrect lever-press timestamps (`onset`) |
| `Pe1_` or `Pe1` | Reward timestamps (`onset`) |
| `St1_` or `St1` | Cue timestamps used for the session rate |

TDTbin2mat usually names a 4-character store with the trailing underscore (`CL1_`).
The bare name is used only when the underscored store is absent. If both forms are
present, that store is ambiguous and PRL metrics are withheld.

Presses from `CL1` and `IL1` are merged in time order. The earliest edge represents a press. Later edges of the same class within 1 ms of that retained edge count once. Original arrays and excluded edge indices remain available for provenance. Opposite-class presses within 1 ms make the order ambiguous and withhold the behavioral metrics. The resulting sequence is the recorded choices.
There are no missed-response omissions: every trial is a press. Reward is
probabilistic. A press with no matching `Pe1` is an unrewarded omission.

On real TDT recordings, `Pe1` is very close to the lever press but not the same
timestamp, so an exact match would treat real rewards as omissions. The reward
window is the named constant `PE1_MATCH_WINDOW_S`, `(0.001, 0.1)` seconds:
`(allowed before the press, allowed after the press)`. A press is rewarded when a
`Pe1` onset is at most 1 ms before it, through 0.1 s after it, inclusive. The early
side is only for floating-point jitter. The late side is the confirmed gap.

Each `Pe1` matches at most one press: the nearest press whose window contains it.
When two presses are equally close, the later press wins, so an earlier press
cannot consume a reward that belongs to a later press. A `Pe1` outside every window
is a warning and does not reward a press. Conflicting press classes within 1 ms withhold the metrics because the trial order is unknown.

Compact **Metadata** records the window in **Pe1 window** on each MATLAB PRL row
(`0.001 s before through 0.1 s after the press`). Med-PC, FR, and unselected
MATLAB rows leave that column blank. The same bounds are stored on the session as
`pe1_match_window_s` and travel in the detailed `metadata_json`.

The MATLAB whole-session rate uses definition `prl.mat_trials_per_minute`,
version 4 in the `prl-session-summary` definition set, in choices per minute. Its numerator is the number of eligible recorded
choices after duplicate-edge handling. Its denominator is the elapsed time from the
earliest recorded-animal `St1_` cue to the last choice press, plus 5 seconds.
Cue and press timestamps use seconds on the same TDT clock.

`duration_s = last_choice_s - first_cue_s + 5`

`trials_per_minute = 60 × recorded_choices / duration_s`

For example, 30 choices with the first cue at 50 s and last press at 225 s give
a duration of 180 s and a rate of 10 choices/min. A missing, empty, ambiguous,
or non-finite cue, a missing choice, or a last press preceding the first cue makes
the rate unavailable with a reason. Other eligible choice metrics remain available
when only cue evidence is missing. The cue and last-press timestamps, duration,
raw event vectors and duplicate-edge records are retained in provenance.

Subject ID is the selected filename text before
the first underscore (`M17_day2_block.mat` → `M17`). A filename with no underscore
uses the whole stem. A name with nothing before the underscore leaves the subject
missing and warns. A missing `CL1`, `IL1`, or `Pe1` store, or a non-finite onset,
warns by name and withholds PRL metrics. An empty onset vector is a present store
with zero events, not a missing store.

The mapped presses are choice events with the same `correct` and `rewarded`
attributes as Med-PC. Proportion correct, perseverative and regressive errors,
win-stay and lose-shift, trials to the first three consecutive correct choices, and
trials per minute use the defined MATLAB rate and the existing PRL choice calculations. Trials/min is `60 × recorded choices / duration_s`. Compact Data, Trials, and Metadata use the same columns and encodings as
Med-PC: Choice is 1 or 0, Outcome is 1 for rewarded and 0 for unrewarded, with ID
and Source file. Detailed session, choice, and phase tables use those columns too.
Assign a phase before the phase metrics are calculated; session counts and
trials/min do not require a phase.

## Exports and projects

The default Data table always includes a Source file column, including Med-PC-only
batches, so every row can be traced to its recording. A MATLAB PRL session fills
the same choice columns as Med-PC. FR, EXT, and PR fill the response columns and
leave the PRL choice columns blank. An unselected task and a withheld PRL session
leave the choice values blank, and Metadata gives the reason. A two-animal file
contributes one Data row per animal. The default export does not add a MATLAB
inventory.

**Detailed exports** add the store inventory as `mat_event_stores.csv` or **MAT event
stores**, plus the raw array values as `mat_arrays.csv` or **MAT arrays**. This
inventory lists the source and fingerprint, available recording metadata, store names,
array counts, data shape, and time information. Each array row identifies the source, store, field,
one-based linear index, value, and unit. Each field is enumerated separately in
MATLAB column-major order. Onset and offset values use seconds, while the data
field's unit remains unspecified. Nonfinite values are literal text `NaN`, `+Inf`,
and `-Inf`. The inventory records data-array shape so multidimensional data can
be reconstructed from its linear order. Detailed Excel export enforces the worksheet
row limit and directs larger arrays to CSV.

Save a project to retain each recording's path, source hash, manual phase,
treatment, inclusion settings, and the selected MATLAB task. Opening a project
restores the setup and requires re-import. **Check sources** and both export formats verify source hashes, with
changed or missing sources requiring re-import. Exports create new folders and do
not overwrite source recordings. See [saved projects](projects.md) and
[Excel export](excel-export.md) for the complete safeguards.

The reader was checked against four local Photon Cruncher recordings, including
fixed-ratio and reversal examples, and with synthetic format tests. These checks
establish software behavior for those examples. They do not establish behavioral
interpretation or scientific validity for other recordings.

The animal-analysis tables identify MATLAB and Med-PC session rates with separate
metric IDs. Their different duration definitions are pooled separately within each
condition and phase. Other eligible choice metrics can include either source.
