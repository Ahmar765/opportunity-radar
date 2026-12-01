# Check mailboxes using the computer running the platform

For a helper that **each visitor can download and connect independently**, follow
[Helper for everyone](HELPER_FOR_EVERYONE.md). It needs no Railway login or shared
secret. The instructions below describe the earlier shared platform-owner worker.

The Railway website sends jobs to a local helper through outbound HTTPS polling.
The helper runs your existing free, self-hosted Reacher binary on the computer,
checks SMTP responses, and posts results back. There is no paid email API, public
PC listener, tunnel, router forwarding, or browser extension. Existing Railway
hosting costs are separate; no hosting plan upgrade is needed by this helper.

## First setup on this Windows computer

Run in your ordinary terminal from `C:\Users\AiBit\Desktop\Excel`:

```bat
.\.venv\Scripts\python.exe deployment\radar\start_mailbox_helper.py --setup
```

The helper first finds the existing Reacher binary and tests outbound TCP port
25 by reading an SMTP greeting and sending QUIT. No message is sent. A failed
preflight stops before pairing or deployment. A successful greeting proves a
connection to one provider, not universal mailbox-verification coverage.

Setup then checks Railway CLI login, prompts for a real sender email and SMTP
EHLO hostname/domain you control, saves a private pairing secret locally, sets
only `MAILBOX_AGENT_SECRET` on Railway, and deploys the bridge. It retains search
settings and Tavily credentials and checks the uploaded source row count after
deployment. The local private config is `.runtime/mailbox-helper.private.json`;
it is excluded from the explicit deployment manifest. Do not share that file.

The computer needs the project files, Python environment, the Reacher binary,
and outbound SMTP access. The binary is found in `integrations/reacher/target`,
`.runtime/reacher`, the existing sibling `Email Verifier` build, or an explicit
`REACHER_BINARY` environment variable. The bundled MIT Reacher source can also
be built using the instructions in `integrations/REACHER.md`.

## Daily use

Double-click `start-mailbox-helper.bat`, or run:

```bat
.\.venv\Scripts\python.exe deployment\radar\start_mailbox_helper.py
```

Keep its terminal open. In the website, complete spreadsheet verification and
an opportunity radar scan with email checks enabled. The helper automatically
processes the current completed scan, once per unique email. The radar status
line reports helper online/offline and its checked/total count. Reloaded results
and radar CSV exports include the saved SMTP result. The helper runs on the
computer where it was started; opening the website on another device does not
automatically install or start a helper there.

Ctrl+C stops the helper and its private Reacher process. The website continues
working while the helper is offline. Jobs abandoned after a crash can be picked
up after their five-minute lease expires. To retry inconclusive results, run a
new radar scan; the new scan creates a fresh set of mailbox jobs. Changed sheets,
verification runs, settings and new radar scans reject old pending results.

## Meaning of a result

- `safe`: Reacher returned all required positive SMTP, syntax, routing and risk
  evidence. Delivery is still not guaranteed.
- `risky`: for example, a catch-all domain. This does not establish that the
  individual inbox exists. Campaign-ready status remains blocked except for an
  explicitly allowed role-account-only exception.
- `invalid`: Reacher reports the address invalid; inspect its retained details.
- `unknown`: timeout, provider blocking, unavailable DNS, or incomplete evidence.
  It is never promoted to safe.

SMTP-safe addresses still require matching spreadsheet/website evidence and no
source conflict before the salon becomes campaign-ready. Raw results are
normalized by the Railway code; the helper cannot just send `campaign_ok=true`.
The helper uses SMTP for all supported provider categories, including Yahoo and
Outlook; it does not use Reacher's optional headless account workflows.

## Diagnostics

```bat
.\.venv\Scripts\python.exe deployment\radar\start_mailbox_helper.py --check-only
.\.venv\Scripts\python.exe deployment\radar\start_mailbox_helper.py --doctor
```

`--check-only` checks local binary availability without network or deployment.
`--doctor` checks SMTP greetings without mailbox probes or deployment. If port
25 fails in your ordinary terminal, this computer/network cannot currently do
direct SMTP inbox checks. SMTP ports 465/587 need a mail-sending account and do
not replace recipient-server port 25 for this method. Use a network that permits
outbound 25, or run the helper on another computer/server with SMTP access.
Mail providers can still block residential IPs or reject poor SMTP identity;
those responses remain inconclusive rather than claiming the inbox is absent.
