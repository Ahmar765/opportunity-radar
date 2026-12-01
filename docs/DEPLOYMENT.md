# Deployment

## Local dashboard

Run `python salon_verifier/app.py` and open `http://127.0.0.1:8770`. This path needs neither a cloud account nor an external service. Install the optional Playwright requirement only when using browser audits.

## Hosted application

The hosted wrapper is `deployment/railway/verifier_server.py`. It expects the application in a sibling `source/` directory and persistent storage configured with `VERIFIER_DATA_DIR`.

Use an owner password for private datasets. Set `VERIFIER_WEB_PASSWORD`, keep `VERIFIER_PUBLIC_ACCESS=false`, mount a private persistent volume, and serve through HTTPS. Explicit public mode permits shared access to the dashboard and uploaded data. `Dockerfile.verifier` currently sets public mode by default, so override it for a private deployment.

The existing `deployment/railway/prepare_verifier.py` builds deployable sources **and portable Windows helper downloads**. That combined packager requires Windows, Python 3.12, a compatible Reacher binary, and a strip tool; it is not a universal Linux packaging command. Generated staging folders and downloads are intentionally excluded from Git.

The compose recipe in `deployment/radar/compose.yaml` consumes that staged directory and builds the pinned Reacher source. It requires `VERIFIER_WEB_PASSWORD` and `REACHER_SECRET` through the environment. Keep the Reacher port private and override public dashboard mode when handling private data.

## Existing deployment scripts

[RAILWAY_DEPLOYMENT.md](../RAILWAY_DEPLOYMENT.md) and [FIREBASE_DEPLOYMENT.md](../FIREBASE_DEPLOYMENT.md) retain the original deployment notes. Some scripts and notes refer to an existing installation, service names, domains, or local paths. Read and adapt them to your own account before executing them. They are not required for local setup.

Firebase account mappings, cloud request/response snapshots, browser profiles, deployment staging output, and local credentials are excluded from the repository.

## Mailbox verification

See [Reacher integration](../integrations/REACHER.md) and [computer mailbox checks](../COMPUTER_MAILBOX_CHECKS.md). Mailbox probing needs working outbound SMTP access. A backend being reachable does not establish that a network permits mailbox checks.
