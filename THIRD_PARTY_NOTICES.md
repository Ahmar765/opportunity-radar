# Third-party notices

## Reacher / check-if-email-exists

- Upstream: https://github.com/reacherhq/check-if-email-exists
- Pinned revision: `5fba96e451e987abd7a03ef89dd30df3cc9a0a18`
- Version: `0.11.10`
- Local source: `integrations/reacher/`
- License: [upstream MIT license](integrations/reacher/LICENSE.md)

The bundled source includes a Windows compatibility change in `backend/src/worker/consume.rs` that enables the Tokio Unix reactor only on Unix. See [integration notes](integrations/REACHER.md).

Third-party dependencies and optional tools retain their own licenses. No Python runtime, Chromium distribution, compiled Reacher binary, or portable helper archive is shipped in this source repository.
