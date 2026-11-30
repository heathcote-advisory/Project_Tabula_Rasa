# Project Tabula Rasa

**Project Owner:** Heathcote Advisory LLC

Project Tabula Rasa is a bookkeeping and financial management application designed for individuals and businesses to manage accounts, transactions, expenses, assets, receipts, mileage, and financial reporting.

Bookkeeping runs in the React/FastAPI/PostgreSQL application. Named business access,
shared accounting services, Google Drive receipts, recurring jobs and separate database
and document recovery are documented in the guides below. Local Sheets and Drive administration uses an operator CLI.

## Quick start

For browser/API development, follow [Runtime](docs/browser/RUNTIME.md). For a deployed
application, follow [Deployment](docs/operations/DEPLOYMENT.md), [business
access](docs/identity/BUSINESS_TENANCY.md) and [Using Tabula Rasa](docs/USING_TABULA_RASA.md).
New PostgreSQL businesses are created in the application.

On deployments with Google Drive self-service enabled, a business Owner can connect
receipt storage from **Data & backup > Google Drive connection**. See
[Customer Google Drive connections](docs/identity/GOOGLE_DRIVE.md) for consent,
reconnection and deployment setup.

For protected local Google consent, grant replacement, folder administration and
format-13 recovery setup, follow [Setup](docs/SETUP.md).

```text
python -m scripts.local_profile_admin --help
```

See [Connections and claims](docs/identity/CONNECTIONS_AND_CLAIMS.md) for operator-assisted
activation, encrypted grant custody and existing entity claims.

## Documentation

The [documentation index](docs/README.md) links the user guide, application and API
specifications, accounting and storage contracts, deployment runbooks and development
guides.

## Repository layout

- `tabula_rasa/` contains application and infrastructure modules.
- `scripts/` contains setup, validation, backup, and recovery utilities.
- `tests/` contains the automated test suite and UI workflow scenarios.
- `docs/` contains the canonical architecture, setup, Google integration, user,
  recovery, and development guides.

## Security

Never commit `.streamlit/secrets.toml`,
`.streamlit/business_profiles.json`, OAuth client secrets, OAuth refresh
tokens, exported Streamlit Secrets, backups, receipts, or private ledger data.
The ignored local profile file is plaintext and must remain on a protected,
non-synchronized filesystem.

The [local operator password](docs/SETUP.md#local-profile-administration) grants access
to configured local profiles. In the hosted app, [named-user authorization](docs/identity/AUTHORIZATION.md)
scopes access by business membership.

## Development checks

Install the development dependencies, then run affected tests and applicable
fast lint/type/style checks for the behavior and shared dependencies you change.
Full local suites are exceptional diagnostics; the current revision's GitHub
Actions **Full test suite** check is the authoritative merge gate and runs
concurrently with PR review.

See the [development guide](docs/DEVELOPMENT.md#required-validation) for local
validation, CI coverage, required-check administration, failure diagnosis and
test isolation.

## Ownership and License

**Project Owner:** Heathcote Advisory LLC

**Copyright © 2026 Heathcote Advisory LLC. All rights reserved.**

The source code of Project Tabula Rasa is publicly available for inspection and reference purposes.

No license is granted to copy, modify, distribute, sublicense, or commercially exploit this software without prior written permission from Heathcote Advisory LLC, except as permitted by applicable law or GitHub's Terms of Service.

For licensing or commercial-use inquiries, contact the project owner.
