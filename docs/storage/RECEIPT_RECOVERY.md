# Drive receipt storage, backup and recovery

The current document path uses Google Drive for bytes and PostgreSQL for metadata
and links. It requires no AWS account, bucket, billing or S3 SDK.
[ADR 0004](../adr/0004-managed-receipt-storage.md) records the Drive-first decision.
[Optional object storage](OBJECT_STORAGE.md) remains deferred groundwork; adoption
requires separate review. Customer self-service uses the existing protected Drive binding.

## Contract and existing workflows

PostgreSQL `documents` owns canonical IDs, integrity metadata and current provider
locations; `document_links` owns bookkeeping relationships. Drive owns PDF/image bytes.
Normal runtime stays Drive-backed through the existing adapter and entity/profile
grant/folder binding. The browser uses authenticated same-origin receipt APIs, not
provider credentials. Existing narrow Google scopes, server authorization and external
connections membership/connection checks, alpha binding and owner-operated paths remain.
Unlink changes references only. Failed SQL linking retains uploaded receipts.

The [customer connection flow](../identity/GOOGLE_DRIVE.md) supports browser consent and
managed-folder setup when enabled, retaining operator-provisioned activation otherwise.
Both produce the same encrypted grant and DocumentStore binding used by recovery tooling.
Internal administrator OAuth stays loopback-only. Recovery commands still require an
approved private connection envelope; onboarding does not establish scheduled byte backup.

## Byte protection versus database recovery

DB snapshots/PITR (managed database recovery), SQL NAS archives (NAS backup and restore)
and canonical exports preserve metadata/links, not receipt bytes. Drive availability,
trash or file versions must not be assumed to supply a tested independent backup.
Inspect effective account storage/quota, shared-client/grant access, retention and
recovery controls for the intended stage; retain private evidence of the actual settings
and limitations.

The explicit byte backup command creates a private generation containing:

- `bookkeeping.json`: the existing validated v1 complete 26-collection canonical
  export, including exact receipt metadata/link ownership at the selected point.
- `binding.json`: format/version, entity, source provider/folder and the canonical
  export content checksum. It contains no credentials or parallel receipt model.
- `<canonical-document-id>.bin`: exact verified receipt bytes, with size/hash
  expectations from the canonical export. Provider filenames are not paths.

`bookkeeping.json` is published last. A failed generation without it is incomplete
and cannot restore. Repeating backup for the same metadata point verifies and
reuses complete byte files; a changed point requires a new generation. Corrupt
existing files stop rather than being overwritten. Source inventory is reconciled
with all retained canonical documents, including unlinked rows. Missing, duplicate,
unverified, mismatched or unregistered files block completion until explicitly
inspected/backfilled/registered through existing owners. No orphan is auto-deleted.

Archives are **private recovery artifacts**, never a live ledger/document backend.
They include private bookkeeping data and receipts: store outside Git in an
operator-restricted, encrypted volume/backup destination. Windows inherits the
private directory ACL; POSIX generation/files use owner-only permissions. The
command does not encrypt an unprotected destination for you. Retain the source
grant envelopes and private binding records separately under approved custody.

An explicit generation command is not an operational backup schedule. Scheduled byte
copying, NAS replication, independent/off-account copies, missing-run alerts, capacity
monitoring and achieved recovery objectives remain pending until actually configured and
verified. NAS backup and restore's SQL schedule/indefinite retention is unchanged.

### Existing NAS receipt copies

Owner-operated receipt protection continues through the existing Google Drive
Cloud Sync mappings to the NAS. Keeping receipt bytes in Drive does not require
a separate application downloader or duplicate staging capture jobs. Database
archives and receipt bytes remain separate recovery components; a SQL archive
alone does not contain receipts.

For each selected business, preserve its Drive-folder-to-NAS mapping and verify
copy freshness, source-deletion behavior, destination protection and recoverable
key/access custody against the chosen operating requirements. A Cloud Sync
"Up to date" status alone does not prove historical retention, decryptability or
a successful restore. Use the separate-target byte and metadata/link recovery
procedure below. Existing owner-operated evidence is scoped to its verified
sources; it does not establish unrelated-customer RPO/RTO or staging coverage.

## Production receipt capture runner

`python -m scripts.nas_receipt_backup` provides an opt-in, production-only NAS
runner using the canonical bookkeeping export, Drive binding and isolated restore
workflow. It supports incremental encrypted recovery points and existing tar
generations. Its presence does not establish an installed schedule or operating protection.
Staging selectors and grants cannot be substituted for production bindings.
Existing Cloud Sync mappings remain separate protection; inventory them before
adding a second byte capture job. The PostgreSQL Wednesday/Sunday schedule is
unchanged by this runner.

Before activation, the responsible operator must retain a private decision
covering the exact current production source set, database identity, NAS mount,
public age recipients, separately recoverable decrypt identity, retention,
authorized recovery operators for the stage, cadence, resource/cost budget and alert recipient.
Receipt backup applies only to explicitly enrolled businesses with configured
Drive receipt storage. Businesses without that setup do not require enrollment
or a new Drive connection, even if historical receipt metadata exists. Selecting
all configured production businesses means explicitly enrolling each verified
current binding; future businesses are not automatically enrolled.
Reconcile enrollment after onboarding or connection/folder changes. No automatic
grant discovery, scope expansion, deletion or resource provisioning occurs.

From an approved operator environment, inventory canonical metadata without
reading grants or contacting Drive. Inject the production read-only DB URL through
`TABULA_RASA_DATABASE_URL`; obtain its existing application database-identity
digest through the normal private operator inventory. This digest differs from
the NAS SQL runner's endpoint digest.

```sh
python -m scripts.nas_receipt_backup inventory --database-sha256 <approved-database-digest> --output /private/production-receipt-inventory.json
```

The output must be a new file in an existing private directory outside Git.
It contains business/org/profile/folder and connection references, required
connection scopes, canonical receipt counts/bytes and disconnected/unbound
businesses. It is private; console output is status only. It does not prove the
current provider inventory, actual grant scope, or decrypt-key availability.
Verify those privately, alongside NAS free capacity, Cloud Sync mappings, current
tasks, runtime/service boundaries and independent key custody. The existing
Drive adapter requires its supported `drive.file` scope and exact managed-folder
binding; do not request broad read scopes to work around an incompatible grant.

If an inventory fails with only a sanitized availability code, preserve its
output directory and obtain authorization for one bounded diagnostic inventory:

```sh
python -m scripts.diagnose_receipt_inventory --database-sha256 <approved-database-digest> --output /private/new-diagnostic-inventory.json
```

This reuses the same read-only inventory and private report format, adding one
read-only `SELECT 1` session check. Console output names only completed phases
and the failed boundary: private output configuration, database configuration,
source binding, read session, inventory query, serialization or report writing.
Read-session and inventory-query failures also report a fixed category for known
PostgreSQL SQLSTATE values (insufficient privilege, undefined table, column or
function, or canceled query); all other failures are unclassified. The raw code,
SQL, parameters and database error details are never included.
It does not expose credentials, provider error text or business data. Successful
execution produces the normal private report; an existing report is never
overwritten. It reads no Google grants or receipt bytes. Inspect the failed
boundary privately before choosing a fix; do not enable an automatic retry or
broaden permissions based on a generic availability result.

The metadata-only inventory login needs `USAGE` on `public` and `SELECT` on
these columns: `business_entities.id`; `organization_entities.entity_id` and
`organization_id`; `documents.entity_id` and `byte_size`; and
`external_connections.entity_id`, `provider`, `profile_key`, `store_scope_key`,
`status`, `revision`, `required_scopes` and `secret_ref`. The last field is an
opaque custody reference, not grant contents. An existing recurring-job login
may lack the organization and connection reads even when its ledger reads work.
Have the database owner verify effective column privileges and grant only missing
column-level `SELECT` access on the explicitly bound production database. Do not
add metadata-table writes, role membership, custody access or future-table default
grants to make the inventory work. Verify the change with `has_column_privilege`
and a separately authorized fresh inventory using the NAS login. A metadata
permission fix does not authorize receipt capture or production grant access.

Byte capture needs the complete current canonical export as well as the current
connection row. Its source login therefore needs SELECT on every table/field in
the current bookkeeping export inventory, `alembic_version`, current
`external_connections` metadata and organization references; the smaller metadata
inventory grants are insufficient. Use a dedicated non-owner login without DML,
schema creation, elevated role attributes or inherited administrator roles. Set
its default transactions read-only and verify its effective privileges before
enabling login. Keep its password and production custody settings in a protected
NAS environment file, separate from the existing recurring-worker configuration.
The separate age private decrypt identity does not belong in that file.

The following legacy tar configuration remains valid for existing captures and
recovery. For incremental capture, use the [format 2 configuration](#incremental-capture-and-cutover).

Prepare a protected legacy JSON config outside Git with exactly these fields:

| Field | Contract |
| --- | --- |
| `environment` | Exactly `production`. |
| `database_sha256` | Approved application database-identity digest. |
| `entities` | Explicit list of objects containing exactly `organization_id`, `entity_id`, `profile_key`, `scope_key`; distinct entities and Drive folders, maximum 20. Use actual canonical IDs, including migrated text entity IDs. |
| `storage` | Existing absolute private NAS archive directory outside Git; no repository path. Only ciphertext and private metadata are persisted here. |
| `storage_marker` | 32 lowercase hex characters matching the private `.receipt-backup-marker` file in that directory. Create only after verifying the actual destination mount. |
| `recipients_file` | Absolute protected age public-recipient file. Decrypt identities remain in separate approved custody. |
| `approval_sha256` | Digest of the retained decision authorizing repeated capture of these bindings and changing canonical points within these limits. |
| `schedule` | Explicit `wednesday_sunday` (22:00 Eastern) or `twice_daily` (10:00/22:00 Eastern), receipt tasks only. No default selects an operating policy. |
| `minimum_free_bytes` | Positive persistent free-space reserve. Additional admission headroom is `max_capture_bytes` plus 64 MiB for metadata/tar overhead. |
| `temporary_directory` | Existing private absolute tmpfs directory, disjoint from archive storage. Disk-backed scratch and symlink aliases to disk are refused. Admit at least twice `max_capture_bytes` plus 64 MiB of free tmpfs space. |
| `max_capture_bytes`, `max_documents` | Positive combined canonical-byte/document limits per run, at most 1 TB and 100,000 documents. Set realistic small bounds for the DS220j after inventory. |
| `timeout_seconds`, `delay_seconds` | Positive integers: at most 7,200 seconds per network child/encryption command and 60 seconds between verified receipt downloads. Both dry-run and capture download bytes; budget for both. |

Run the reviewed package with application/API/PostgreSQL dependencies and age in
an approved Python 3.12 operator runtime. The existing SQL-only backup image has
no application dependencies and cannot perform receipt capture. Inject the exact
production connection-custody backend and key using the established connection
secret environment settings, preferably read-only credentials/mounts. One
database connection and one entity capture run at a time. Do not copy staging
grant envelopes, custody keys or database URLs into this runtime.

Build the application-capable image with the dedicated context allowlist. Reuse
the established receipt image recipe; the retired staging image on a NAS does
not contain the current production runner. Record the source commit, image ID
and transfer checksum, and pin the exact installed ID in DSM's wrapper:

```sh
docker build --platform linux/arm64 --build-arg RELEASE_ID=<reviewed-commit> -f deploy/nas/Dockerfile.receipts -t tabula-receipt-backup:<reviewed-commit> .
```

#### Prepare an offline receipt image upgrade

Use a clean checkout of the reviewed candidate with development dependencies
installed. Build the image above first. Use its full Git commit for the label
and a new local tag. Obtain the current database revision from the approved
release record or database preflight. The old receipt image may lag behind it.

Run this from the checkout root with a local Docker engine supporting Linux
ARM64 and platform-specific image export. Choose a new output path on a
filesystem supporting hard links. Keep the archive outside version control.

```sh
python -m scripts.qualify_nas_receipts \
  --image "tabula-receipt-backup:$reviewed_commit" \
  --current-schema "$current_revision" --output "$new_archive"
```

The tool checks the supplied revision and the checkout's Alembic head against
the local image with pulls and container networking disabled. It runs both
synthetic receipt probes as UID 10001 with read-only roots, private tmpfs and
no capabilities. These exercise encryption, recovery and incremental reuse.
No provider credentials, NAS shares or live data are needed. An unsupported
revision, failed probe, changed image tag or invalid archive stops publication.
A successful run reports the source label, schemas, transfer SHA-256 and
image configuration digest. Compare the label to the reviewed commit and
verify the transferred file checksum before importing it into Container Manager.

Retain the old image and wrapper. Inspect the imported tag on the NAS. On
classic Docker its image ID matches `config_id`. A workstation's multi-platform
index ID may differ. Stop on an unexplained mismatch. Qualify the installed ID
below before updating the wrapper's tag and ID together. Preserve the existing
source, recipients, resource limits and script checksum checks. Review any
changed script hashes against the approved source before updating them.

When recovering from `unsupported_database_schema`, preserve previous recovery
points and run one controlled `run` after upgrading. A failed scheduled slot
may already be consumed. Follow the incremental batch procedure for `progress`.
Require a complete capture and healthy status before declaring recovery.
Revert the pin if installation failed, keeping in mind that an older image may
still reject the live schema.

#### Qualify the installed receipt runtime

Before a production database schema change, resolve the exact image ID used by
DSM's active receipt capture wrapper. On that NAS, check both the current database
revision and the proposed revision using the installed package:

```sh
docker run --rm --pull=never --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges "$receipt_image_id" schema-check \
  --schema "$current_revision" --schema "$candidate_revision"
```

The command checks the package's canonical bookkeeping export schema registry
without loading configuration, opening a database connection or contacting Drive.
Record the installed image ID, the revisions and the exit status in the private
release record. If either revision is unsupported or the command is unavailable,
hold the schema rollout. Build, validate and install a receipt package that
supports both revisions, then rerun the check against the installed image.
After the schema change, verify a fresh encrypted capture and the scheduled
health status. The schema check covers revision recognition. The capture
verifies the actual source binding, canonical columns and receipt data.

#### Run the approved capture wrapper

For the approved production wrapper, use a separate read-only protected config
mount, writable archive mount, and, for legacy tar capture, a private bounded
tmpfs at `temporary_directory`. Use no exposed ports, `--read-only --cap-drop ALL --security-opt no-new-privileges`,
a CPU limit and explicit memory/PID limits. For the 512 MiB DS220j, initially
budget at most 256 MiB for the entire receipt container (including its tmpfs),
0.25 CPU and 64 PIDs, then measure the actual inventory/workload before enabling
it. For a tar capture, begin with a small canonical-byte budget that fits twice
within the tmpfs after its 64 MiB overhead reserve. Never enlarge limits to evade a failed
capacity check without reviewing total host load. Keep status checks free of
database/custody credentials. Legacy status reads the legacy config including its
scratch path. Incremental status needs only the protected config and archive mount.

Check the NAS kernel's resource-controller support before relying on Docker CPU
quotas. A host without the CFS quota controller rejects `--cpus` before container
startup; that outcome establishes no production inventory or capture. Do not
silently remove an approved limit. For a metadata-only inventory, an operator
may separately approve low process priority plus a finite process CPU-time
budget (`resource.RLIMIT_CPU`), retaining the memory/PID limits. Relative CPU
shares are a scheduling weight, not an equivalent hard rate quota. Receipt
capture needs its own measured resource decision and must not inherit a small
inventory-only CPU-time budget.

```sh
python -m scripts.nas_receipt_backup run --config /private/production-receipts.json
python -m scripts.nas_receipt_backup status --config /private/production-receipts.json
python -m scripts.nas_receipt_backup verify --config /private/production-receipts.json --generation <exact-generation>
```

After a controlled approved run, register `scheduled --config ...` with DSM at
an approved poll interval/window, serialized with SQL, custody and other heavy
NAS tasks. Register nothing merely because code is available. A source/config
lock prevents overlap for the same enrollment. Each latest Eastern slot is
attempted once; failure/interruption consumes it. There is no catch-up backlog
or automatic whole-run retry. Provider reads keep existing bounded retry rules.
After inspecting a failure, `run` permits one deliberate new-generation attempt.
Inspect an abandoned lock and confirm the process stopped before removing only
that lock. Different configurations/tasks still require host-level serialization.

Each entity uses its current canonical production connection and custody
reference. Existing exact-plan, tenant/profile/folder, inventory and byte checks
apply. Canonical/connection changes stop publication; select a quiet window or
explicitly approved writer-free capture. The runner never stops application
services or freezes writers. Each entity's complete canonical export is bundled
with its verified bytes as `receipts/<enrollment-index>/`; the `binding.json`
identifies the entity and folder. Enrollment order is retained by the private
config. Captures across entities are sequential, not a global atomic point.

The bundle is encrypted to `receipts.tar.age`, fsynced and checksummed/read back
before a complete generation and durable last-success pointer are published.
Only this invocation's transient tmpfs workspace is removed after encryption/readback.
Failed/incomplete ciphertext remains quarantined on the restricted destination.
The private incomplete generation retains `capture-phase.json` with the last
started capture boundary, including when the child is killed. Per-business
boundaries record the business's one-based position in the private enrollment.
The file omits business identifiers, provider messages and credentials. A phase
records progress up to that boundary.
A normally caught child failure also writes `capture-failure.json` with a fixed
error category. A wrapped Drive failure records the fixed provider category and,
for access failures, the provider client's retryability flag when available.
These fields omit provider messages and receipt details. `capture-process.json`
records only child exit status or timeout and consumed CPU seconds;
a negative exit status identifies signal termination. Missing child failure
metadata may indicate abrupt process termination.
Temporary plaintext remains only in tmpfs until inspected or the container ends; a failed run never publishes it to persistent storage. No source file,
grant, retained generation or failed artifact is automatically pruned. Capacity
requires ongoing review under indefinite retention. Ciphertext checksum readback
proves local integrity, not off-device replication, decryptability or restoration.

`status` is local and requires no SQL/Drive credentials or decrypt identity.
Reuse approved DSM abnormal-termination email for nonzero exits. After approving
a dedicated Better Stack check-in and business recipient, inject its URL as
`TABULA_RASA_RECEIPT_BACKUP_HEARTBEAT_URL` and poll `status --config ... --notify`.
The shared payload-free heartbeat refuses redirects and sends failure for
unhealthy results. Check-in delivery failure also exits nonzero. Place missing-run
evaluation outside the NAS so a powered-off host cannot silently appear protected;
existing application/recurring-worker check-ins do not establish receipt coverage.
An already verified external NAS heartbeat may instead cover host-offline
alerts, paired with a separate credential-free receipt `status` timer and DSM
abnormal-termination email for receipt failures/staleness. Record its accepted
host-offline detection window and recipient handoff. Keep the existing heartbeat
URL and producer unchanged: host liveness does not prove receipt freshness or
that the receipt health timer itself ran. Use a dedicated receipt check-in when
that independent missed-health-run coverage is required.
Confirm actual failure and missed-check-in delivery, remediation and recipient
handoff using approved controlled cases before relying on the route. `verify`
checks historical ciphertext only and cannot send a healthy freshness check-in.
Missing, stale, failed, overdue, unmatched-lock, low-capacity and corrupt states
exit nonzero. A running capture also cannot send a healthy check-in. Freshness
uses the existing two-hour slot grace; twice-daily mode additionally becomes
stale at 20 hours since capture start. Changing any enrollment/policy/approval
or recipient bytes starts a new health namespace and cannot inherit success.

Use DSM abnormal-termination email for immediate failures. After approving a
dedicated existing-provider check-in and actual recipient, inject
`TABULA_RASA_RECEIPT_BACKUP_HEARTBEAT_URL` and poll `status --notify` on the
approved interval. This reuses the payload-free, redirect-refusing Better Stack
sender. Test failure, missed-run/NAS-offline and recovery recipient delivery;
an exit code or configured URL alone is not delivery evidence. The primary
operator inspects protected task/config/grant/capacity state, preserves partial
copies, repairs the cause and performs one controlled retry. When the stage
requires an alternate, verify the same handoff and independent key access for
that operator.

For an approved recovery rehearsal, verify the exact ciphertext generation,
decrypt with the separately held identity into an isolated encrypted directory,
and extract the tar with a safe path filter (`tarfile`'s `filter='data'`). Open
each `DocumentArchive` and verify every byte against its canonical size/hash,
then use the existing isolated Drive/PostgreSQL restore procedure below. Select
or import the matching canonical bookkeeping point per entity; an unrelated SQL
archive is not necessarily that point. Keep production callbacks and writers
blocked on recovery targets. The runner does not restore or mutate production.

Retain actual controlled-run, decrypt/byte-integrity, two-business isolation,
isolated restore and notification results privately and sanitized evidence in the
owning operational discussion. External beta and commercial acceptance remain
separate: Wednesday/Sunday captures cannot meet a 24-hour receipt RPO; choosing
twice-daily receipts alone does not improve the database RPO. Neither policy
establishes a full-service RTO, off-site survival or coordinated SQL/receipt point.
Measure duration, CPU/memory, growth and restore time against actual approved
production configuration before claiming achieved coverage.

### Incremental capture and cutover

For format 2, copy the protected legacy config to a new file. Add the JSON integer
`"format": 2`, remove `max_documents` and `temporary_directory`, and set
`max_capture_bytes` to the approved per-run budget for new bytes, including seed
bytes. Size the budget to admit the largest canonical receipt, within the
application's 20 MiB per-receipt limit. Keep the exact enrolled entity,
organization, profile and folder. Keep the same in-container archive path and
mount marker. Use the existing CPU, memory, PID and serialization controls.

Format 2 reads the complete canonical bookkeeping point for each enrolled entity,
including unlinked canonical documents. The encrypted business manifest preserves
document IDs, versions, filenames, Drive locators, and bookkeeping links.
Locators are used only for new bytes and must resolve in the enrolled folder with
the same canonical receipt identity and integrity metadata. A receipt's SHA-256
determines the byte version. A business can reuse its own verified ciphertext
for identical bytes. Different businesses, Drive bindings and age recipient sets
have separate object scopes. The runner rechecks the source connection and
canonical content before publishing a complete point.

The new store is under `receipt-bytes/production/<database-digest>/incremental`
on the existing archive mount. A private ciphertext index identifies the
encrypted per-business manifests and the encrypted objects they reference.
Capture and health read older ciphertext **referenced by the current point** for
integrity. They skip bytes from historical versions outside that point. Drive
transfer, encryption and additional object storage grow with new versions only.
The capture writes zero plaintext receipt files, pipes one bounded receipt at a
time to age, and holds canonical manifest metadata in memory. A no-change run
still reads canonical metadata, verifies current ciphertext and creates new
encrypted manifests.

1. Record the existing image ID, DSM capture and health definitions, Cloud Sync
   mappings, owner-only permissions, and legacy recovery point. Preserve the
   legacy config, archives, and key custody. Coordinate the test and eventual
   timer switch so two jobs do not fetch receipts concurrently. If moving the
   host archive directory, update every DSM capture and health bind source while
   preserving the in-container path and marker, then verify legacy status from
   the new mount. A host rename alone does not update DSM paths.
2. Qualify the reviewed image with `tests/tooling/nas_incremental_receipt_smoke.py`
   on the DS220j. Use the same hardening and resource controls as the capture
   task, with networking disabled and no production mounts, credentials or grant.
   Mount the script at `/app/validation.py` read-only and a fresh private directory
   on the NAS archive filesystem at `/benchmark` writable by UID 10001. Override
   the entry point with `python` and pass `/app/validation.py`. It compares two
   seed batches, a no-change capture, single-receipt replacements and another
   unchanged run after adding history. Record the image ID and the reported
   byte counts, elapsed time, peak memory and absence of plaintext receipt files.
   Separately measure current-inventory verification time at the largest
   expected current point and verify that capture and credential-free health
   fit their DSM windows.
3. Independently verify and preserve candidate NAS copies or previous generations.
   Decrypt prior tar archives in an isolated encrypted workspace with the offline
   identity. For Cloud Sync copies, stage read-only per-business directories
   with matching files named `<canonical-document-id>.bin`. Match each candidate
   to its canonical size and SHA-256, never by filename or folder alone.
   A protected JSON seed map maps canonical entity IDs to absolute private
   directories containing those files or a complete legacy `DocumentArchive`.
   Mount only the selected copy or archive directories read-only. The runner
   revalidates seed bytes against the canonical checksum before encrypting.
   A missing candidate falls back to the enrolled Drive source. A corrupt
   candidate stops the batch so the operator can reconcile it.
4. Run one controlled manual batch and inspect safe byte counts. Repeat after a
   `progress` result, which means the byte budget was reached before a complete
   point and leaves the old freshness timestamp intact. Fully verified objects
   survive interruption and will be reused. For a controlled manual session,
   add `--batches 4` to allow up to four consecutive batches at the same byte
   budget per batch. The session stops on the first complete point or failure.
   If all batches reach the budget, it reports progress and exits nonzero.
   Preserve the same approved seed map through the initial batches. A new policy
   may change the health namespace
   while retaining compatible objects. Preserve the config used for each
   retained point so it can be verified and materialized later.

   ```sh
   python -m scripts.nas_receipt_backup run --config /private/incremental.json --seed-map /private/seed-map.json --batches 4
   python -m scripts.nas_receipt_backup status --config /private/incremental.json
   python -m scripts.nas_receipt_backup verify --config /private/incremental.json --generation <exact-generation>
   ```

5. Materialize and restore a full point for each enrolled business in a private
   isolated target, then qualify an unchanged capture with zero downloads.
   Switch capture and health together only after verifying both and verifying
   notification delivery. The prior timer and config provide a rollback path.
   Preserve the existing Cloud Sync mappings and retained generations.

On a failed, interrupted or budget-limited run, the last-success pointer cannot
advance. A hash or object failure requires investigating the protected
ciphertext and recovering the exact retained copy from independently verified
custody. Avoid replacing ciphertext referenced by another retained generation
with newly randomized ciphertext. Confirm both the point lock and the shared
object-store lock are abandoned before removing either after an interruption.
Retain incomplete ciphertext for inspection. Scheduled attempts remain
once per slot. A controlled manual `run` can resume between slots.

### Incremental recovery and retention

Use the retained config and age identity offline. Materialize one business at
a time into a **new** directory whose parent is private, isolated and encrypted,
outside the archive mount. Select the one-based business position from the
enrollment order in that exact config.

```sh
python -m scripts.nas_receipt_backup materialize --config /private/incremental.json --generation <exact-generation> --business-position 1 --identity-file /offline/private/age-identity --output /isolated/private/recovered-receipts
```

This verifies the selected manifest, authenticates decryption and verifies
every restored receipt's canonical size and SHA-256 before publishing the
existing-format archive. You can recover a business with intact data even if
another business's manifest is missing or damaged. Whole-generation verification
checks all enrolled businesses. Use the archive's `bookkeeping.json` to identify
the matching DB point, then use [isolated Drive and PostgreSQL restore](#isolated-drive-and-postgresql-restore)
to confirm exact bytes and links. Repeat for each business. Keep age identities
out of capture and status jobs.

Retain every referenced object alongside its recovery indexes, encrypted
manifests, config and decrypt custody. A receipt removed from the current
inventory can still be referenced by earlier retained points. There is no
automatic garbage collection. Any separately approved retirement must inventory
references across **all** retained indexes in the object store, including
earlier policy configs and copied recovery points, before removing objects.
Preserve independent ciphertext replicas and test recovery from them.

Incremental capture uses the canonical ledger as the inventory. It does not
discover provider-side additions, replacements, moves or deletions for objects
already backed up under the recorded checksum. For out-of-band changes, freeze
receipt writes as needed, compare the selected Drive folder and exact canonical
locators using the existing explicit `manage_document_storage backup` dry run,
and verify discrepancies by size and SHA-256. Inspect unregistered and
unlinked receipts through the supported receipt workflow. Reconcile changed
bytes or moves with the canonical document and links through the owners of that
data, or restore the prior bytes to an isolated recovery folder if the change
was unintended. Preserve both versions and verified copies until custody and
links are confirmed. Rerun incremental capture after reconciliation.

## Private binding and verification

Use the existing external connections operator connection JSON format from [external
connections](../identity/CONNECTIONS_AND_CLAIMS.md), with exactly `environment`,
`provider` (`google_drive`), `organization_id`, `entity_id`, `profile_key`, `scope_key`
(receipt folder ID), `google_drive_oauth` and `google_drive`. Client/grant values stay
in this private file, not command-line arguments, browser DTOs, logs or Git. The
selected profile may differ from the canonical entity; the existing entity adapter
preserves that mapping.

Install normal API/PostgreSQL dependencies. Drive needs no
`requirements-object-storage.txt`. Apply the forward schema normally;
`0014_document_locations` retains prior locators without SQL receipt blobs.
Supply the approved private DB URL/TLS and connection-secret settings.

```powershell
python -m scripts.manage_document_storage verify --environment staging --input C:\private\drive-source.json
```

This verifies retained canonical metadata and exact provider bytes. It fails on
wrong ownership/scope, missing or disconnected connection, unavailable grant or
integrity errors. It creates no folders, grants, bookkeeping authority or files.

## Explicit byte backup

Approve the exact entity/source folder, DB binding, destination, private custody
and retention. Freeze entity bookkeeping/job/receipt writers while selecting and
copying the recovery point. Preserve original receipts and grants. The output
generation's parent directory must already exist and be private.

```powershell
python -m scripts.manage_document_storage backup --environment staging --input C:\private\drive-source.json --archive C:\private\receipt-generations\generation-001
```

For scheduled-protection rehearsals, use a private selector with the exact
environment, organization, entity, provider, profile and folder fields and
empty JSON objects for both `google_drive_oauth` and `google_drive`. Inject the
approved connection custody backend and key through the existing environment
configuration. Backup resolves the ledger's current reference through custody,
checks its scope before contacting Drive, and rechecks the connection and
canonical point before publishing the archive manifest. Freeze writers for the
coordinated point, including OAuth callbacks and direct Drive changes. Run
backup and archive verification for each explicitly enrolled business.

Dry-run verifies the source inventory and bytes and returns a safe plan hash and
counts without creating a directory. Review the exact private targets/limits,
then apply that plan with a retained operator decision hash:

```powershell
python -m scripts.manage_document_storage backup --environment staging --input C:\private\drive-source.json --archive C:\private\receipt-generations\generation-001 --apply --expect-plan <reviewed-plan> --approval-sha256 <private-decision-sha256>
```

Plans bind the actual DB fingerprint, private binding, connection revision,
canonical content and output directory. Changed inputs invalidate approval. Safe
progress counts identify verified copies. No receipt names/bytes or credentials
are printed. Partial files remain inspectable; nothing is pruned or rolled back.

```powershell
python -m scripts.manage_document_storage verify-archive --environment staging --input C:\private\drive-source.json --archive C:\private\receipt-generations\generation-001
```

Archive verification uses the canonical checksum, entity/provider/folder binding,
expected DB point and every byte's size/hash. It makes no Google calls, so an
unavailable/revoked source grant does not prevent verifying retained recovery
bytes. Missing/corrupt bytes, unsafe paths, wrong entities and incomplete manifests
block success. A checksum establishes integrity, not authenticity or custody.
For this offline command only, the binding's nonsecret environment/org/entity/
profile/folder fields may be reconstructed from the retained connection record
with empty `google_drive_oauth` and `google_drive` objects. Original tokens are
not required. Live verification and the recovery destination require valid grants.

## Isolated Drive and PostgreSQL restore

1. Obtain exact recovery-target/access/cost approval. Select the retained byte
   generation and corresponding DB point. Confirm the stage's authorized recovery
   operators and their working access using the [operator handoff
   procedure](../operations/INCIDENT_RESPONSE.md#ownership-severity-and-alert-intake).
   Preserve the original grants, folders, exports and archives. Source deletion
   requires separate approval.
2. Restore DB into a separate staging target using
   [the canonical DB recovery guide](../operations/DATABASE_RECOVERY.md). Keep app/job writers
   disabled and production callbacks/browser access blocked. Verify schema/audit
   recovery and actual target isolation. No bookkeeping authority is activated.
3. Prepare a separate approved managed Drive recovery folder/grant for the same
   entity/profile/org using existing restricted setup tooling. Grant read/write
   only to that target. Folder creation/consent remains an explicit operator step;
   the recovery command does not provision it. Retain original grant envelopes.
4. Supply that target's private connection JSON and recorded source/target DB
   fingerprints. The selected target DB must match its fingerprint and differ
   from the source. Production mode and the original Drive folder are refused.

```powershell
python -m scripts.manage_document_storage restore --environment staging --input C:\private\drive-recovery-target.json --archive C:\private\receipt-generations\generation-001 --source-database-sha256 <source-fingerprint> --target-database-sha256 <isolated-target-fingerprint> --revision <restored-drive-connection-revision>
```

The restored DB must exactly match the archive's complete canonical point before
copying. Fingerprints check bindings, not provider restore lineage; operator
verification must establish isolation. Dry-run checks archive integrity without
uploading or changing SQL. Original Drive files/grant are not read or required.

5. Apply with exact reviewed plan and approval hashes. Existing Drive upload
   identity/retry handling copies each canonical ID with preserved stored/original
   filenames and bounded uncertainty. Conflicting names/identities stop. Explicit
   recovery does not suffix names, overwrite files, delete duplicates or remove
   originals. Metadata, checksum/size and exact target bytes are verified before
   one SQL transaction promotes all locations and the restored Drive connection.
   Financial history and link rows stay intact. Old locators remain in
   `document_locations`; old encrypted grant files are retained.
6. A failed copy leaves original SQL locations authoritative and verified target
   files recoverable. Resume the same point/IDs; inspect changed metadata/grants
   rather than forcing approval. A lost promotion result is resolved by repeating
   dry-run: it verifies the installed target without recopying. Subsequent point
   checks permit only the expected document location/version changes; changed
   financial data/link ownership is a discrepancy.
7. Run `verify` against the recovered binding. Confirm IDs, links, exact bytes,
   two-entity isolation and authorized receipt workflows before considering
   application rebind/service promotion. commercial recovery agreement and live owner cutover retain their authority and
   human approval boundaries. Do not rewrite old cutover evidence or silently
   reactivate a stale Sheets source.

## Retention, evidence and stage handoff

No automatic expiry/pruning of archive generations, Drive originals, provider versions
or grant envelopes is introduced. Coordinate external release and customer lifecycle and
audit retention policy policy and exact target approval before irreversible cleanup.
Document actual loss/time bounds, remaining capacity/retention/access risks,
secret/encryption-key custody and the authorized operators' ability to execute the
runbook. Publish only sanitized status/counts, version/release and private evidence
hashes.

Native tests execute real isolated PostgreSQL snapshot clones with fake Drive API
boundaries, two entities and differing profile keys, linked/unlinked receipts,
offline source-grant failure, partial copy/restart, mismatched DB points and corrupt
or unsafe archives. Real Drive client tests cover exact names and bounded retries.

For approved real-Drive staging verification, provide a private JSON object with
`alpha` and `beta`; each has `source` and `target` objects containing `profile_key`,
`google_drive_oauth` and `google_drive` in the existing validated formats. The four
approved synthetic managed receipt folders must be distinct and initially empty.
Each entity's source/target profile key must match and start with `stage-`.
The grants must have permission to create/read synthetic receipts in those exact
folders. The harness constructs disposable org/entity bindings, uploads synthetic
receipts, backs them up, clones a disposable DB and restores into separate Drive
folders. It retains original/target files and prints sanitized results only.

```powershell
$env:TABULA_RASA_DRIVE_RECOVERY_STAGING_BINDING = 'C:\private\drive-recovery-drill.json'
$env:TABULA_RASA_ALLOW_DRIVE_RECOVERY_STAGING_DRILL = 'approved'
# Set TABULA_RASA_TEST_DATABASE_URL only to a disposable test database service.

python -m pytest tests/postgres/test_drive_document_recovery.py::test_real_drive_staging_exact_byte_backup_and_isolated_restore -q -s
```

Run from an approved isolated staging executor to establish new hosted evidence.
Use fresh synthetic folders for each run and retain any required evidence under
approved operator custody. Cleanup of retained artifacts requires separate
approval for the specific targets. [Receipt recovery
evidence](https://github.com/heathcote-advisory/Project_Tabula_Rasa/issues/338) records approved
hosted drill results; [operational readiness
verification](../operations/AUDIT_RECOVERY.md) tracks stage-specific remaining evidence.
A previous drill never authorizes a new run. Synthetic tests do not establish an actual
NAS schedule, managed PITR, continuous RPO, full-service RTO or commercial operator
acceptance.

Use [audit-aware recovery](../operations/AUDIT_RECOVERY.md) for provider capacity,
access, retention and protection checks. [Controlled cutover](../accounting/CUTOVER.md)
owns live bindings and activation. [Managed database recovery](../operations/DATABASE_RECOVERY.md)
covers coordinated restore and commercial recovery requirements.

Drive engineering acceptance needs no unused S3 provisioning. A completed
representative drill is not an operational backup schedule or comprehensive
recovery guarantee; keep observations, gaps and approvals in the owning issue.
