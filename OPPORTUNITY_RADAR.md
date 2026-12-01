# Opportunity radar

## Shared Tavily settings and usage

Open **Settings** (`/settings`) to save a shared Tavily key. Saving checks the key
through Tavily's read-only `/usage` endpoint, enables Radar search, and selects
Tavily-first search for all visitors. The key is saved in
`STATE_ROOT/search_credentials.json`, on the persistent volume when hosted.
It is never returned by the public APIs, inserted into page HTML, or included in
deployment and helper packages. If `VERIFIER_WEB_PASSWORD` is configured,
changes require that existing owner password. Visitors can still search and
view usage without it. **Use server defaults** removes the settings override
and restores the existing environment configuration.

The usage panel shows API-key, plan and pay-as-you-go usage and limits, plus
included credits remaining within the account plan and API-key limits. Pay-as-you-go usage is shown separately. It refreshes
every 60 seconds while visible, using a shared 60-second server cache.
Unreported limits stay unknown; an explicitly null API-key limit means
unlimited. After changing the key, run a fresh Radar scan.

Click a category under **Where the opportunities are** to show all businesses
with a supported finding in that category. This shortcut clears other filters
and turns off email deduplication so every matching business appears. Additional
filters, pagination and CSV export use the same server category filter.
**Show all categories** clears the category selection.

Deploy these changes without changing service variables:

```powershell
python deployment/railway/deploy_search_settings.py
```

For the hosted website with inbox checks performed on your own computer, see
[Computer mailbox checks](COMPUTER_MAILBOX_CHECKS.md). The authenticated local
helper receives jobs through outbound HTTPS; it does not expose Reacher publicly.

Start the local version with
`start-radar.bat` and open http://127.0.0.1:8770. The launcher uses `.venv` when
present, detects a local Chromium installation, and starts the existing Reacher
binary on localhost when available. Closing the launcher stops that Reacher
process. Existing uploaded spreadsheets and verification results are preserved.

For a new workstation:

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r salon_verifier/requirements-radar.txt
.venv/Scripts/python.exe -m playwright install chromium
```

Build Reacher or set `REACHER_URL` and `REACHER_SECRET` to its private service.
See [integrations/REACHER.md](integrations/REACHER.md). The application works
without optional services. Without Reacher it runs basic email format and
public DNS mail-routing checks over HTTPS. These do not confirm mailbox
existence and never make a contact campaign-ready.

## Workflow

The app has four separate routes with shared persistent data and top navigation:
**Spreadsheets** (`/sources`), **Website verification** (`/verification`, also `/`),
**Data quality** (`/quality`), and **Opportunity Radar** (`/radar`). Navigating
between pages does not stop a running scan or clear results.

1. On **Spreadsheets**, upload/select a sheet and map company name, website, email, phone, city/state,
   country and ZIP/postal code. Owner name enables owner LinkedIn discovery.
2. On **Website verification**, keep **Include opportunity radar and email verification** selected when
   running verification, or run **Scan opportunity radar** after current data
   checks have completed. The combined option includes public website checks.
3. Open **Data quality** for the before/after comparison, and **Opportunity Radar** for scores, assessment coverage, pain-point prevalence and eligibility.
   Expand a lead for evidence, screenshots, app links and LinkedIn candidates.
4. Review uncertain identities or aesthetic judgments using the
   evidence review form. Supply an explanation and public source URL.
5. Set score bounds, coverage, location, email result, pain point and readiness
   filters. **Show golden opportunities** applies the configured qualification
   thresholds. CSV export uses exactly these filters, including email deduping.

Use **Stop scan** to stop scheduling new requests. In-flight requests finish
and are saved before pausing. **Resume scan** reuses completed website, profile,
opportunity and email checkpoints, including after a server restart, and only
checks pending items. A fresh Run/Scan deliberately starts a new assessment.
Changed inputs/settings and expired checkpoints require a fresh scan.

After the website/field phase finishes, **Download updated data CSV** remains
available while email and radar work continues. Completed radar profiles also
appear immediately. Partial radar CSVs include scan status and a partial flag;
pending/unavailable emails are excluded from campaign readiness. The last
checked email is shown. Completed inconclusive attempts remain unknown instead
of being retried indefinitely on every resume.

## Assessment and score

Default weights total 100: combined app availability 30, booking friction 25,
mobile responsiveness 20, visual usability 15, and UX 10. Weights and golden
thresholds are editable. Supported issues add their weight. Supported sampled
passes add assessment coverage but no opportunity points. Unknown, not-found,
review-needed and unsupported claims earn neither points nor coverage. Scores
are not normalized upward when checks are missing. The existing CSV data-quality
score is separate and keeps its original behavior.

Each category's prevalence is `supported issues / assessed businesses`. Unknown
and unconfirmed results have a separate count. A zero-weight category still
appears in prevalence. Golden leads need campaign-ready contacts, a default
score of at least 60, and at least 60% assessment coverage. These thresholds
prioritize review and outreach; they are not conversion probabilities.

App availability is one scored category. If the checked business website lists
an Android app, an iOS app, or both, app points are zero. If neither app is
labelled on checked website pages, award the combined app weight once (30 by
default). An Android-only result explicitly reports iOS not listed, and vice
versa. Unreadable, blocked and failed website checks remain unknown with zero
app points. Store links, download labels, badge-image descriptions and rendered
labels count without a separate store-listing fetch. No external app search is
needed, and a missing website label does not prove global app-store absence.

Old saved Android/iOS weights are merged by addition into the single `apps`
weight. Existing completed snapshots and resumable runs become stale under
`radar-v1.4-website-app-labels`; run fresh checks to apply the rule. Old individual
app reviews cannot override the automatic website-label rule. CSV exports one
app breakdown and `app_availability`, `android_website_status`, and
`ios_website_status` columns. An app badge missing for one platform is reported
but does not create additional app points when another platform is listed.

Booking checks distinguish external links/observed redirects, third-party
widgets embedded on the site, mixed routes, on-site entry points and observed
on-site appointment forms. Confirmed third-party booking earns the configured
booking points automatically, including embedded widgets and mixed on-site /
third-party routes; no manual review is needed. Vendor marketing/privacy/support
links alone do not establish booking usage. An entry link by itself does not
prove an on-site booking journey. The browser
reads a booking landing page but never submits a booking/payment/form.

Browser audits render the supplied page at 320, 390, 768, 1024 and 1440 pixels,
save mobile/desktop screenshots, and measure overflow, sampled text contrast,
small text, broken visible non-lazy images and missing control/field labels.
Each width has two readings. Ordinary content overflow must exceed the 8px
measurement tolerance in both readings; contained tables/maps/carousels do not
automatically fail. Contrast is checked only on reliably measurable backgrounds,
with logos/inactive controls excluded: 4.5:1 ordinary text, 3:1 large text. The
automated visual score requires two affected text blocks or a primary action /
heading, or a visible image with repeated HTTP errors. Small text, small touch
targets, incomplete images, placeholder-only fields and changing measurements
remain review signals and do not earn issue points. A sampled pass needs enough
measurable text/control coverage; missing measurements remain unassessed.

Reports show the observation, screen width, rule, customer impact and confidence
as readable explanations, with checked-page links and screenshots. Raw JSON,
markup and code snippets are not displayed as proof. The CSV score breakdown is
also plain text. The dashboard publishes the rules and distinguishes WCAG
thresholds from the agency's stricter scoring/coverage policy.

The browser does not measure overall aesthetic quality or complete every user
journey. Manual UI/UX/layout findings require a specific rule, screen width,
customer impact, evidence URL and confirmation of a repeated observation. Old
unstructured manual verdicts are not silently carried into strict scoring.
Confirmed third-party booking cannot be cleared through that review flow.
Website blockers,
browser failures or missing dependencies remain unknown. Public URL checks apply
to navigation and subresources; private addresses are blocked.

LinkedIn company and owner are separate. Official business links and explicit
owner evidence can establish a match. Public search candidates show name,
location and domain matching signals. Search rank is never identity proof.
Candidates can be confirmed with the review form and a matching LinkedIn URL.
### Tavily-first search (default)

`RADAR_SEARCH_PROVIDER=hybrid` is now the default. It searches Tavily first using
basic requests. Only documented credit/usage-limit responses (HTTP 432/433)
switch discovery to your own business index. An empty result is still an empty
result; invalid keys, rate limits, network failures and server errors remain
unknown instead of being labelled as exhausted credits.

Quota state is saved beside the index using a key fingerprint, never the API key
itself. Subsequent requests and restarts avoid repeatedly probing an exhausted
key. Tavily is tried again at the beginning of the next UTC month, or when the
configured key changes. If the provider still reports a quota limit on the first
day, it retries at most hourly that day to accommodate a later reset time.
If no key is configured, the collection is used and the
dashboard says why. The dashboard shows the configured policy, active provider,
fallback reason and next retry time. Results retain their actual search provider.

On the first fallback in each scan, the independent crawler continues its saved
business discovery queue, starting from company websites, with at most 200 page
attempts (scaled to sheet size). It follows public links across business sites
and directories, within depth, per-host and frontier limits. No fallback crawl
is needed while Tavily searches succeed. Tavily-discovered result URLs can seed
future independent crawling; the crawler must still fetch permitted public pages
itself and never treats a search snippet as a fetched page.

Keep Tavily on its free Researcher plan with pay-as-you-go disabled if you want
search to stop at the free allowance. This app responds to Tavily's reported
limit; it does not change your Tavily billing settings or independently know all
usage from other applications. See the provider's billing documentation:
https://help.tavily.com/articles/8298987937-billing-credits-usage-limits

To deploy this policy using the already-configured Railway Tavily key:

```powershell
.venv/Scripts/python.exe deployment/railway/activate_hybrid_search.py
```

### Independent search

Set `RADAR_SEARCH_PROVIDER=local` to use only your own crawler and SQLite full-text
index, with no search provider or API key. Existing Tavily/Brave keys are ignored in this mode.
Run `start-independent-search.bat`, open `/radar`, enable **Search for app and
LinkedIn candidates**, and run a scan after website verification. The scan
collects up to eight pages per supplied business website, to depth two, preferring
about/team/contact/location links. It follows only that website's host, checks
robots.txt, observes noindex/nofollow, rejects private addresses and external
redirects, bounds reads/requests, and waits at least one second between page requests
to a host. Robots failures are treated as blocked, not permission to crawl.

Pages and outgoing links persist in `search_index.sqlite3` in the existing data
directory (`/data` on Railway). A completed site crawl is reused for the configured
freshness period. Stop/resume retains completed sites and indexed pages; a site
interrupted partway through may be revisited. Failed page requests are retried
on the next scan. Business details are not invented: indexed documents come from
retrieved public pages and links observed on those pages.

The **Search collected pages and links** panel on `/radar` searches that database
and shows each source URL, collection time, and whether the destination was
actually fetched or merely observed as a link. Queries support words, quoted
names and `site:linkedin.com/company/` or `site:linkedin.com/in/` filters. Search
results are candidates; the existing explicit website-link and owner-evidence
rules still control confirmation. A missing result means no match in this bounded
collection, never proof that a profile/app does not exist. Blocked websites,
JavaScript-only content and profiles never linked by collected pages reduce
coverage. This does not maintain an index of the whole web.

Command-line tools (from the workspace root):

```powershell
.venv/Scripts/python.exe -m salon_verifier.independent_search crawl --sheet
.venv/Scripts/python.exe -m salon_verifier.independent_search crawl https://example.com --refresh
.venv/Scripts/python.exe -m salon_verifier.independent_search query 'site:linkedin.com/company/ "Business Name"'
.venv/Scripts/python.exe -m salon_verifier.independent_search status
```

To grow the wider business/owner index independently of any scan:

```powershell
.venv/Scripts/python.exe -m salon_verifier.independent_search explore --sheet --max-pages 100
.venv/Scripts/python.exe -m salon_verifier.independent_search explore https://directory.example --max-depth 3
.venv/Scripts/python.exe -m salon_verifier.independent_search explore --max-pages 100
```

Use real public business/directory URLs instead of the example. Each batch
resumes the persistent frontier; completed pages are not restarted. Defaults are
100 attempts, depth two, eight attempts per host per batch, and at most 5,000
frontier URLs. The CLI allows bounded increases. Disallowed/expired sources are
revisited after the freshness period; temporary failures may retry after one
minute. Stop retains the completed pages and pending queue. Search services,
dynamic queries, assets and action paths are excluded from discovery. Broader
coverage requires useful seeds and repeated batches: this is a small growing
business index, not a Tavily-sized prebuilt index of the web.

`GET /api/radar/search?q=...` exposes read-only collection search through the
same verifier access rules. Query results exclude evidence older than the
configured freshness period. The CLI uses seven days by default.

For the existing Railway verifier, run
`.venv/Scripts/python.exe deployment/railway/activate_independent_search.py`
from a normal terminal with network access. This deploys only the staged source,
sets `RADAR_SEARCH_PROVIDER=local`, checks the provider and source row count, and
enables search. It does not provision another service or use a paid search API;
the existing Railway hosting/storage usage still applies. Live crawling and
coverage must be checked after deployment.

### Optional external discovery

Set `RADAR_SEARCH_PROVIDER=tavily`, `brave` or `bing` explicitly to use only that
external provider, without quota fallback. `auto` uses the legacy key-based
selection. Only `hybrid` provides Tavily-to-local quota fallback; local mode never
falls back to a search API.

For a free monthly search allowance, create a Tavily Researcher account at
https://app.tavily.com and configure `TAVILY_API_KEY` on the server. Tavily's
published free plan includes 1,000 credits per month without a credit card
(https://www.tavily.com/pricing); basic searches use one credit each. The adapter
explicitly uses basic search with automatic parameter selection disabled.
Stay on the free plan with pay-as-you-go disabled: requests stop when the
allowance is exhausted. A scan may make up to two searches per row (company
LinkedIn and owner LinkedIn); official links and missing owner
names can reduce this. Search results still need identity review.

For Railway, deploy the updated source, set `RADAR_SEARCH_PROVIDER=tavily` and
`TAVILY_API_KEY` in the verifier service variables, and redeploy. For local
PowerShell, set `$env:RADAR_SEARCH_PROVIDER = "tavily"` and
`$env:TAVILY_API_KEY = "your_key_here"`, then run `./start-radar.ps1` in the same
terminal. On `/radar`, enable **Search for app and LinkedIn candidates**, save
settings and select **Scan opportunity radar** for a fresh scan. The status
line should display **Search: Tavily (basic search)**. Owner discovery requires
an owner name. Keep the API key server-side; never put it in uploaded sheets.

In explicit `auto` mode, provider selection prefers Tavily when `TAVILY_API_KEY` is configured, then
Brave when `BRAVE_SEARCH_API_KEY` is configured, then best-effort Bing RSS
without credentials. API failures do not silently switch to another provider.
Blocked,
empty or unavailable discovery is represented honestly, with manual review as
the fallback. No LinkedIn login or automated profile scraping is used.

## Contact qualification

Campaign readiness requires all four fields:

- Business email: source-supported business association plus a matching complete
  Reacher response with acceptable delivery flags. Conflicting originals remain
  in review even if a proposed alternative exists.
- Phone: plausible format plus branch/reference/website evidence, with no
  unresolved discrepancy. This is not a live call or line-reachability test.
- Website: source/reachability evidence with no unresolved discrepancy.
- ZIP/postal code: country-appropriate format plus source evidence and no
  unresolved discrepancy. US ZIPs support five digits and ZIP+4.

Without a configured Reacher service, the email step checks supported address
format and public DNS via Cloudflare, with Google DNS as an availability fallback.
Only the domain is sent to these resolvers. A valid MX route, or possible implicit
A/AAAA route when MX is absent, produces **basic_pass**. A nonexistent domain,
explicit null MX, missing routing or malformed supported address produces
**invalid**. Lookup failures and inconsistent responses remain **unknown**.
Basic checks never test the mailbox, catch-all, disposable status or SMTP
deliverability, and never promote contacts to campaign-ready. No verification
API subscription or new Railway service is used; existing hosting usage remains.

When configured, Reacher runs on a separate localhost/private service, checks unique business
emails once per run and receives no full spreadsheet. Raw syntax/MX/SMTP/misc
details are retained. `safe`, `risky`, `basic_pass`, `invalid`, `unknown`, `not_configured` and
`not_checked` remain distinct. Catch-all/disposable/full-inbox risks are excluded
from campaign readiness. Role-only risks such as info@ can be allowed explicitly
when every required delivery flag passes. Outbound SMTP restrictions and IP
reputation can still prevent verification. Even a safe result is not a delivery
guarantee. Keep `REACHER_SECRET` and search credentials server-side.

## Persistence and exports

Radar settings, lead snapshots and manual reviews are stored in the existing
SQLite database using separate tables. Source data is not rewritten. Results
bind to the exact source/mapping/column selection, reference, verification run,
radar version and provider settings. Changes, failures and expired results block
radar export. Current partial checkpoints can be exported while running, paused
or interrupted and are labelled explicitly. Freshness defaults to seven days and is configurable.
Manual reviews apply only to their exact source and expire with that period.

The CSV includes active original columns, effective contact fields, verified
email, checked business email (also populated for basic checks), verification
status/reason, score, coverage, qualification reasons,
LinkedIn results, individual category states/points/reasons/sources and checked
time. Nonblank originals and suggested corrections keep their existing separate
review workflow. System header collisions are suffixed. Formula-like values are
escaped so crawled/uploaded text is not executed by spreadsheet software. Email
deduplication keeps the highest-scoring/highest-coverage lead per address in both
preview and export; disable it to retain individual branches.

Rendered evidence is under the application's `radar_evidence/` state directory
and is served through the authenticated hosted handler. Only generated image
identifiers are accepted by the screenshot endpoint. Include this directory
when backing up state. Old screenshots currently remain on disk; monitor volume
space and archive obsolete scans as part of routine maintenance.

## Deployment preparation

```powershell
python deployment/railway/prepare_verifier.py
python deployment/railway/test_hosted.py
```

The staged verifier includes all radar source and installs pinned Playwright
plus Chromium during its Docker build. No uploads, credentials, runtime binaries,
test fixtures or workstation state are packaged. The existing hosted login also
protects radar results, exports, reviews and screenshots.

For a container installation, supply `VERIFIER_WEB_PASSWORD` and
`REACHER_SECRET` in the environment and run
`docker compose -f deployment/radar/compose.yaml up --build`. This builds Reacher
from the pinned clone, keeps it private, and gives the verifier a persistent
volume. Configure `REACHER_HELLO_NAME` and `REACHER_FROM_EMAIL` for the host's mail
identity. A production host needs outbound port 25 and enough memory for browser
audits; run mailbox reachability checks after selecting that host. For Railway,
deploy Reacher as a separate private service and set `REACHER_URL`/`REACHER_SECRET`
on the verifier. The live deployment status is recorded in `RAILWAY_DEPLOYMENT.md`.
Cloud mailbox verification is intentionally unavailable on the current Hobby/trial
setup, as requested. Railway blocks SMTP on that plan; connect an external
SMTP-enabled Reacher service when ready.

## Verification

```powershell
python -m unittest discover -s salon_verifier -p 'test_*.py'
.venv/Scripts/python.exe deployment/radar/check_reacher.py
.venv/Scripts/python.exe deployment/radar/verify_browser.py
```

`RADAR_CHROMIUM_PATH` can select an existing Chromium executable for local QA.
The browser checks use deterministic fixture businesses, exercise actual page
audits, responsive layouts, filtered download and evidence review, and write
artifacts to `build/radar-qa/`. The Reacher smoke test starts the real existing
local binary and checks authentication plus the adapter contract with a reserved
`.invalid` domain; it does not prove live mailbox deliverability. Unit/API tests
exercise classification, conservative scoring, role/catch-all handling, source
association, deduplication, reviews, stale/expired results and persistence.
