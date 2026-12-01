# Spreadsheet Verifier

The local version includes the **Opportunity radar** for app discovery, booking
classification, mobile/UI/UX evidence, separate sales-opportunity scores,
LinkedIn discovery, self-hosted Reacher checks and filtered campaign CSVs.
Android and iOS count as one app category: either listed on the website earns
zero app points; neither listed earns the app weight once. Android-only and
iOS-only results are reported explicitly. Failed website checks remain unscored.
Discovery defaults to Tavily first, with an independent business crawler/index
when its credits are exhausted. The quota decision survives restarts, and the
dashboard shows the active provider. An independent index can grow across public
business sites and directories with a persistent crawl queue. To force collection
search only, start with `start-independent-search.bat` and
use **Search collected pages and links** on Opportunity Radar. Only collected
pages/links are searchable; the system does not search the whole web. Existing
Search policy can be explicitly selected using `RADAR_SEARCH_PROVIDER`.
Setup, assessment limits,
qualification rules and deployment preparation are documented in
[OPPORTUNITY_RADAR.md](../OPPORTUNITY_RADAR.md). Run checks again after this
engine update; old results remain stored but are stale until refreshed.

A local dashboard for checking data in different CSV and Excel workbooks. It never changes the selected source file. Results are stored in `verifier.sqlite3` beside the app.

## Start

From `C:\Users\AiBit\Desktop\Excel`:

```powershell
python salon_verifier/app.py
```

Open `http://127.0.0.1:8770`. Python 3.10 or newer is needed; no package installation is required. If that port is occupied, run `python salon_verifier/app.py --port 8771` and open the matching URL.

## Choose data

- Select any `.csv`, `.xlsx`, or `.xlsm` file in the parent folder, or upload one through the dashboard. Legacy `.xls` files need conversion to `.xlsx` first.
- For Excel, choose a worksheet. The dashboard initially selects the first sheet. Set **Header row** to `0` for automatic detection, enter the row number containing column names, or use `-1` when there are no column names.
- Duplicate column names are retained with suffixes such as `(2)`.
- Formula cells use the value cached in the workbook. If a workbook has not been recalculated and saved in Excel, some formula cells may appear empty; open and save it in Excel before checking those values.
- Open **Map column meanings** to assign a role to headers the app does not recognize. Only mapped fields receive field-specific checks. Unmapped columns remain visible and are labelled as unverified by public sources.
- Use **Delete** beside any column under **Map column meanings** to remove it
  from the selected sheet's checks and downloaded data. Use its **Restore**
  button or **Restore all deleted columns** to bring it back. These choices
  persist separately for each file, worksheet, and header-row selection. The
  original uploaded file is retained. Run checks again after changing columns;
  if all columns are deleted, restore at least one before running checks.
- Selecting a different file, sheet, header row, or mapping makes old results stale. Run checks again before exporting.

## Checks

**Run available checks** checks missing values, obvious format errors, and cross-field consistency. **Check websites, fill blanks, and suggest corrections** is selected by default. It crawls the supplied company website and up to three relevant linked contact, location, team, or booking pages on the same host. It fills missing details and records a correction beside an existing value when the website supplies one clear alternative, with the exact source page. Owner details require an explicit owner or founder identification. Ambiguous or unfound alternatives remain blank. Website checking can take time, and some sites block requests or require JavaScript.

The site check uses the company website column selected under **Map column meanings**. It does not search the whole web, log in to LinkedIn, or treat a missing website mention as proof that a value is false. Owner details and negative claims may remain unconfirmed. Internal call notes, status, response, and action items require a separate call log or human confirmation. Entry dates require the original entry log or file history to confirm when a row was added.

The review table displays **Original value** and **Website correction** side by side. Choose **Website corrections** in the filter to see affected profiles. A website discrepancy is a suggested correction for review; the source spreadsheet itself is never edited. Equivalent phone formatting, email case, common street abbreviations, and country/state labels do not create corrections. A website omitting a suite or adding locality information alone is not evidence that an existing street address is wrong.

**Public source finding** also shows the current crawl's observed correction and
its source link. It is populated for current uploads, independently of the old
saved `public_findings.json`. Where no verified replacement is available, the
column explains that explicitly. Branch-labelled phone links such as **Call
Phoenix** are matched to the row's city, and a main business call link takes
priority over unlabelled staff numbers. Parenthesized phone numbers are accepted.

For businesses with multiple locations, the crawler follows the official link
for the named branch and checks that page separately. Its phone and address are
not borrowed from the homepage or another branch's metadata. If the named branch
cannot be confirmed, website-wide phone proposals are withheld and flagged for
review. Repeated phone proposals also require location-specific evidence. A
shared booking number is retained when each branch's own page publishes it, with
an explanation in the result; repeated values are not automatically made unique.

Large website-builder pages are read up to a bounded 1.5 MB so ordinary contact
footers are not cut off after large inline styles. Opening-hour clock values are
excluded before street-address extraction, and equivalent `Avenue`/`Ave`
renderings are treated as one candidate rather than an ambiguous pair.

Use **Download results CSV** for one result per source cell, including `original_value`, `corrected_value`, status, reason, and evidence. Results from an older source cannot be exported for a newly selected source.

Use **Download updated data CSV** for one row per source record. Original columns keep their relative order and existing nonblank values remain visible. For every field with a mismatch, a `<field> (website correction)` column is inserted immediately beside the original field. Rows without a correction leave that adjacent cell blank. Header-name collisions receive a numeric suffix. Clear missing values are filled as before. The same five verification columns follow the data: `system_verification_status`, `system_verification_flags`, `system_verification_checks`, `system_verification_evidence`, and `system_verified_at`.

Run checks again after this update or after changing the source, reference, or mapping. The database upgrades automatically, and results produced by the previous check version are marked stale until recomputed.

| Status | Meaning |
| --- | --- |
| `reference_match` / `reference_conflict` | Agrees / disagrees with a uniquely matched independent reference row. |
| `public_mention` | Value appears on a crawled website page; may still be stale. |
| `website_filled` | A missing value was filled from one clear value on the company website. |
| `website_corrected` | The website supplies a different value; the suggested correction is shown beside the original with a source link. |
| `structured_match` / `needs_review` | Structured business data agrees / differs or a booking claim needs review. |
| `reachable` / `fetch_failed` | Website returned readable text / website request failed. |
| `consistent` / `conflict` | Cross-field value agrees / disagrees. |
| `format_valid` / `invalid` | Syntax looks plausible / fails a syntax check. |
| `present` / `missing` | Value is supplied / not supplied. |
| `internal_unverified` | Internal or unmapped field; no public confirmation. |

The old `public_findings.json` applies only to the earlier salon profiles CSV and is hidden for every other selected source.

## Before and after quality scores

The dashboard displays a baseline as soon as a spreadsheet is selected, then a
comparison after a completed run. The 0–100 index weights completeness at 50%,
valid formats and cross-field consistency at 30%, and source evidence coverage
at 20%. Components with no applicable checks are omitted and remaining weights
are normalized. Only active mapped columns count; internal, unmapped, and deleted
columns do not affect the score. The component table shows the actual numerator
and denominator. Format validity applies to populated fields with a supported
rule; missing values reduce completeness.

The baseline uses the original uploaded values, with zero evidence coverage.
The after score includes automatic blank fills and source checks from the saved
run. It describes the values in the updated CSV, preserving nonblank originals.
Suggested corrections are scored separately in an **if accepted** preview. The
impact summary counts automatic fills, suggestions, source-supported fields,
affected rows, and fields needing review. Source evidence is not proof of
accuracy or freshness; evidence checks can increase the score without changing
any values. An offline run may produce no score gain.

Changing the source, reference, or column settings hides the old comparison
until checks finish again. Running, failed, and incomplete runs never display a
completed after score. Completed comparisons are reconstructed from persisted
source data and check results after a restart.

## Data and privacy

The server binds only to `127.0.0.1`. Uploaded spreadsheets are copied to `salon_verifier/uploads/`. The dashboard sends only supplied company website requests when public checking is enabled. It does not submit full spreadsheets to an external API.
