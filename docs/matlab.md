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

Import warnings for a readable file are kept with the session. They appear in
**Review → Warnings and checks** (and in the session summary when any are present),
in the overview **Warnings** column, tooltips, and search text, and in export
metadata: the manifest input `warnings`, `sessions.csv` `warnings_json`, the compact
**Metadata** Warnings column, and the Excel **Quality** `warnings_json` field. The
same messages are stored on the recording inventory (`warnings` in the inspect JSON
and in `mat_recording`). The overview quality for a successful MATLAB import stays
**MAT events**. Sessions with import warnings also appear under **Warnings** and
**Needs attention**.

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
