<div align="center">

# Opportunity Radar

### Turn business spreadsheets into evidence-backed opportunities.

Verify contact data, inspect business websites, and prioritize opportunities from one local dashboard.

[![CI](https://github.com/Ahmar765/opportunity-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/Ahmar765/opportunity-radar/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Storage](https://img.shields.io/badge/Storage-SQLite-003B57?logo=sqlite&logoColor=white)
![Browser audits](https://img.shields.io/badge/Browser_audits-Playwright-2EAD33?logo=playwright&logoColor=white)

[Get started](#quick-start) · [Features](#what-you-can-do) · [Documentation](#documentation) · [Contribute](CONTRIBUTING.md)

</div>

---

Opportunity Radar brings spreadsheet verification, website evidence, data-quality reporting, and business opportunity scoring into a single Python application. Original spreadsheets stay intact. Suggested corrections appear beside the original values with source links so you can review the evidence before using them.

The core dashboard uses Python's standard library. Chromium, search providers, and a self-hosted Reacher backend add optional capabilities.

## What you can do

| Capability | What it gives you |
| --- | --- |
| **Spreadsheet intake** | CSV, XLSX, and XLSM uploads; sheet selection; header detection; and column mapping. |
| **Website verification** | Source-linked checks for business contact information, location-aware phone and address suggestions, and blank fills. |
| **Data-quality reporting** | Before/after completeness, format consistency, and evidence coverage, with a separate preview for suggested corrections. |
| **Opportunity scoring** | Weighted findings for app availability, booking friction, mobile responsiveness, visual usability, and UX. |
| **Browser evidence** | Optional Playwright audits across five viewport widths, with screenshots and measurable observations. |
| **Business discovery** | Tavily-first search with a persistent, bounded business-page index as the fallback. |
| **Email checks** | Basic format/domain checks by default; optional self-hosted mailbox verification and a paired local helper. |
| **Resumable scans** | Stop and resume work using persisted checkpoints, including after restarting the server. |
| **Filtered exports** | Reviewable corrections and campaign CSVs that follow the dashboard's active filters. |

## Quick start

Requires **Python 3.10 or newer** and Git. Run from the repository root:

```bash
git clone https://github.com/Ahmar765/opportunity-radar.git
cd opportunity-radar
python salon_verifier/app.py
```

Open **http://127.0.0.1:8770**. No package installation or API key is required for the core dashboard. If the port is busy, add `--port 8771`.

1. Open **Spreadsheets** and upload a CSV, XLSX, or XLSM file. Try [the fictional example](examples/businesses.csv) to explore column mapping and offline checks.
2. Map the company, website, email, phone, and location columns.
3. Run website verification, then inspect the **Data quality** and **Opportunity Radar** pages.
4. Review evidence and suggested corrections, apply filters, and export the results.

The example uses reserved `.example` domains. It deliberately has no real businesses or working websites; online verification requires your own data.

### Enable browser audits

Create an isolated environment and install the optional browser dependency:

```bash
python -m venv .venv
```

Activate it on **Windows PowerShell**:

```powershell
.venv\Scripts\Activate.ps1
```

Or on **macOS / Linux**:

```bash
source .venv/bin/activate
```

Then install Chromium and start the dashboard:

```bash
python -m pip install -r salon_verifier/requirements-radar.txt
python -m playwright install chromium
python salon_verifier/app.py
```

On Linux, browser system libraries may also be needed: `python -m playwright install --with-deps chromium`.

On Windows, [start-radar.bat](start-radar.bat) also detects the local virtual environment and a Reacher binary when available.

### Configure optional services

Use **Settings** in the dashboard to configure Tavily, or set environment variables before starting. [.env.example](.env.example) documents the supported options; the application does **not** automatically load `.env` files.

| Variable | Purpose |
| --- | --- |
| `VERIFIER_DATA_DIR` | Existing private directory for persistent application state and uploads. |
| `RADAR_SEARCH_PROVIDER` | Search policy; defaults to `hybrid`. |
| `TAVILY_API_KEY` | Optional Tavily search key. |
| `BRAVE_SEARCH_API_KEY` | Optional Brave search key. |
| `REACHER_URL` / `REACHER_SECRET` | Private self-hosted mailbox verification endpoint and secret. |
| `RADAR_CHROMIUM_PATH` | Optional custom Chromium executable. |
| `VERIFIER_WEB_PASSWORD` | Owner password for hosted deployments. |

See [the full configuration and scoring guide](OPPORTUNITY_RADAR.md) and [Reacher setup](integrations/REACHER.md).

## How it fits together

```mermaid
flowchart LR
    A[CSV / Excel] --> B[Column mapping]
    B --> C[Website verification]
    C --> D[Data-quality report]
    C --> E[Opportunity Radar]
    F[Search providers] --> E
    G[Optional Chromium audits] --> E
    H[Optional Reacher mailbox checks] --> E
    D --> I[Review and CSV export]
    E --> I
    C <--> J[(Local SQLite state)]
    E <--> J
```

See [the architecture guide](docs/ARCHITECTURE.md) for module boundaries and data flow.

## Understanding the results

- **Opportunity score and assessment coverage are separate.** Unknown or blocked checks add no opportunity points and no coverage.
- **Default weights total 100:** app availability 30, booking friction 25, mobile responsiveness 20, visual usability 15, and UX 10.
- **No app label on a checked website is a limited observation.** It does not establish that an app is absent from every app store.
- **Basic email checks do not confirm mailbox existence.** SMTP timeouts and catch-all responses can remain unknown or risky.
- **Data quality measures the available checks and evidence.** A higher score is not proof that every value is current or correct.
- **The independent index searches collected pages and links.** It is a bounded collection, not a whole-web search engine.

Detailed qualification rules and assessment limits live in [OPPORTUNITY_RADAR.md](OPPORTUNITY_RADAR.md).

## Development

The existing automated suite uses `unittest`:

```bash
python -m unittest discover -s salon_verifier -t . -p "test_*.py"
```

Tests cover spreadsheet parsing, website corrections, scoring, search fallback, exports, scan resumption, API behavior, and mailbox-helper flows. Some API tests start temporary loopback HTTP servers. The separate upload smoke script and browser/deployment scripts require their documented running services.

GitHub Actions runs the suite on Python 3.10 and 3.12 and checks JavaScript syntax. [CONTRIBUTING.md](CONTRIBUTING.md) explains the workflow.

## Repository map

```text
salon_verifier/        Python application, web UI, and automated tests
deployment/radar/     Local mailbox helper, packaging, and browser checks
deployment/railway/   Hosted server and deployment tooling
integrations/reacher/ Pinned third-party Reacher source and upstream license
docs/                 Architecture and onboarding notes
examples/             Fictional starter data
.github/              CI, issue forms, and pull request template
```

`salon_verifier` is the historical package name; the dashboard supports general business datasets.

## Documentation

| Guide | Contents |
| --- | --- |
| [Application manual](salon_verifier/README.md) | Mapping, verification statuses, corrections, exports, and quality scores. |
| [Opportunity Radar](OPPORTUNITY_RADAR.md) | Search, scoring, assessment evidence, filters, and scan lifecycle. |
| [Architecture](docs/ARCHITECTURE.md) | Application modules, state, and integration boundaries. |
| [Deployment](docs/DEPLOYMENT.md) | Local versus hosted execution and packaging prerequisites. |
| [Computer mailbox checks](COMPUTER_MAILBOX_CHECKS.md) | Outbound local helper and hosted pairing. |
| [Helper distribution](HELPER_FOR_EVERYONE.md) | Portable helper usage and build details. |
| [Reacher integration](integrations/REACHER.md) | Pinned backend, build instructions, and SMTP limitations. |
| [Security policy](SECURITY.md) | Sensitive data handling and private vulnerability reporting. |

## Ownership and third-party notices

Maintained by [Ahmar765](https://github.com/Ahmar765).

The bundled Reacher source retains its [upstream MIT license](integrations/reacher/LICENSE.md). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for provenance. No license is granted for the original application code unless the owner adds one.
