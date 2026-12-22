# Catalog extraction: MySQL to SQLite rehearsal

The independent [extractor](../../scripts/catalog_export/__init__.py)
streams one read-only MySQL snapshot into a private SQLite file or a
verified, dated SQLite ZIP. No intermediate SQL dump is required. The
default rehearsal uses a disposable synthetic database. A separate
operator command supports an explicitly approved, read-only replica.
Neither command installs a schedule, configures the site or replaces
the existing dumps. The [offline converter](SQLITE_EXPORT.md) still
accepts a completed public MySQL ZIP.

Before enabling the [API v2 download service](CATALOG_DOWNLOADS.md),
review the consent rules, delivery configuration and rollback procedure.

## Run a private export rehearsal

The [command](../../apps/stats/tests/catalog_rehearsal.py) calls the
[one-shot runner](../../scripts/catalog_export/runner.py) twice in a
new local lab. It cannot accept database settings, connect to the site,
schedule work or publish a release. Use Python 3.13 with `mysqlclient`,
a local Docker Unix socket and an already cached `mysql:8.0` image.
Choose a **new** directory under an existing private parent outside the
checkout and any web-served tree. Use the same path for both commands:

```sh
python -m apps.stats.tests.catalog_rehearsal --check-only /private/path/new-run
python -m apps.stats.tests.catalog_rehearsal /private/path/new-run
```

The optional first command checks the path, 64 MiB of free staging
space, SQLite support, pinned definitions, driver and local image.
It creates neither a directory nor a container. This is a minimum for
the tiny fixture, not a full catalog capacity check. The second command
repeats those checks, creates a private directory and starts a disposable
MySQL container. It takes two real snapshots, simulating only the week
between them. A single fixture Story title changes between snapshots.

Each build compares the packaged database with the expected table set,
rows and types before selecting it privately. Expect two dated bundles:
the first full-only, the second containing another full and one verified
delta. The [private selection](SQLITE_DELTA.md#rehearse-failure-and-rollback)
and finished bundles remain for inspection. Do not publish them.

Read the single JSON result on stdout. Require exit zero and
`status: ready` for preflight, or exit zero, `status: passed` and
`stage: complete` after the full rehearsal and lab teardown. The report
includes the run ID, simulated dates, revisions, table and row counts,
full ZIP sizes and hashes, latest patch sizes and elapsed seconds.
For a failed run, use `stage` and `next_action` to investigate. A switch
error can occur **after** the selection changed. Inspect the saved state
instead of retrying blindly. Never clear a lock automatically. A fresh
rehearsal always needs a different output directory.

## Run one approved weekly export

Do not run the [operator command](../../scripts/catalog_export/export.py)
on the site database. Confirm the selection rules, privacy checks,
source version, load limits and delivery policy first. Verify the
results independently at the same read point before enabling delivery.

1. Provision an isolated MySQL 8 replica on `127.0.0.1` with both
   `read_only` and `super_read_only` enabled. Record its server UUID
   independently and check replication health and lag before each run.
   A read-only server flag does not establish freshness.
2. Use a dedicated `catalog_reader` login with **only** direct
   table-level `SELECT` grants on the 79 mapped tables. No roles,
   database-wide grants, grant options or extra privileges. Keep its
   password in an operator-only file outside the output tree. No
   credentials come from Django or command-line arguments.
3. Create an empty, private directory owned by the operator (mode
   `0700`) outside the checkout, site media and web root. Use the same
   directory for subsequent weeks. Reserve space for previous releases,
   the new bundle, uncompressed base, target and replay, and SQLite
   temporary files. Do not use the synthetic lab's 64 MiB estimate.
4. With Python 3.13 and `mysqlclient`, substitute the approved
   replica settings and secret file below. The command reads one
   password line from standard input; interactive input is refused.
   If the source contains [unlinked tags](#review-unlinked-tags),
   supply the private review file as well.

```sh
python -m scripts.catalog_export.export /private/catalog \
  --approved-replica --port 13306 --database catalog_replica \
  --server-uuid 00000000-0000-0000-0000-000000000000 \
  < /private/credentials/catalog-reader
```

The reader checks the instance, database, read-only flags and exact
MySQL 8 grant set before and after streaming. Unknown grant syntax
fails closed. SQLite integrity checks, full ZIP readback, delta replay
when applicable, and nonempty Series, Issue and Story counts must
succeed before the private selection changes. If delivery is configured
to read that directory, a selection change makes the release available.
Keep rehearsals in a separate directory.

Require exit zero and JSON `status: passed`, `stage: complete`.
Otherwise inspect the reported stage and private files; a `switch`
failure can occur after the selection changed. Never automatically retry,
delete a lock or overwrite a dated release. An external scheduler can
invoke this command once a week after approval. Monitor failures,
stale output and disk usage separately. Expiry removes download
eligibility; this command does not prune old directories.

## Run the local checks

From the repository root with Python 3.13, no services required:

```sh
python -m unittest -v apps.stats.tests.test_catalog_reader \
  apps.stats.tests.test_catalog_sqlite apps.stats.tests.test_catalog_package \
  apps.stats.tests.test_catalog_runner apps.stats.tests.test_catalog_export
```

These tests cover selection with simulated metadata, native value
conversion, schema validation and staging failures. For the **opt-in**
integration suite, use a local Unix-socket Docker context with
`mysql:8.0` already cached and Python with `mysqlclient` installed:

```sh
python -m unittest -v apps.stats.tests.catalog_mysql
```

The [lab](../../apps/stats/tests/catalog_mysql_lab.py) starts one new
container with a temporary in-memory data directory, a random loopback
port and disposable credentials. It never uses Compose, host data
mounts, a settings file or an existing server. The fixture administrator
creates the tables and synthetic rows. A separate account has only
`SELECT` on the 79 mapped tables. The suite removes its own container
and test outputs when it exits. No test database is left running.

The [tests](../../apps/stats/tests/catalog_mysql.py) call
`extract_sqlite(destination, **reader_options)` with a new private
destination and the lab's restricted connection details. They check
every expected row and storage type, including non-public exclusions.
A second connection commits a Story edit after the first batch. Only
the next export sees it. Other tests reject unrelated reads, writes,
non-loopback hosts, a new source column and a private-only keyword.
Interrupting either the source or the sink must leave no candidate.

## Stage a full ZIP in the lab

Use the opt-in test above for an end-to-end rehearsal. It calls
[`stage_sqlite(output, **reader_options)`](../../scripts/catalog_export/package.py)
with the lab's restricted account, then extracts the packaged database
and compares all 79 tables with the synthetic fixture. Use an existing
private staging directory outside the checkout and site media tree.
The function returns the archive path and whether it was newly built.

- `YYYY-MM-DD/current_sqlite.zip` contains only `YYYY-MM-DD.db`.
  MySQL reports UTC just after opening the snapshot. This labels the
  file; it does not establish replication lag or source freshness.
- `YYYY-MM-DD/manifest.json` stays outside the ZIP. It records the
  source kind, selection version, date, per-table counts, sizes and
  SHA-256 hashes of the SQLite file and archive. The manifest and weekly
  release record both preserve the UTC observation in `snapshot_at`.
  This is distinct from the bundle's `published_at` timestamp and the
  subsequent selection time. There is no source ZIP.
- After the MySQL session closes, the writer finishes the database.
  The shared ZIP writer uses DEFLATE with ZIP64 support and reads back
  the member to verify CRC and SHA-256. Only then does a directory
  rename expose both files in private staging.

Both packaging paths use the same local `.sqlite-package.lock`. A direct
retry must extract again: the date alone cannot identify database content.
It reuses a verified match without replacing it and rejects changed bytes,
linked or incomplete outputs, and conflicting input types. On error inspect
the failure; never remove the lock while another builder is active.

`stage_sqlite` builds the full package only. The separate
[weekly lab](SQLITE_DELTA.md#weekly-lab) wraps it to build a compatible
prior-week patch, replay it against the full target and retain up to
eight eligible links. Neither function schedules or publishes releases.

## Selection contract

The [December 15 support script](https://github.com/GrandComicsDatabase/gcd-support/blob/31f288eb0f662e3dc4d8b4012899cd16e929ff18/scripts/gcd-export.pl#L20-L85)
defines the table groups and row predicates. The December 1, 2026 public
MySQL and SQLite downloads define the [pinned projection](../../scripts/catalog_export/columns.csv).
The CSV records the rule, ordered column names, MySQL column types,
nullability and primary keys. It contains no catalog rows. Names are
projected explicitly, never discovered from a model or table prefix.
The reader also accepts the specific indexed `gcd_publisher.sort_name`
column added by migration 0078. It does not include that new field in
the December SQLite projection.

| Rule | Tables | Rows |
| --- | ---: | --- |
| all | 44 | All, including creator signatures, Series bonds, tag names and content types. |
| active | 33 | Only rows with `deleted = 0`, including received awards. |
| dates | 1 | Dates referenced by birth or death ID on any source creator, including deleted ones. |
| tags | 1 | Tag links excluding content types with app label `mycomics`. |

Filter dates against the original snapshot, not the already filtered
creator output. Keep issue-only reprints, original keys, known missing
parents and empty award recipients. Never cascade deletions through
links during export. The key for `gcd_biblio_entry` is `story_ptr_id`.

The new reader adds **stop conditions**, not new row filters. Abort on
unreviewed generic target types, partially null award recipients, or a
keyword used by MyComics without a link to an active public record.
An unresolved link does not establish a public use. Review any source
redactions before authorizing real data.

### Review unlinked tags

The reader checks for tags with no `taggit_taggeditem` rows in **each**
source snapshot, even when there are no MyComics links. A tag may have
lost its last link since the previous week. Its origin is unknown, and
past publication does not establish that it is safe to include.

By default, any such tag stops the build before the first batch. To keep
explicitly reviewed terms, add
`--reviewed-unlinked-tags /private/credentials/reviewed-tags.sha256` to
the operator command. Use a private, operator-owned file (mode `0600`)
outside the output directory, with an absolute path and no symlinks.
Record one lowercase SHA-256 digest per line. For **each approved row**
from the source, compute it as follows:

```python
import hashlib
import json

term = json.dumps(
    [tag_id, name, slug], ensure_ascii=False, separators=(',', ':')
)
digest = hashlib.sha256(term.encode('utf-8')).hexdigest()
```

Use the integer ID and exact name and slug. Let the weekly job read the
file but never populate or update it automatically from a dump
or a failed build. A new or renamed unlinked term requires fresh review.
Approval cannot override the private-only check. No rows are silently
dropped, and a failed check leaves the previous selection in place.

## Snapshot and output

1. The [adapter](../../scripts/catalog_export/mysql.py) requires
   `127.0.0.1` and an explicit port. It uses one dedicated read-only
   InnoDB transaction with a consistent snapshot at repeatable read.
   Zero-row reads hold shared metadata locks before schema preflight;
   ordinary edits may continue. Coordinate DDL separately. Do not run
   migrations or change grants during extraction.
2. The [reader](../../scripts/catalog_export/reader.py) uses an unbuffered
   tuple cursor. Each batch contains at most 1,000 rows by default, in
   primary-key order. The limit is rows, not bytes. Counts include empty
   tables. Never resume or reconnect halfway through a snapshot.
3. The [writer](../../scripts/catalog_export/sqlite.py) binds native
   values. Keep numeric affinity by binding decimal text; retain six
   fractional digits on `datetime(6)` and none on `datetime`. Leave
   partial dates as text. Fold actual CRLF to LF and map U+001A to
   literal `\Z`. Never interpret literal backslashes as SQL escapes.
4. Close MySQL before building secondary indexes. Require matching
   per-table counts and SQLite integrity. Preserve known orphan links
   for review. Link the finished file without replacement in the same
   private directory; reject existing files and SQLite sidecars.

[schema.json](../../scripts/catalog_export/schema.json) contains only
ordered table declarations from the reviewed December public MySQL
archive, not table data. Its normalized SHA-256 must match the December
schema pinned by the offline converter. Never execute source-provided
DDL. To change either mapping, review the new public definitions, support
script and independent expected output first. Compare every field, rule,
key and index. Never accept new columns by refreshing a checksum alone.

These checks do not authorize real source access or demonstrate
production performance. A public dump has already lost excluded rows;
it cannot stand in for the unfiltered input when testing selection.
