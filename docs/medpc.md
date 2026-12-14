# Med-PC reader and PRL normalization

## Supported scope

`MedPCReader` reads one UTF-8/ASCII Med-PC text session per file, including a UTF-8
BOM and Windows CRLF line endings. Detection looks for nonempty `File:` and `MSN:`
headers, not a filename extension. `can_read()` examines the first 64 KiB as a format
probe; `read()` performs structural validation. Program source `.MPC` files and macOS
AppleDouble `._*` sidecars are not session exports.

`PRLNormalizer` interprets only the exact `MSN` names `PRL_BO`, `PRL_OPTO`, and
`PRL_OPTO_CORSTIM`. On November 4, 2026, the project owner confirmed that `PRL_OPTO`
uses the same MPC setup as CORSTIM and PRL_BO, extending the existing confirmed
interpretation to that program name. Original names are preserved in provenance.
Program names do not identify future code revisions reliably:
changes to acquisition code require renewed schema review and a normalizer version
change when interpretation changes. Other programs can be extracted as raw data, but
are rejected by this normalizer rather than assigned PRL semantics.

FR, extinction (EXT), and progressive-ratio (PR) Med-PC programs are recognized from
the `MSN` name and shown as display-only counters. `Acquisition` or `Acq` selects FR,
`Extinction` selects EXT, and a `PR` word selects PR. `PRL_BO`, `PRL_OPTO`, and
`PRL_OPTO_CORSTIM` stay on the PRL path. An unknown or ambiguous name stays raw and
is still reported as an unsupported PRL program. Lever versus nosepoke and pellet
versus infusion are read from the same name when only one of each pair is present.
Session settings such as `D` and `B` always come from the output file.

The counters are labels for cross-checking. They do not enter session metrics, phase
metrics, animal analysis, or the compact export. Detailed export can add
`medpc_session_info.csv` (Excel sheet **Med-PC session info**), with every value
marked display-only. For FR1, rewards `E(6)` equal to ratio-phase presses `E(0)` plus
one is the known off-by-one recording and does not raise an inconsistency warning.
The file value is still shown. A larger disagreement on an FR1 session is reported.

**Med-PC session info** shows the selected subject's recordings, including files
without a matching MATLAB session. The date comparison uses Med-PC `Start Date`
and the MATLAB block date. The MATLAB subject comes from the filename prefix
before the first underscore. Multiple files can match a subject and date. Check
the displayed filenames before interpreting those matches. The recordings stay
independent in all calculations.

For FR and PR, `E(0)` counts active responses during the ratio phase. The panel
adds `E(0)` through `E(2)` for the active total and `E(3)` through `E(5)` for the
inactive total. Missing components leave the corresponding total unavailable.
For extinction, `E(0)`, `E(1)`, and `E(2)` give active responses, inactive
responses, and seconds since the last active response.

Reader version is `"1"`; normalizer version is `"2"`. Version 2 recognizes
[owner-confirmed unused trailing slots](prl-unused-slots.md) with full raw retention.

## Use

With the project environment activated:

```sh
trial-cruncher --inspect-medpc "data/your-session.txt"
```

For a PRL program this prints a JSON inspection containing source path/hash, program,
identifiers, task duration, decoded choices, summary checks, and warnings. For an FR,
EXT, or PR program it prints the labeled counters instead, with `display_only` set.
Warnings/errors are also structured logs on standard error. Exit codes are **0** for a
warning-free inspection, **1** for read failure or an MSN that is neither PRL nor
FR/EXT/PR, and **2** for a completed inspection with warnings (argument usage errors
also follow argparse's exit code 2). This is an inspection command, not a CSV/Excel
export pipeline.

For GUI review, launch `trial-cruncher --gui`, add files or a folder, and click
**Import recordings**. Click a file to browse Session details, Decoded choices, Warnings
and checks, and Source text. The Session metrics tab shows the seven owner-approved
PRL summaries, with strict withholding and diagnostic counts; see
[their definitions](prl-session-metrics.md). The same reader and normalizer drive both interfaces.
The choice table displays unavailable fields explicitly and preserves source array
indices/order. Failed files have no decoded choices; if extraction succeeded before
normalization failed, their original headers and source remain available.

Imports run in the background with per-file progress. Cancel stops before the next
file, retaining completed results. Re-importing replaces prior results, including
when a file has changed or become unreadable. Source review is read-only.
**Save CSV tables…** saves the reviewed recordings to a fresh folder. **Detailed CSV…** keeps the wide session and choice tables, preserving
raw metadata, warnings, and missing values; see [CSV export](csv-export.md).
Closing waits for the active file and cancels remaining imports; during export it
waits for the export to finish.

Programmatic use keeps raw extraction independent of PRL interpretation:

```python
from pathlib import Path

from trial_cruncher.medpc import MedPCReader
from trial_cruncher.prl import PRLNormalizer

path = Path("data/your-session.txt")
raw = MedPCReader().read(path)
(session,) = PRLNormalizer().normalize(raw, path)

print(raw["headers"])
print(raw["arrays"]["C"])  # Original zero-based index -> Decimal value
print(session.duration_s)
for choice in session.events:
    print(choice.raw_values["index"], choice.timestamp_s, choice.attributes)
print(session.metadata["summary_checks"])
print(session.warnings)
```

## Raw extraction and provenance

The reader returns a typed mapping containing:

- Original header strings, including identifiers with leading zeroes, the original
  Windows `File` value, and unknown headers.
- Scalars and arrays as `Decimal` values. Array dictionaries preserve each explicitly
  printed index; no values are filled in for missing indices. Empty arrays differ
  from absent variables. Unknown variables and negative numeric values remain raw.
- The decoded source text with original newline characters (initial UTF-8 BOM removed),
  SHA-256 of the original bytes, resolved local source path, reader version, and source
  line numbers for headers, variables, and array elements.
- Warnings for sparse or out-of-order array indices.

The source text retains lexical details beyond parsed values. Duplicate headers,
variables, overlapping array indices, malformed numeric tokens, orphan array rows,
unrecognized lines, and concatenated sessions raise `MedPCReadError` with file/line
context instead of silently overwriting or dropping content. Numbers may use decimal
or scientific notation; nonnumeric and nonfinite tokens are rejected. Unsupported
text encodings fail explicitly. The reader never writes to inputs.

## Confirmed interpretation

`S` is task duration in seconds, measured from task start to finish. Header times
include the period when the program was loaded before the animal began the task;
their difference is **not** task duration. Missing, negative, or unrepresentable `S`
produces an unavailable duration and warning, with no header-time fallback.

`D` is the session's configured correct lever (`0` left, `1` right), chosen opposite
to the animal's preferred training lever. It is preserved unchanged in the raw scalar
map; training preference is not analyzed or inferred.

`C` encodes each choice as the task timer, which advances in 0.1-second increments,
plus an outcome code:

| Added value | Correct | Rewarded |
|---|---|---|
| `0.01` | yes | yes |
| `0.02` | yes | no |
| `0.06` | no | yes |
| `0.07` | no | no |

Decode the hundredths-place digit using decimal arithmetic and subtract its value
from the raw number. For example, synthetic `12.91` means a correct/rewarded choice
at **12.9 seconds**, not 12.91 seconds. "Rewarded" describes the program's pellet
outcome; it does not establish physical delivery or retrieval.

Each `Session.events` entry is a `choice` with task-relative `timestamp_s` and
`attributes` containing `outcome_code`, `correct`, and `rewarded`. Original value,
array name/index, and source line remain separate in `raw_values`. Events are ordered
by source array index, never sorted by timestamp. Unknown codes, negatives, excessive
fractional precision, or unrepresentable values remain choice records with unavailable
decoded fields and a warning. Decreasing timestamps and choices beyond `S` are flagged.

The exact `-987.987` terminator written by the supplied programs is retained raw but
is not a choice. Any values after it remain raw and generate warnings rather than
being interpreted. No rounded marker variants or zero-padding conventions are assumed;
unrecognized negative values or zero-valued `C` entries outside a fully corroborated
unused tail are flagged. Recognized unused slots are excluded from choice events
but retain their values, indices, and source lines in raw metadata. Actual sample
exports omit the terminator.

There is no hardcoded trial count, session maximum, reversal point, subject count,
or group assignment. A choice event is not a reconstructed trial interval. The reader
does not invent trial start times, trial identifiers, or a session identifier; absent
session IDs remain `None`. `source_file` and original array indices provide provenance.

## Head entries and stored summaries

Head entries are no longer recorded in this protocol. `A[4]`, `F`, and `J` are
preserved raw but excluded from interpretation. The session explicitly records
`head_entries_recorded=False` and `latency_available=False`. A saved zero head-entry
counter is not treated as a measured zero. No response/retrieval latencies are computed,
and differences in `F` encoding between programs are irrelevant to this normalizer.

Counts decoded from `C` are checked against `A[0]` (correct), `A[1]` (incorrect),
`A[2]` (total), and `B[0:4]` (the four outcomes in the table above). Each check is
`True` for a match, `False` for a mismatch, or `None` when a comparison is unavailable.
Saved values are never corrected. Missing/fractional/negative summary counts produce
warnings. Missing/sparse/invalid `C` or data after a terminator makes all comparisons
unavailable; an explicitly empty `C` can be compared against genuine saved zero counts.

`A[3]`, `A[5]`, and the optogenetic program's `A[6]` remain saved source values, not
newly calculated metrics. In the supplied code, `A[5]` is **a fraction** computed as
`A[0] / Y`, despite its "Percent Correct" comment. `Y` is the configured maximum
number of choices and is not exported in these samples. The normalizer does not
recompute this fraction, substitute observed choice count for `Y`, or infer whether
a session ended by reaching its limit or by timeout. See [metrics.md](metrics.md)
before adding any behavioral calculations.

## Verification and limits

On October 23, 2026, local verification of the four supplied de-identified recordings
decoded 120 choice records and matched all 28 saved count comparisons, with no warnings.
Both the programmatic reader and CLI were checked; hashes and modification times
remained unchanged. These recordings and their `.MPC` files stay under ignored `data/`
and are not bundled with tests or published.

On October 27, 2026, an offscreen GUI integration check imported the same four files,
displayed all 120 choices and 28 matching checks, and verified unchanged input hashes
and modification times. Session-detail and choice-table screenshots were inspected.
This does not establish native desktop/dialog behavior on every supported OS.

Automated tests use independently constructed synthetic exports, including known
timestamps/outcomes, missing data, sparse arrays, malformed input, summary mismatches,
unsupported programs, and CLI error behavior. This is software verification and local
consistency checking, not general scientific validation of Med-PC or PRL analysis.
On November 4, 2026, after the owner's compatibility confirmation, five note-confirmed
timeout recordings across CORSTIM and PRL_OPTO passed local raw/decoded/metric/export
consistency checks. With owner-confirmed unused-tail handling in normalizer version 2,
two manual stops also produce available metrics. All seven recordings provide 118
choices and 49 matching saved-count checks; 174 unused slots remain raw and are
explicitly documented in exclusion metadata. See
[partial-session validation](partial-session-validation.md) for evidence and limits.

Seven PRL session-summary metrics are implemented separately from extraction and
normalization. Additional metric families, configurable batch analysis, and
general Med-PC dialect support remain future work. The separate
[MATLAB reader](matlab.md) imports TDT event stores without interpreting them as Med-PC choices.
Session CSV schema 5 includes the seven calculated values with versioned definitions,
strict withholding reasons, and diagnostics; raw observations remain unchanged.
Excel export also supports the same reviewed tables; see [Excel export](excel-export.md).

Phase behavioral metrics are now available separately using an explicitly assigned
phase and the owner-confirmed fixed-contingency/no-omission profile. Use **Assign
phases…** before import, or pass `phase="Reversal"` to `import_medpc_file()`. The
reader/normalizer and existing session definitions are unchanged by this addition.
See [phase metrics](medpc-behavioral-metrics-spec.md). Med-PC trials per minute is now implemented separately from the deferred MAT rate;
see [Med-PC rate definition](medpc-trials-per-minute.md).
