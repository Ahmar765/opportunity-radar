# Security policy

## Reporting a vulnerability

Use the repository's **Security > Report a vulnerability** option if private reporting is enabled. Otherwise contact the maintainer at **ahmersohail4567@gmail.com**. Do not post credentials, private spreadsheets, mailbox-helper tokens, or exploitable details in a public issue.

Include the affected revision, a minimal reproduction using fictional data, the expected behavior, and the observed impact. Security fixes currently target the latest `main` revision; no response-time commitment is published.

## Application data

The local server binds to loopback. Runtime state includes uploaded spreadsheets, verification results, search credentials, browser evidence, and helper pairing tokens. Keep those files private. `.gitignore` excludes the known state locations, but review staged files before publishing changes.

Hosted deployments use shared application state. Configure an owner password, private persistent storage, and HTTPS for private datasets. Explicit public mode grants dashboard access and must be selected with awareness of the uploaded data. Keep self-hosted Reacher endpoints private.

Web checks and optional providers send the selected URLs, queries, or individual email addresses needed for those checks. Review the configuration and deployment guides before enabling external integrations.
