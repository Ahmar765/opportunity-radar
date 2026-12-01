# Railway deployment

## Prepared update: Tavily-first fallback and business discovery

The prepared `radar-v1.4-website-app-labels` also combines app scoring into one
category. Any advertised Android/iOS app gives zero app points; neither labelled
on checked website pages earns the combined weight once (default 30). Platform
availability is retained in the result and CSV. Legacy Android/iOS weights are
merged, and fresh radar scans are required after deployment. Store reachability
and external store searches do not control this website-label opportunity rule.

The local source now includes `independent_search.py`, a bounded business discovery
crawler, resumable cross-domain queue and persistent SQLite search index. Search
defaults to Tavily first, switching to the collection only on documented quota
responses. Quota state survives restarts. The dashboard searches collected
pages and links and labels unfetched link targets. The staging manifest includes
the new module; source spreadsheets and local index databases are excluded.

This update has **not been deployed** by the agent. The terminal cannot reach
Railway from this session. To activate it on the existing verifier, run:

```powershell
.venv/Scripts/python.exe deployment/railway/activate_hybrid_search.py
```

The command selects `RADAR_SEARCH_PROVIDER=hybrid`, retains the existing Tavily
key, uploads the prepared code,
checks the live provider and source row count, and enables search. It creates no
additional Railway service or search API subscription. Fresh scans use Tavily
until its quota is exhausted; fallback then builds `/data/search_index.sqlite3`.
The index can also be grown in advance with the independent `explore` CLI.
Use `activate_independent_search.py` to deploy forced local mode instead.
Hosting/storage usage remains on the
existing Railway service. See `OPPORTUNITY_RADAR.md` for local startup, seed
URLs, index refresh, scope, robots handling and evidence limits.

## Current release: basic email checks and separate pages

Deployment `f5abb3a0-3297-4466-87a6-20d6dc931639` introduced
`radar-v1.3-basic-email-pages` on the existing Railway service and persistent
volume. The saved source still contains 49 leads. Separate pages:

- Spreadsheets: `/sources` (upload, select, map and restore columns).
- Website verification: `/verification` and `/` (run, stop/resume, review, download).
- Data quality: `/quality` (before/after scores and measurement scope).
- Opportunity Radar: `/radar` (strict pain-point assessments, emails, filters, export).

Without `REACHER_URL`, email checks now validate format and public DNS mail
routing over HTTPS. MX records or possible implicit address routing produce
`basic_pass`; nonexistent/null-MX domains and unsupported formats are rejected;
lookup failures remain unknown. Inbox existence and deliverability are not
confirmed. Basic passes never qualify for campaign readiness, including when
the role-account exception is selected. CSV includes `checked_business_email`
separately from `verified_business_email`. Unknown and pending results are retained.

No paid verification API, plan upgrade or additional Railway service was added.
The existing Railway hosting usage still applies. The account was Hobby/trial
at deployment; SMTP mailbox verification remains unavailable on that plan.

All 109 unit/API tests and the hosted authentication/restart test passed.
Real Chromium checks passed for all four pages at 320/768/1024/1440 pixels,
navigation, basic-email filters/CSV, readable assessment reasoning and actual
Stop/Resume controls (six unique email requests, no repeats). Live page routes
return 200 and the deployed JavaScript matches the tested source. The fresh
49-lead assessment completed: 39 basic passes, 6 invalid results and 4 without
an email checked. The six invalid results comprise four invalid formats and two
nonexistent domains. Browser assessments completed for 47 leads; two remained
unavailable. Basic passes remain unqualified for campaign readiness. Filtering
to basic passes and deduplicating exported 29 rows with checked email populated
and verified email blank, matching the qualification rules. All 49 website CSV
rows were retained throughout. Machine-readable results:
`deployment/railway/basic-email-pages-live-check.json`.

### Public access requested after rollout

The user requested removal of the login prompt. Public-access release
`561f5e28-5881-478e-8866-751496bd405e` is live and was rolled out after the scan completed.
The verifier Docker image explicitly sets `VERIFIER_PUBLIC_ACCESS=true`; when
enabled the pages, lead data, exports and scan/upload controls are accessible
without credentials. The existing password is retained for reversibility.
Set `VERIFIER_PUBLIC_ACCESS=false` on the Railway verifier service to restore
login. The entry point otherwise defaults to requiring a password. Both private
authentication/restart and explicit public-mode integration tests passed.
The Automation/Signal Desk service and Railway account authentication were not changed.
All four live page routes and the data APIs returned 200 without credentials or
a login challenge. An invalid settings POST returned 400 without changing
settings. All 49 completed lead records, their email statuses and the website
download survived the public-access rollout unchanged.

## Strict audits and automatic third-party booking

The strict rules prepared as `radar-v1.2-strict` are included in the current
release above.

UI, UX and responsiveness findings use explicit rules, repeated measurements,
conservative exclusions and readable explanations of the observation, screen
width and customer impact. The dashboard no longer presents raw JSON or code
as proof. Confirmed third-party booking scores automatically, including embedded
widgets and mixed routes; vendor marketing, help/privacy pages and powered-by
links alone are excluded. Automatic booking findings do not need manual review.
Unstructured manual UI/UX/layout verdicts cannot bypass the new rule checks.

All 97 unit/API tests and real Chromium fixture/UI tests passed, including
manual review validation, icon/referenced-label handling, uncertain backgrounds,
embedded booking, stop/resume and the absence of raw JSON proof in the dashboard.

## Previous release: opportunity radar with stop/resume

Deployment `5b17edf3-3a71-40ab-939d-d5700c3d4876` is live with
`website-corrections-v4.2-radar` / `radar-v1.1-resume`. The update adds app discovery,
booking classification, browser evidence, opportunity scoring, qualified exports,
LinkedIn candidate review and a private self-hosted Reacher adapter. Durable
**Stop scan** and **Resume scan** controls save completed website, opportunity
and email requests. Resume continues pending work, including after a restart.
The completed website CSV is available while radar/email work continues;
current partial radar CSVs are labelled with scan status and a partial flag.
The staging
script includes all radar files and the verifier image installs Playwright and
Chromium. A separate private Reacher service and outbound SMTP connectivity must
be configured for hosted mailbox verification. See
[OPPORTUNITY_RADAR.md](OPPORTUNITY_RADAR.md) for the complete run/deployment steps.
All 81 unit/API tests, hosted authentication/restart checks and browser tests
passed. Browser tests cover the actual stop/resume buttons, early website
download, partial export and six unique email checks with no repeats after
resume. Live assets match the tested source, protected endpoints reject
unauthenticated access, and the saved 49-lead source has been retained.

All 49 radar profiles completed and remained available after the final rollout.
Email deduplication produces 39 records. A minimum score of 25 with deduplication
produced 22 CSV records matching the API preview exactly. The website CSV was
downloadable while the radar was still running, and a partial radar CSV carried
the partial flag on every row. Live stop/resume retained the completed 35 root
website checks before continuing branch/profile work. Authenticated screenshot
evidence returned a valid PNG. The final quality and radar states are complete.
Machine-readable verification: `deployment/railway/radar-live-check.json`.

At that release, cloud mailbox verification remained unavailable at the user's request. The
workspace is Hobby/trial, which blocks outbound SMTP; no plan upgrade, payment
method or extra Reacher service was added. The self-hosted adapter and local
Reacher setup remain available for a future SMTP-enabled endpoint.

The Docker build explicitly installs `libatomic1` and `libstdc++6` before
Playwright's Node driver. Chromium and its browser dependencies are included.
The release records below describe the previous hosted versions.

## Previous release: before and after CSV quality scores

Deployment `1bfaeaa8-3dc9-486c-aa35-66a3182c3b91` (November 19, 2026) adds
`quality-v1` scoring. The verification engine remains
`website-corrections-v4.1-columns`; saved completed checks are reused.

The dashboard shows the baseline immediately on source selection, then the
completed after score, point change, component numerators/denominators, and
counts of fills, suggestions, source-supported fields, affected rows, and fields
needing review. The index weights completeness 50%, formats/consistency 30%,
and evidence coverage 20%. Inapplicable components are omitted with remaining
weights normalized. Only active mapped columns are scored. Baseline evidence
starts at zero; source support can raise the score without changing values.

The after score describes exported values, including automatic blank fills.
Suggested corrections retain nonblank originals and contribute only to the
separate conditional preview. Stale, running, failed, and incomplete results
do not display an after comparison. Completed comparisons survive restart by
reconstruction from the persistent source and saved checks.

All 52 unit tests and the hosted integration test passed. Desktop rendering and
a 390px phone viewport were checked in headless Chrome; there was no horizontal
page overflow. The waiting, running, stale, and error UI states also passed.
Read-only live verification retained the existing 49-row sheet and saved run:

- Before: **71.7 / 100**; after: **78.3 / 100**; change: **+6.6 points**.
- **1** automatic fill, **21** suggested corrections, **241** source-supported
  fields, **14 / 49** rows with fills or suggestions, **206** fields to review.
- Conditional score if suggestions are accepted: **79.2 / 100**.
- Completeness: **774 / 882** before and **775 / 882** after; format validity:
  **361 / 389** both; evidence coverage: **0 / 735** before and **241 / 735** after.
- The updated CSV's automatic fills and adjacent suggestion columns matched
  the score report. No live source upload, mapping, or check results were changed.

Machine-readable results: `deployment/railway/quality-live-check.json`.
Recheck with `python deployment/railway/check_quality.py` (Railway login required;
credentials are captured in memory and never printed).

## Previous release: column controls and Lake Country address

The live verifier runs `website-corrections-v4.1-columns`, deployment
`7682b90c-ff38-4512-b540-ceda80b45b1c` (November 19, 2026).

- **Map column meanings** has a **Delete** button for every active column,
  individual **Restore** buttons, and **Restore all deleted columns**. Removed
  columns are excluded from verification and CSV exports while the original
  upload stays intact. Preferences persist per file, worksheet, and header row.
- Lake Country's roughly 760 KB Wix page was previously truncated at 300 KB,
  before its address footer. The crawler now reads up to a bounded 1.5 MB and
  strips opening-hour clock values before parsing addresses. Equivalent street
  abbreviations do not make the result ambiguous.
- The selected live sheet had a blank Lake Country **Company Address**. After
  checking, it was filled with `1091 E. Summit Avenue` and linked to
  `https://www.lakecountrysalons.com/` in Public source finding and the export.

All 45 unit tests and the hosted integration test passed. The integration test
also verifies a column deletion surviving restart and restoration recovering the
original data and results. Live verification confirmed the new controls/API,
rejected an unknown column without changing data, and rechecked all 49 rows:
21 suggested corrections, one missing address filled. The earlier Phoenix phone
and six Fox & Jane location checks still pass. Final machine-readable results
are in `deployment/railway/corrections-live-check.json`.

## Previous branch-phone release

Version `website-corrections-v4-locations`, deployment
`33a3306d-6b07-4d2d-b0f3-a5257b5728ab`, checks each named branch page separately.
It withholds a repeated phone proposal without location-specific evidence, while
retaining a shared booking number when separate official branch pages confirm
it. The 49-row live check verified distinct numbers for Denver, Toronto,
Somerville, Red Bank, Hoboken, and Colorado Springs; Raleigh's number was not
copied into Cary. All 37 tests and the hosted integration test passed.

## Previous public source finding fix

Version `website-corrections-v3.2`, deployment
`8c204d60-4c50-4d30-8416-1de92957976e`. The **Public source finding** column
uses this run's crawler evidence instead of depending on old saved findings.
The phone parser accepts parenthesized numbers, branch-labelled call links are
matched to the row's city, and generic business call links take priority over
unlabelled staff numbers. Explicit city-matched addresses take priority over
other branches' addresses. Unavailable replacements receive an explanatory note.

After deployment, the selected 49-row sheet was rechecked against 35 websites,
producing 32 suggested corrections. The exact reported **Company Number** cell
containing `4339 E Indian School Rd, Suite 9` now has `(602)522-2050` in both its
correction and `public_finding.observed`, with `https://leidanmitchell.com/` as
the source. The live API response and adjacent CSV correction were verified.
Twenty-nine unit tests and the hosted integration test passed.

## Previous website correction release

Version `website-corrections-v3.1`, deployment
`7d830b71-db30-4841-96e0-5c66a70529af`, introduced the following behavior.
Existing values and website-backed
suggested corrections appear side by side in the dashboard and downloaded CSV.
Each correction retains its evidence URL. Blank fields are still filled when
one clear value is available. Ambiguous alternatives remain unfilled.

Its initial live sheet check covered 49 rows across 35 websites, producing
28 suggested corrections in six adjacent correction columns. Country/state
aliases, equivalent phone formatting, and street-address formatting differences
are treated as matches. Phone-number fragments are excluded from extracted
street addresses. Uploaded source data remains intact on the existing volume.

Twenty-four unit tests and the hosted integration test passed. Live checks
confirmed the deployed version, correction column/filter, website verification,
and CSV export. See `deployment/railway/corrections-live-check.json`.
The refreshed export is `deployment/railway/website-corrected-data.private.csv`;
it is excluded from source packaging and Git tracking.

The user chose Railway instead of enabling Firebase billing.

## Applications

- Spreadsheet Verifier: https://spreadsheet-verifier-production.up.railway.app
- Signal Desk: https://automation-production-f54a28ec.up.railway.app

Signal Desk uses username `admin` and the existing Automation/Signal Desk password.
The verifier's latest release enables public access at the user's request.
The verifier references `Automation.WH_WEB_PASSWORD`; no password is embedded in
the source or this document. Upload your spreadsheet through the verifier UI.
A small `deployment_sample.csv` was uploaded for the live deployment check.

Signal Desk was already successfully deployed from `ahmar400174/Automation`.
Its health endpoint and authenticated dashboard were checked. That existing
deployment and its variables were not changed. Its current service has no
persistent volume; existing Signal Desk state remains ephemeral.

The newly deployed verifier uses a 500 MB persistent volume mounted at `/data`.
Uploads, source selection, references, and SQLite results use that directory.
The app requires login for data access and has a public `/health` endpoint.
Health checks, one replica, and idle sleeping are enabled for the verifier.

## Account and cost

At preflight, the existing account had approximately $4.95 of its $5 trial credit
remaining, 28 trial days remaining, and no payment method attached. No paid
subscription or billing upgrade was added. Trial credit and the subsequent Free
plan's $1 monthly credit are limited; this is not a guarantee of continuous,
permanently free hosting. Signal Desk's Chromium jobs can exceed the Free plan's
512 MB memory limit. Check usage before running large jobs.

Railway's trial terms also state that trial-created volumes are deleted 30 days
after trial credits expire unless the account is upgraded. Download and retain
your original spreadsheets and exported results; restart persistence during the
active deployment does not override the platform's trial retention policy.

Pricing: https://railway.com/pricing
Trial terms: https://docs.railway.com/pricing/free-trial

## Resource identifiers

- Project: `perfect-endurance`, `ec1c2741-9683-4c07-a16c-5dcc12be5daa`
- Production environment: `fb6f46c1-235c-4fe5-8a4e-90406be92f06`
- Verifier service: `d4650741-cd63-40d1-80d3-bea40efa3c7d`
- Signal Desk service: `b3c2f35d-6f86-4a69-9bff-85913115b61c`
- Verifier volume: `2e19ca06-c4b2-4bb0-b50d-e10f2e481311`
- Verifier deployment with persistent storage: `3efcebaa-a45a-4efd-81c0-11e45c43057c`

Dashboard: https://railway.com/project/ec1c2741-9683-4c07-a16c-5dcc12be5daa

## Deployment source and validation

`deployment/railway/prepare_verifier.py` stages an explicit list of application
source files. The image excludes workstation spreadsheets, uploaded data,
SQLite files, and account credentials. Its Dockerfile is
`deployment/railway/Dockerfile.verifier`, with the hosted entry point in
`deployment/railway/verifier_server.py`.

The original verifier still uses its existing local paths unless
`VERIFIER_DATA_DIR` is set. The hosted container sets that variable to `/data`.

Fifteen existing verifier tests passed. The hosted integration test also passed:
health endpoint, rejected unauthenticated data requests, authenticated upload,
verification, updated CSV export, and state retained across a local restart.

Live health, authentication, upload, verification, and CSV export passed. A live
restart also passed: the new server process started with an idle in-memory job
state, while the uploaded sheet and completed results remained downloadable.
`deployment/railway/live-check.json` records all six checks as PASS.

To rebuild the local deployment package:

```powershell
python deployment/railway/prepare_verifier.py
python deployment/railway/test_hosted.py
```

Then upload the staged verifier directory to the existing verifier service using
`railway up` with `--path-as-root`. Use the project, environment, and service IDs
above. This service is deployed from a local upload and has no automatic GitHub
redeploy configured. Firebase files are retained as an unused earlier draft;
do not deploy their unprovisioned Cloud Run rewrites.
