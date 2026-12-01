# Firebase deployment status

The user subsequently selected Railway to avoid linking a Google Cloud billing
account. Firebase deployment is no longer the active route. See
`RAILWAY_DEPLOYMENT.md` for the Railway URLs and current deployment status.

## Current status: billing disabled (November 18, 2026)

Firebase credential and network access now work through command approval.
The account `ahmar400174@gmail.com` successfully listed Hosting sites in
`excel-automation-a35ca`. No further Firebase login is needed.

The authenticated Cloud Billing API reports `billingEnabled: false`.
Cloud Run, Cloud Build, and Compute Engine are absent from the enabled API list.
No billing account has been linked and no paid services have been provisioned.

Enable Blaze and link a billing account in the project's Firebase console:
https://console.firebase.google.com/project/excel-automation-a35ca/usage/details

**Neither app is deployed. No live site has been changed.**

The local `.firebaserc` and `firebase.json` now define two separate Hosting
targets. The verifier uses the existing site `excel-automation-a35ca`; Signal Desk
uses the proposed additional site `excel-automation-a35ca-signal`. Rewrites name
Cloud Run endpoints `spreadsheet-verifier` and `signal-desk` in `us-central1`.
The second site and both endpoints have not yet been created. Do not publish
these rewrites until their backends pass health and application checks.

The intentionally empty `deployment/public/` staging directory keeps uploaded
spreadsheets, SQLite databases, and application source outside the public root.
`deployment/preflight-result.json` records non-secret check results.
`deployment/check-cloud.cjs` repeats authenticated billing/API checks using an
installed Firebase CLI package directory passed as its argument; it never prints
tokens or saved credentials.

After billing is enabled, configure durable storage and background execution for
both Python backends before publishing. The filesystem constraints below still
apply; Cloud Run endpoints can route Hosting traffic to durable workers/servers.

## Historical investigation (access restriction now resolved)

Requested project: `excel-automation-a35ca`.

Deploy both applications using this project's Google Cloud account:

| Application | Source | Runtime |
| --- | --- | --- |
| Spreadsheet Verifier | `salon_verifier/` | Python standard-library HTTP server, SQLite, uploaded spreadsheets |
| Signal Desk | `.repo-sync/Automation-main/` | Flask, Waitress, Chromium, optional Tor, background verification jobs |

**Status: not deployed. No cloud resources or live sites were changed.**

## Access blocking deployment

The user's PowerShell successfully listed `excel-automation-a35ca` under
`ahmar400174@gmail.com`, confirming that account has project access. Repeating
Firebase login is unnecessary.

The agent's cached Firebase CLI is version 15.34.2. After the user confirmed
project access, an agent-side `projects:list --account ahmar400174@gmail.com`
still failed before contacting Firebase: opening
`C:\Users\AiBit\.config\configstore\firebase-tools.json` returns `EPERM`.
This is a local session access restriction, not evidence of a Firebase account
or project authorization failure.

A separate workspace-local sign-in was attempted without
accessing those credentials, but the network request to
`https://auth.firebase.tools/attest` failed. No new authentication was completed.

Resume from a terminal/session with access to the signed-in Firebase account and
Google Cloud APIs. Account and project diagnostic commands, if needed:

```powershell
npx.cmd firebase-tools login
npx.cmd firebase-tools login:list
npx.cmd firebase-tools projects:list
```

Codex permission documentation: https://learn.chatgpt.com/docs/permissions

The supplied Firebase web SDK configuration identifies the project; it does not
authenticate deployment commands.

## Backend requirements to resolve before publishing

Firebase Hosting serves static assets and can route dynamic requests to Cloud
Run or Cloud Functions. Both applications require working Python backends; just
uploading their HTML would leave uploads, verification, and downloads broken.

Both applications currently depend on persistent local files. Signal Desk also
runs long background jobs. Its existing `DEPLOY.md` describes its Docker image
and persistent volume requirements. Do not deploy these apps unchanged to
ephemeral serverless storage or assume that a single instance guarantees data
durability. Choose durable storage and background-job execution before a public
release. The verifier uses SQLite WAL, so any filesystem choice must support
SQLite locking and WAL correctly.

Check the project's billing plan and permissions after authenticating. Google
Cloud backend provisioning requires the corresponding service APIs and billing.

Use separate Hosting sites for the two applications so their existing root-based
routes and API URLs do not collide. Publish only explicitly staged web assets;
never use this workspace root as the Hosting public directory, because it
contains spreadsheets, SQLite databases, and uploaded data.

Firebase references:

- https://firebase.google.com/docs/hosting/quickstart
- https://firebase.google.com/docs/hosting/cloud-run
