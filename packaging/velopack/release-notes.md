# Trial Cruncher 0.4.0

**Breaking change.** Trial Cruncher now scores PRL sessions only. Med-PC FR, extinction, and progressive-ratio files are no longer imported as sessions, and the **Med-PC session info** panel is gone. MATLAB scoring is a single checkbox: check **Score MATLAB as PRL** before importing a PRL batch. Leave it unchecked for **Events only** review. Older projects that saved a retired MATLAB task open in events-only mode; re-import after you enable PRL scoring.

PRL recordings have an interactive trial timeline. In **Review → Sessions**, hover over a metric for its evidence or click the value to highlight contributing trials. Select a row and choose **Inspect recording** to open **Trials**. Green markers are correct choices, red markers are incorrect, filled markers are rewarded, and hollow markers are unrewarded. The dashed line marks the first run of three consecutive correct choices.

Assign phases and session metadata in bulk. Open **Assign phases…** or **Session metadata…**, then use **Import CSV / paste…** to load a CSV/TSV key or paste rows from Excel or Google Sheets. **Animal analysis…** adds a **Visual comparison plot**, per-table **Sort rules**, and an optional **Animal Comparison** sheet when you check **Include animal analysis** on **Export**.

A day-to-day guide for lab members is in `docs/lab-handoff.md`.
