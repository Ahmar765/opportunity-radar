# Contributing

Open an issue describing the problem or proposed change, then submit a focused pull request against `main`.

## Set up

1. Fork and clone the repository.
2. Use Python 3.10 or newer. The core app and unit tests need no third-party packages.
3. Run `python salon_verifier/app.py` from the repository root.
4. For browser audits, install `salon_verifier/requirements-radar.txt` and run `python -m playwright install chromium` in a virtual environment.

## Validate changes

```bash
python -m unittest discover -s salon_verifier -t . -p "test_*.py"
```

With Node.js installed, validate the frontend scripts:

```bash
node --check salon_verifier/ui.js
node --check salon_verifier/radar.js
node --check salon_verifier/settings.js
```

Some tests start temporary loopback servers. Browser verification scripts and the standalone upload smoke script have additional service prerequisites. Use fictional data for examples and bug reports.

Preserve source files, evidence links, unknown-result handling, and the separation between opportunity scores and assessment coverage. Add targeted regression coverage for behavior changes. Update the relevant guide when configuration or user-visible behavior changes.

## Pull requests

Explain the problem, the resulting behavior, and how it was checked. Include redacted screenshots for visual changes. Keep generated state, uploaded files, credentials, and binaries out of commits. Retain upstream notices when changing vendored Reacher code, and document any divergence in `integrations/REACHER.md`.
