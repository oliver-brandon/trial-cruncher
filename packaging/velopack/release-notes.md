# Trial Cruncher 0.2.0

You can import classic MATLAB v5 recordings saved by TDTbin2mat and review their event stores in the same batch as Med-PC files.

Add a `.mat` file with **Import → Add files…** or **Add folder…**. In **Review → Sessions**, select that row and choose **Inspect recording**. The **MAT events** view lists each event store and its onset, offset, and data arrays. The same inventory is available without opening the desktop window:

```sh
trial-cruncher --inspect-mat "recording.mat"
```

CSV export adds `mat_event_stores.csv`. Detailed CSV export also adds `mat_arrays.csv`, with one row per array value. Excel adds a **MAT event stores** sheet, and detailed Excel adds a **MAT arrays** sheet. Behavioral scores stay blank for these files: a store name is not treated as a choice, reward, or trial. Phase and treatment are still assignments you enter. Details are in `docs/matlab.md`.

MATLAB v7.3 (HDF5) files are not supported. Trial Cruncher rejects that file with a clear error and continues with the rest of the batch.

A readable file still imports when an event store has no onset, offset, or data, or when recording info is not text. Those gaps are kept as warnings in Review, the overview, and the export metadata. A file larger than 500 MB imports with a warning about the memory it needs.

The source checkout is distributed under the MIT license.

For people building or testing Trial Cruncher: SciPy is a required dependency. Routine CI runs the MATLAB tests, and the packaged Windows and macOS apps smoke-test `--inspect-mat`. A build-only run of **Publish stable desktop updates** can recheck the version already on the stable channel without publishing it. GitHub Actions `checkout`, `setup-python`, `setup-dotnet`, and `upload-artifact` were updated.
