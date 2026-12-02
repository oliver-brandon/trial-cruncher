# MATLAB recordings

Trial Cruncher imports a supported TDT MATLAB file as one recording. Add it with
**Import → Add files…** or **Add folder…**, optionally assign a phase, treatment,
and inclusion status, then choose **Import recordings**. A batch may contain both
MATLAB and Med-PC files. Select the MATLAB row in **Review → Sessions** and choose
**Inspect recording**. The **MAT events** inspector lets you select an event store
and browse its onset, offset, or data array. The session details identify the source,
its hash, and available recording metadata.

The MAT reader exposes the recorded event arrays. An event store name does not by
itself establish an animal, choice, reward, omission, or trial. Behavioral metrics,
including MAT-derived trials per minute, are unavailable for this input. The filename
and block name are retained as source information rather than used to invent an
animal ID. Phase and treatment are manual assignments. The confirmed Med-PC PRL
rules apply to supported Med-PC recordings, and do not assign meanings to MAT stores.

## Supported file and fields

The current reader accepts a classic MATLAB v5-format file containing the scalar
`data` structure produced by TDTbin2mat. It reads `data.epocs`, a structure whose
fields are named event stores. Each store must be a scalar structure, with optional
numeric `onset`, `offset`, and `data` fields. Onsets and offsets must be vectors.
Their values are seconds on the TDT recording clock. The data field may be a numeric
array of any shape. The reader keeps each array's values and order, including zeros,
duplicates, and nonfinite values. It records missing arrays separately from arrays
that are present but empty, and retains the data array's shape. The fields are
reviewed independently, without assuming that their lengths match.

When present, `data.info.blockname`, `data.info.date`, and
`data.info.utcStartTime` are recorded as source text. Source SHA-256, reader
version, time unit, clock origin, and store inventory are retained for provenance.
Other MAT variables and fields, such as photometry streams and snippets, remain in
the original source file and are outside this event-store view. The input is never
modified. Unsupported structures and MATLAB v7.3 files report an import failure for
that file, while the rest of the batch can continue.

Inspect the same inventory without starting the desktop interface:

```sh
trial-cruncher --inspect-mat "data/your-recording.mat"
```

The command prints JSON with the source path and hash, available recording metadata,
and per-store array counts and data shape. It returns exit code 0 on success and 1
on a read or format failure. It does not calculate behavioral metrics or print the
array values.

## Exports and projects

The normal CSV export adds `mat_event_stores.csv` when the batch contains MATLAB
recordings. The normal Excel export adds a **MAT event stores** sheet. This inventory
lists the source and fingerprint, available recording metadata, store names, array
counts, data shape, and time information. The Data table includes a Source file
column in batches containing MAT so every row can be traced to its recording.
Unavailable behavioral values remain blank and their reasons appear in Metadata.

The **Detailed exports** options include the same store inventory as
`mat_event_stores.csv` or **MAT event stores**, plus the raw array values as
`mat_arrays.csv` or **MAT arrays**. Each row identifies the source, store, field,
one-based linear index, value, and unit. Each field is enumerated separately in
MATLAB column-major order. Onset and offset values use seconds, while the data
field's unit remains unspecified. Nonfinite values are literal text `NaN`, `+Inf`,
and `-Inf`. The inventory records data-array shape so multidimensional data can
be reconstructed from its linear order. Detailed Excel export enforces the worksheet
row limit and directs larger arrays to CSV.

Save a project to retain each recording's path, source hash, manual phase,
treatment, and inclusion settings. Opening a project restores the setup and requires
re-import. **Check sources** and both export formats verify source hashes, with
changed or missing sources requiring re-import. Exports create new folders and do
not overwrite source recordings. See [saved projects](projects.md) and
[Excel export](excel-export.md) for the complete safeguards.

The reader was checked against four local Photon Cruncher recordings, including
fixed-ratio and reversal examples, and with synthetic format tests. These checks
establish software behavior for those examples. They do not establish behavioral
interpretation or scientific validity for other recordings.
