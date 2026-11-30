# CI execution and suite ownership

The current revision's **Full test suite** is the authoritative merge gate.
Component jobs run independently and the aggregate requires every dependency to
succeed. Browser checks, native PostgreSQL journeys and security tests keep their
own boundaries. This guide owns execution topology, local commands and timing
methodology; dated measurements and review progress belong in GitHub discussions.

## Required execution owners

| Family | Owner and isolation | Budget |
| --- | --- | --- |
| Python unit/application and HTTP contracts, retained operator/OAuth/profile/format-13 backup/recovery contracts, tooling and Python lint | `python-suite`: pytest discovery outside `tests/postgres`; synthetic providers/temporary files, no PostgreSQL service | 30 min |
| PostgreSQL accounting/repository/API, authorization/session/entity isolation, concurrency/idempotency and migration contracts | `postgres-suite`: all of `tests/postgres`; disposable PostgreSQL 18.6 and per-test databases | 30 min |
| NAS client/TLS/encryption/isolated-restore smoke | `nas-backup-smoke`: client-only Docker image and self-contained synthetic cluster; no application dependency installation | 15 min |
| Windows environment bootstrap | `windows-tooling`: PowerShell/Python 3.12 | 15 min |
| Frontend unit/fast checks, OpenAPI/client drift, TypeScript/build, HTTP/Git preview contracts and deployment-image inspection | `frontend-contract`: Node 24/Python 3.12; no database/browser installation | 15 min |
| UI, responsive behavior, accessibility and visual evidence with controlled transport | `browser`: two disjoint Playwright shards, all four desktop/mobile/Firefox/WebKit projects, two workers per runner | 20 min each |
| Critical browser journeys through compiled React, real HTTP/services/PostgreSQL, identity/workspace lifecycle and isolation | Three named native browser jobs, each with its own build, three engines, disposable PostgreSQL and isolated loopback servers | 20 min each |
| Current-revision aggregate | `full-suite`: always requires every dependency to succeed | 5 min |

Ten component runners execute independently, followed by one aggregate.
The UI matrix disables fail-fast and the native jobs run independently so
one shard failure does not stop the other shards. No path filters,
optional components, blanket retries or scheduled-only suites are introduced.
CI policy tests run the Bash gate with all jobs successful, with each job failing
individually, and with representative missing, pending, skipped, cancelled and
timed-out results. They also verify candidate triggers, PR cancellation,
permissions and release-image consumers.

The Python partitions use complementary directory selection:
`python -m pytest --ignore=tests/postgres` and `python -m pytest tests/postgres`.
Together they discover the entire `pytest.ini` test tree without marker or keyword
filters. New modules inherit an owner from their location, including new test
families outside PostgreSQL. CI policy exercises collection of new and nested
modules and requires disjoint, complete coverage. The application job runs Ruff;
the PostgreSQL job retains the container ID needed by the dump/restore drill.
Each installs the same development dependencies and reports its own JUnit
artifact. The NAS job runs independently; every partition must succeed for the
aggregate gate. Existing Windows-only and native-browser prerequisite skips
retain their dedicated execution owners.

The controlled-transport UI shards run in the official Playwright Noble image,
with its version matched to the lockfile's `@playwright/test`. Browsers and OS
libraries are preinstalled, avoiding per-shard apt downloads from regional Ubuntu
mirrors. Node 24 and npm dependencies still use the existing setup steps.
Update the image tag together with Playwright; CI policy rejects version drift.
The container uses an init process and host IPC for browser process cleanup and
Chromium shared memory. The browser step uses the image user's owned home
(`/root`) so Firefox can start, and trusts only the mounted checkout path for
Git provenance reads. Checkout's temporary Git configuration does not survive
into ordinary run steps. The native PostgreSQL/browser jobs share a reusable
workflow based on the official Playwright Python Noble image, matched to the pinned
`playwright` version in `requirements-dev.txt`. It likewise uses preinstalled
engines and system libraries, an owned home and narrow checkout trust; Python
3.12 comes from the image, with an explicit version and SSL-import check before
dependency installation. Do not replace it with the host runner's tool-cache
Python: that build may require SSL libraries absent from the container's Noble
base. Node 24 still uses setup-node and development dependency installation
remains mandatory; no setup-python or pip-cache probe runs in these jobs.
PostgreSQL is reachable only by its service name (`postgres`) on the private job
network, without publishing a host port. Application servers and browsers share
the job container's loopback network. Both UI shards, all projects, worker limits,
artifacts, time budgets and the aggregate success requirement remain unchanged.

The PostgreSQL integration job has no compiled SPA. Native browser scenarios retain prerequisite
skips there and run once across three required native shards with
`TABULA_RASA_REQUIRE_BROWSER_TESTS=1`:

| Job | Modules | Results artifact |
| --- | --- | --- |
| Native browser (Journey) | `test_browser_journey.py` | `native-browser-results-journey` |
| Native browser (Quality and workspace) | `test_browser_quality.py`, `test_workspace_browser.py` | `native-browser-results-quality-workspace` |
| Native browser (Other workflows) | All remaining native browser modules | `native-browser-results-workflows` |

CI policy checks that every `tests/postgres/test*browser*.py` module appears
exactly once. The aggregate checks each shard's result independently. To
rerun a shard on GitHub, select its `Ã¢â‚¬Â¦ / Test` job under the workflow run.
Each job uploads its own JUnit results and browser evidence. Accounting, isolation,
migration and recovery remain required on each PR.

Within each native shard, one session-scoped Playwright runtime lazily reuses
one process per requested engine. Every test still owns fresh browser contexts,
a disposable database and a loopback HTTP server. Context cleanup runs on
success and failure; process reuse must not preserve private browser state.
The native core engine/viewport matrix retains the full journey, while
its delayed-operation and injected-failure cases exercise shared journey
steps with focused synthetic setup. See [native fixture and scenario
ownership](../browser/TESTING.md#repeatable-local-and-ci-gate).

## Contract and browser ownership

HTTP response and source-provenance checks run once in
`web/contracts/visual-review.spec.ts` through `playwright.contracts.config.ts`,
without browser engines or the SPA server. Page interactions retain all four
browser/device projects. Both use the shared preview fixture.

Controlled-transport UI checks and native real-storage journeys protect different
boundaries. Visual/responsive permutations remain required; overlapping scenarios
do not justify removing either boundary's coverage.

## Measuring CI changes

Keep measurement history in the owning issue or PR. The [CI partitioning measurements](https://github.com/Roklion/Project_Tabula_Rasa/issues/376) retain original failures, paired attempts and cost limitations;
they do not prove a later revision passed. Compare the same source/test inputs and
runner class, include failed/cancelled attempts, and record phase costs, counts/skips,
retries and shard imbalance. Occupied runner time is not billed usage or elapsed time.

## Visual-preview optimizer isolation

The shared `startVisualPreview` fixture gives every live test preview a unique Vite
optimizer cache under `web/node_modules/.vite-visual-*` and removes it on fixture
`close()` or startup failure. The fixture drains pending optimization before
shutdown/removal and retains lifetime ownership across Vite restarts. A worker
identifier alone is insufficient because preview lifetimes can overlap within one
worker. This prevents the normal dev server or another preview from deleting/replacing a
preview's optimized files. The run-once HTTP/Git suite includes a deterministic
dependency-URL regression; all four browser/device projects retain their existing
preview assertions. [Diagnosis and validation
boundaries](https://github.com/Roklion/Project_Tabula_Rasa/issues/384#issuecomment-6303989208)
preserve the original failed sample, explain the reproduced lifecycle and distinguish
local fix validation from CI execution policy's unchanged-source measurement pairs.

## Focused local commands and reporting

From the repository root with Python 3.12/Node 24 and pinned dependencies:

```powershell
python -m pytest tests/tooling -q
ruff check .
npm --prefix web ci
npm --prefix web run build
npm --prefix web run lint
npm --prefix web test
npm --prefix web run test:contracts
npm --prefix web exec -- playwright install chromium firefox webkit
npm --prefix web run test:browser -- --shard=1/2
npm --prefix web run test:browser -- --shard=2/2
```

Use `test:browser -- e2e/visual-review.spec.ts` for a specific surface. `test:e2e`
runs contracts then all UI projects; extra arguments select only the UI portion.
Native commands/prerequisites are in [Browser quality](../browser/TESTING.md#repeatable-local-and-ci-gate).
They use explicitly configured disposable databases, never application credentials.
Normal local validation stays scoped to affected behavior; CI is the full gate.

Download metadata using read-only GitHub CLI access. Extract each native
artifact into a directory matching its artifact name, then include all three JUnit
reports when summarizing the native partition:

```powershell
gh api 'repos/heathcote-advisory/Project_Tabula_Rasa/actions/runs/RUN_ID/jobs?per_page=100' > jobs.json
python scripts/summarize_ci_timings.py --jobs jobs.json --junit native-browser-results-journey/native-browser-results.xml native-browser-results-quality-workspace/native-browser-results.xml native-browser-results-workflows/native-browser-results.xml
```

Use all pages of one completed attempt (currently fewer than 100 jobs). For a
rerun use `/actions/runs/RUN_ID/attempts/ATTEMPT/jobs`; never mix attempts. The
offline summary retains revision/conclusions and named phase costs. Completed
jobs with unavailable timestamps retain their conclusions and null durations;
`timing_complete: false` and null aggregate elapsed/runner costs prevent treating
unknown intervals as measured zeroes. Still-running jobs are rejected. JUnit
summaries retain aggregate counts/times only, never testcase names, properties,
failure messages or stdout/stderr. Review evidence before retention. Raw synthetic
CI JUnit/traces/screenshots have unique artifact names: `browser-ui-1`,
`browser-ui-2`, `frontend-contract-results`, the three native results artifacts
listed above, `python-results`, `postgres-results` and `windows-results`.
