# Trial Cruncher 0.2.0

You can import classic MATLAB v5 recordings saved by TDTbin2mat and review their event stores in the same batch as Med-PC files.

Add a `.mat` file with **Import → Add files…** or **Add folder…**. In **Review → Sessions**, select that row and choose **Inspect recording**. The **MAT events** view lists each event store and its onset, offset, and data arrays. From a Python installation, you can inspect the same inventory in a terminal:

```sh
trial-cruncher --inspect-mat "recording.mat"
```

For a desktop installation, pass the same arguments to the bundled executable: `trial-cruncher-cli.exe` beside the Windows app or `Contents/Resources/bin/trial-cruncher-cli` inside the macOS app bundle.

CSV export adds `mat_event_stores.csv`. Detailed CSV export also adds `mat_arrays.csv`, with one row per array value. Excel adds a **MAT event stores** sheet, and detailed Excel adds a **MAT arrays** sheet. Behavioral scores stay blank for these files: a store name is not treated as a choice, reward, or trial. Phase and treatment are still assignments you enter. Details are in `docs/matlab.md`.

MATLAB v7.3 (HDF5) files are not supported. Trial Cruncher rejects that file with a clear error and continues with the rest of the batch.

A readable file still imports when an event store has no onset, offset, or data, or when recording info is not text. Those gaps are kept as warnings in Review, the overview, and the export metadata. A file larger than 500 MB imports with a warning about the memory it needs.
