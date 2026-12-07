# Architecture

Opportunity Radar is a Python HTTP application with a browser interface and SQLite persistence. The core application runs with the standard library; browser audits use optional Playwright. The historical package is named `salon_verifier`.

## Module boundaries

| Module | Responsibility |
| --- | --- |
| `app.py` | Local HTTP routes, spreadsheet selection, verification orchestration, persistence, and exports. |
| `source_reader.py` | CSV and Office Open XML workbook parsing, headers, and sheet discovery. |
| `address_reader.py` | Street-address extraction and normalization. |
| `quality_scoring.py` | Completeness, format consistency, evidence coverage, and correction previews. |
| `radar_core.py` | Opportunity dimensions, booking classification, scoring, settings, and qualification rules. |
| `radar_service.py` | Radar API, scan orchestration, snapshots, filters, and exports. |
| `radar_providers.py` | Search, email verification, and DNS provider adapters. |
| `independent_search.py` | Persistent business-page index and bounded crawl queue. |
| `radar_browser.py` | Chromium measurements, screenshots, and navigation guards. |
| `audit_rules.py` | Evidence requirements and assessment policy. |
| `scan_control.py` | Scan cancellation, checkpoints, and resumption. |
| `search_settings.py` | Shared provider settings, key storage, and usage checks. |
| `mailbox_bridge.py` / `mailbox_personal.py` | Worker jobs and browser-specific helper pairing. |
| `web_pages.py`, HTML, CSS, and JS | Shared page structure and dashboard interactions. |

## Request and data flow

1. Select or upload a file, choose a worksheet, and map its column meanings.
2. Parse the data without modifying the original file.
3. Run local checks and optional public website checks. Record sources alongside findings.
4. Add browser observations, discovery results, and email checks when configured.
5. Persist checkpoints and snapshots. Derive quality reports and opportunity scores separately.
6. Review suggested corrections and export data with the active filters.

## State

Without `VERIFIER_DATA_DIR`, the app discovers spreadsheets in the repository root and stores application state beside the package. With `VERIFIER_DATA_DIR`, state and uploaded files use that existing directory. Select a private, writable directory for deployments.

State includes SQLite databases, uploaded spreadsheets, selection/mapping settings, search credentials, crawl progress, screenshots, and scan results. These are generated at runtime and excluded from Git. The repository includes only fictional example data.

## Execution modes

- **Local:** `python salon_verifier/app.py` binds to `127.0.0.1`.
- **Hosted:** `deployment/railway/verifier_server.py` loads a staged `source/` package and supports persistent state, a health route, and optional owner authentication.
- **Mailbox helper:** a local process communicates through outbound HTTPS with a hosted instance and uses a private Reacher backend for mailbox checks.

Each browser session receives its own isolated workspace (`verifier.sqlite3`, uploads, selection/mapping settings, reference CSV, scan checkpoints, independent search index, radar evidence, and mailbox helper pairing) via an `HttpOnly` session cookie. Shared search API credentials in `search_credentials.json` remain server-wide.

## Integration source

`integrations/reacher/` is vendored from a pinned upstream revision. Its upstream license remains attached, and the Windows compatibility change is documented in `integrations/REACHER.md`. Rust build outputs and nested Git metadata are not part of this repository.
