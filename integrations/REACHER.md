# Self-hosted email verifier

`reacher/` is a clean local clone of https://github.com/reacherhq/check-if-email-exists,
commit `5fba96e451e987abd7a03ef89dd30df3cc9a0a18`, version 0.11.10. The source
was cloned from the existing copy on this computer because direct GitHub access
from Git was blocked. Its origin points to the upstream GitHub repository.
The upstream MIT license is retained in `reacher/LICENSE.md`.

One compatibility patch in `backend/src/worker/consume.rs` only enables the
Tokio Unix reactor on Unix so the backend can compile on Windows. It does not
change verification or require the queue worker to be enabled.

The verifier app uses `/v0/check_email` with a server-side `x-reacher-secret`.
Only business emails selected for a radar run are submitted, with at most two
in-flight mailbox requests and one check per unique address per run. No full
spreadsheet is submitted. Do not expose Reacher's port publicly.

For local use run `start-radar.ps1`; it uses a workspace binary or the existing
local build when available. Alternatively set `REACHER_URL` and `REACHER_SECRET`
to a separately running service. Build from the clone using Rust with
`SQLX_OFFLINE=true` and `cargo build --locked --release --bin reacher_backend`;
Windows builds also need an appropriate C/C++ toolchain and OpenSSL support.
The deployment compose file builds the Linux container from this pinned source.

SMTP verification needs outbound port 25 and a usable server IP; configure
`RCH__HELLO_NAME` and `RCH__FROM_EMAIL` for your server identity. Blocked ports,
provider restrictions, timeouts, and catch-all domains can remain unknown or
risky. A reported safe address is not a delivery guarantee. The app only allows
role-only risky emails when the explicit settings exception is enabled and all
required non-catch-all SMTP/DNS flags pass.
