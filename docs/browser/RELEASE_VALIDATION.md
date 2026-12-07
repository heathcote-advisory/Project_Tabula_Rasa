# Browser release validation

Use the workflow matrix for a selected hosted release. [Browser testing](TESTING.md)
owns disposable-fixture regression coverage. [Hosted rollout](../identity/HOSTED_ROLLOUT.md)
owns real-provider and named-user verification. [Controlled cutover](../accounting/CUTOVER.md)
owns activation of live bookkeeping authority.

## Exact default workflow matrix

### Hosted bookkeeping and receipts

Run these checks with authorized named fixtures and the configured receipt provider.
Add recurring, mixed-use, assets, mileage, imports and exports when they are in the
approved release scope. Use the [user guide](../USING_TABULA_RASA.md) and the
[browser workflow guides](../README.md#browser-application-and-http-api) for current
behavior and the expected errors for those workflows.

| Workflow | What to verify |
| --- | --- |
| Business and reference setup | Verify access to the selected business and denial for a foreign business. Create two test bank accounts, income and expense categories, a payee and a tag. |
| Transactions and journals | Create, edit, copy and delete ordinary transactions and balanced journals. Verify reference search, tag filtering and exports retain the entire journal. Add a payee on a posting, and confirm failed saves leave no payee behind. Verify mixed selections support atomic tag changes and confirmed deletion and reject stale or locked entries. Confirm unbalanced journals cannot save. |
| Protected mutations | Open one record in two clients. Verify stale edit/delete and missing baselines are rejected, the draft is preserved and explicit reload retrieves current values. |
| Ledger and reports | Verify complete entries, including grouped journal postings. Reconcile report effects, confirm transfers stay outside income and expenses, and check Assets = Liabilities + Equity. At mobile width, check the ledger scrolls within its region. |
| Receipts | Attach a document to a transaction and to a whole journal in separate attempts. Verify the journal shows attachment controls only on its parent row. Download the exact bytes, unlink the reference, relink the retained file, and verify persistence after restart. |

### Country and bookkeeping currency

Before a selected Canadian cohort is authorized, record the exact release SHA,
image digest, database revision, browser versions, viewports and sanitized test outcomes in the owning release discussion. Keep
private cohort/identity/ledger evidence in approved custody, not Git or logs.
The release owner must verify:

- An exact operator-approved CA/CAD request creates one CAD book atomically;
  replay returns the same identity, and changed/forged pairs fail. US/USD and
  existing internal USD books retain identities, memberships and values.
- The initial three-business aggregate cap includes both countries; expansion,
  named-user approval and freezes remain independently enforced. A paused cohort
  retains authorized selected-business reads and customer exports.
- One named user switches between USD and CAD businesses with different roles
  on desktop/mobile. Currency, private drafts/cache, records, receipt access and
  download labels follow the selected business. Direct foreign-business access
  and unauthorized writes/exports fail; no membership is granted by switching.
- Owner/Admin can explicitly change an existing USD/CAD label in either direction,
  while other roles and stale/foreign-business requests fail. Confirm exact numbers,
  current exports/import validation and refreshed peer/switching context, with
  business country, approval and membership unchanged. No separate enrollment
  currency is retained.
- Representative opening balances, income/expense, transfer, journal, recurring
  and mixed-use activity retain exact amounts and signs. Mileage and transfers
  stay outside income/expenses; Assets = Liabilities + Equity remains balanced.
- Currency-free CSV/QuickBooks files are explicitly interpreted in the selected
  unit. Contradictory explicit currency fails preview and commit, including
  replay and paired workbook rows. Retained USD Sheets migration cannot target
  CAD. Financial CSV columns/values remain compatible and delivery identifies
  currency; canonical/customer exports validate CAD metadata and exact values.
- Inspect keyboard, screen-reader labels, narrow layouts and current-revision
  CI/review evidence. Verify a CAD-aware admission-compatible rollback image;
  do not relabel books or roll back to USD-only interpretation.

Apply the [external beta release decision](#external-beta-release-decision) to the
specific Canadian cohort, including legal, provider and independent recovery evidence.

### Compatible application rollback

Follow the [deployment rollback procedure](../operations/DEPLOYMENT.md#promotion-failure-and-rollback).
In an authorized staging window, promote a verified prior digest with the same schema
head and passing main CI, then re-promote the candidate. Record each digest and run,
the version and smoke results, and evidence that the same database records and receipt
bytes survived. Repeat the selected hosted checks on the restored candidate. Use the
[visual review guide](VISUAL_REVIEW.md) for manual browser and accessibility evidence.

The [technical-alpha record](https://github.com/heathcote-advisory/Project_Tabula_Rasa/issues/288#issuecomment-6117319756)
preserves the completed acceptance and exclusions for that release. The
[Streamlit retirement record](https://github.com/heathcote-advisory/Project_Tabula_Rasa/issues/507)
holds the provider readback and post-removal checks.

## External beta release decision

The invitation-only, noncharging beta needs a separate decision for an exact
deployment and cohort. Use the existing workflow matrix above, [admission
controls](../operations/BETA_ADMISSION.md), [hosted identity
acceptance](../identity/HOSTED_ROLLOUT.md) and [incident
drills](../operations/INCIDENT_DRILLS.md); this procedure introduces no new
admission service, test runner or deployment path. Keep the completed matrix,
private evidence references and human decisions in the owning release discussion,
not in a repository status report.

### Reconcile prior evidence first

Compare prior observations with the candidate's release, environment, cohort and
configuration. Reuse evidence where it covers the same scope. Rerun checks where
a change or an unresolved result leaves a gap. Preserve accepted owner cutover and
recurring operation within their approved scope.

For every row below record the accountable person, evidence reference, observed
revision/environment/date, result and remaining action. Use **PASS**, **FAIL**,
**UNVERIFIED**, **ACCEPTED NONCRITICAL EXCEPTION**, or **NOT APPLICABLE**. A pass
needs evidence covering the selected release, or an explicit rationale for reusing
unchanged evidence. Failed, missing or stage-mismatched evidence remains a gap.
Exceptions need owner approval, risk/rationale, mitigation and a review trigger;
not-applicable decisions need a scope explanation. Neither status can conceal an
essential security, recovery, customer-rights or legal protection.

### Required evidence matrix

| Gate and technical owner | Selected-release acceptance |
| --- | --- |
| Scope and cohort — [admission](../operations/BETA_ADMISSION.md) | Name the target environment, private approved identities/businesses, US/Canada eligibility and initial three-business aggregate cap; every collaborator needs named approval. Record actual program revision, freezes and `approval_required` mode. Expansion and self-service each need separate approval. Disclose included workflows and exclusions; advanced depreciation needs explicit qualification. |
| Candidate and runtime — [deployment](../operations/DEPLOYMENT.md) | Bind reviewed SHA, current required CI/reviews, immutable image/index/runtime digests, schema, actual deployed version/readiness, worker identity/compatibility and feature configuration. Check the selected target rather than assuming staging and production match. A successful manual recovery is not successful unattended release acceptance. |
| Identity and business isolation — [authentication](../identity/AUTHENTICATION.md), [authorization](../identity/AUTHORIZATION.md) | Verify Create Business/My Businesses without a Workspace step, exact invitations, distinct roles in two businesses, switching, forbidden direct reads/writes/exports/receipt bytes, stale tabs/caches, membership removal, logout/revocation and restart. Consume accepted adversarial tests and require applicable real-provider/session-store/configuration-epoch failure/restoration evidence for the selected topology. |
| Account and administrator recovery — [hosted rollout](../identity/HOSTED_ROLLOUT.md) | Verify usable user password/factor recovery, mail delivery or a tested supported alternative, administrator recovery/custody and actual plan limits. An accepted synthetic-staging lockout risk is not beta recovery acceptance; no provider purchase alone proves recovery. |
| Bookkeeping and usability — workflow matrix above and [browser testing](TESTING.md) | Qualify selected transactions, transfers, journals, recurring/mixed-use, receipts, mileage/imports and reports. Preserve accounting signs, separate mileage/transfers from income/expenses and verify Assets = Liabilities + Equity. Consume delivered table/hierarchy/navigation/accessibility improvements; record current desktop/mobile, keyboard/touch and failure-path observations without repeating unrelated UI implementation. |
| Mileage and mixed-use bulk actions — [workflow guide](IMPORTS_EXPORTS_AND_INTEGRATIONS.md#mileage-and-mixed-use-bulk-actions) | The initial free beta includes selected-row CSV downloads, batch editing and confirmed permanent deletion for eligible business roles. Verify that each action applies only to selected rows and stale selections are rejected for writes. For mixed-use expenses, verify that selecting any source without a complete ledger link blocks batch edits and deletion while allowing CSV export. Verify that edits preserve receipt links and confirmed deletion leaves the receipt files available as unreferenced documents. The complete bookkeeping handoff requires separate authorization. |
| Drive connectivity and bytes — [Google Drive](../identity/GOOGLE_DRIVE.md) | Consume accepted browser Connect/Reconnect/Disconnect and two-business receipt/restart evidence; verify applicability to the target client, custody backend and release. Preserve original account/folder/receipt bindings. Include authorized exact-byte download, reference-only unlink and retained-file recovery; a Connected badge alone is insufficient. |
| Portable export — [customer delivery](../accounting/EXPORT.md) | Reuse the implemented authorized customer handoff; verify selected-business bookkeeping and document-inclusive delivery, missing-byte failure and revoked/foreign access denial. Respect documented audit exclusions. Do not rebuild the exporter or label metadata-only output as complete receipt recovery. |
| Retention, rights and policies — [lifecycle](../operations/CUSTOMER_LIFECYCLE.md), [publication](../legal/READINESS.md) | Consume implemented closure/export/recovery windows, privacy intake, immutable evidence and policy-version acknowledgement. Obtain outstanding legal/owner decisions, accurate retention/backup limits, reviewed public Terms/Privacy and deployed acknowledgement. Verify applicable OAuth branding/publication; preserve existing NAS generations and frozen sources. No unimplemented destruction or immediate erasure promise. |
| Independent protection and restore — [database recovery](../operations/DATABASE_RECOVERY.md), [receipt recovery](../storage/RECEIPT_RECOVERY.md) | Record database, receipt-byte and credential-ciphertext/key protection separately, including successful capture ages, independent custody and isolated restore integrity. Apply the [initial-beta backup schedule and custody limits](../operations/BETA_ADMISSION.md#customer-notices). Verify the sole operator's working recovery access and selected-cohort coverage against the 48-hour full-service recovery target. Measure the whole recovery through named-user access and verified receipt bytes. Unresolved essential protection or unsupported recovery promises block GO. |
| Capacity, cost and support — [observability](../operations/OBSERVABILITY.md), [feedback](../operations/BETA_FEEDBACK.md) | Record selected provider plans/regions, quotas, headroom and budget exposure, backup failure/staleness and NAS-offline detection limits, incident/recovery delivery, named primary/alternate or accepted coverage limits. Reuse verified mailbox receipt/reply and restricted custody; support targets are best effort, not a 24/7 SLA. Consume accepted Maps restrictions/probes and explicitly recorded deferred checks. Do not invent real customer research or cost measurements from synthetic exercises. |
| Pause, incident and rollback — [admission](../operations/BETA_ADMISSION.md), [incident response](../operations/INCIDENT_RESPONSE.md) | Verify separate creation/invitation freezes and per-business suspension while existing authorized reads/exports remain available. Treat security containment separately from enrollment pause. Record incident communication and a verified compatible rollback preserving current schema, admission enforcement, identities, receipts and financial history; no Sheets fallback. |
| Authority and final owner decision — [controlled cutover](../accounting/CUTOVER.md) | Preserve completed trusted owner authority and its accepted limits. Identify whether the proposal activates commercial-production authority and obtain applicable recovery/operator/cutover sign-offs before that activation. Record legal, security and recovery reviewers' dispositions plus explicit owner GO/NO-GO for this cohort only. Free-beta approval does not authorize charging. |

### Decision and execution handoff

Record the decision's owner/date, exact target/release/schema and private cohort
reference, approved workflows/data/geographies, all evidence and exception
dispositions, support contacts, stop conditions and rollback/resume authority.
Unknown target or cohort, unresolved essential protection, unreviewed policy,
missing required current-revision checks or missing explicit admission approval
means **NO GO**. Hold admission freezes; do not reinterpret readiness smoke or
trusted internal operation as permission to invite external customers.

After written GO, use existing operator controls only within the authorized target
and cohort, record the actual admission outcome and monitor the agreed stop
conditions. A material release/configuration/cohort change requires review of the
affected evidence and renewed authorization before expansion or resumption.
