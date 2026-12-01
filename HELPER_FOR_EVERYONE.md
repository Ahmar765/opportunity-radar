# A local email helper for each visitor

Each visitor can download a helper and connect it to their own browser. No
Railway account or shared API key is needed. Connecting or disconnecting one
visitor's helper does not change anyone else's connection.

## Publish the feature (platform owner, once)

From the project folder in your normal Windows terminal:

```bat
.\.venv\Scripts\python.exe deployment\railway\activate_personal_helpers.py
```

This prepares the server source, a portable Windows ZIP, and a Python source
ZIP, then deploys them to the existing Railway service. It retains Radar settings,
search mode, Tavily credentials, and uploaded source data. It refuses to deploy
while a scan is active. No mailbox-agent environment secret is required for
individual helpers. `--check-only` stages files without network or live changes.

## How a visitor uses it

1. Open **Opportunity Radar → Check emails on your computer**.
2. Download the Windows helper, extract the whole ZIP, and open **Start helper.bat**.
   Python and the existing free Reacher 0.11.10 backend are included for Windows
   10/11 x64. The ZIP is about 33 MB; it contains no user credentials or data.
3. Click **Connect my computer** on the website. Enter the displayed code in the
   helper within five minutes. Enter your real sender email and SMTP hostname.
4. Complete spreadsheet verification and a Radar scan with email checks enabled.
   Click **Check emails on my computer**. Keep the helper's terminal open.
5. View results and export CSV in the same browser. **Pause computer checks** stops
   new jobs; **Disconnect my computer** revokes only your helper's credentials.

The local helper first checks outbound SMTP port 25. A blocked network cannot
perform direct inbox checks; the helper reports that and does not pretend the
check succeeded. Even with an open port, mail providers can block checks or use
catch-all inboxes. Those results remain unknown/risky, and SMTP-safe does not
guarantee final delivery. No email body is sent.

Mac/Linux users can download the Python source ZIP. It needs Python 3.10+ and
a native compatible Reacher binary, supplied through `REACHER_BINARY`. That ZIP
does not include a Mac/Linux binary. The included README gives the pinned MIT
source and build command. The ready-to-run bundled download is Windows x64.

## Privacy and scope

The helper receives jobs over outbound HTTPS. Reacher listens on a random
localhost port with a temporary secret; no tunnel or public PC listener is
needed. The browser never receives the helper's long-lived credential.
Connection codes are single-use and expire after five minutes. Browser and
worker credentials are stored as hashes in the server database. The local
worker credential is saved in `.runtime/mailbox-helper.private.json` inside the
extracted folder; share the original ZIP, not a connected installation folder.

Each browser receives a private HttpOnly, SameSite cookie. Personal SMTP results
are applied only to that browser's Radar preview, campaign filters and CSV
exports. They do not overwrite the shared saved leads or another browser's
results. A job result must match the authenticated helper, lease, email and
current scan. Paused, disconnected, expired or changed-scan jobs are rejected.

**Spreadsheet selection and Radar scans are still shared on this platform.**
This feature creates independent helper connections and email results; it does
not introduce separate user accounts or private spreadsheet workspaces.

Use the same browser for pairing and results. Clearing its cookies or changing
browsers loses that connection. Stop the old helper and use **Reconnect helper.bat**
with a new code to connect elsewhere. Browser sessions expire after 30 days
without a session refresh. Stop the helper with Ctrl+C; rerun its launcher to
resume. SMTP results are checked once per unique address per selected scan.
Run a new Radar scan and start computer checks again to retry unknown results.

The earlier shared owner worker remains compatible for existing installations;
new visitors use individual pairing and do not receive its shared secret.
