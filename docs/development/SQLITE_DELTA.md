# SQLite delta rehearsal

The offline command takes two **finished public SQLite exports** in
chronological order. It does not extract live data, modify the downloads,
publish files, schedule a job or change any client. Use only trusted local
inputs. See [SQLite download compatibility](SQLITE_EXPORT.md) for the full
export contract and the [v1 format](SQLITE_DELTA_V1.md) for fixed test
vectors. The [weekly lab](#weekly-lab) also builds the full ZIP.

## Run it

Use Python 3.13 from the repository root. Choose a new private directory
outside the checkout. Allow space for another database, the temporary
journal and the compressed patch. Do not use open databases.

```sh
python -m unittest -v apps.stats.tests.test_sqlite_delta
python -m apps.stats.tests.sqlite_delta /path/older.db /path/newer.db \
  /path/new-rehearsal --full-zip /path/newer.zip
```

The optional full ZIP must contain one member, byte-identical to the
newer database. For a like-for-like measurement, use the same DEFLATE
level (1) as the offline SQLite packager. Without a ZIP the command still
verifies parity and reports delta bytes. Compare **compressed** file sizes:
`1 - delta_bytes / full_zip_bytes`. This measures file traffic for one
successful update, excluding headers, retries and metadata requests.

A successful run leaves `delta.zip` and `rebuilt.db` in the new directory.
A file on disk is not a passing result: require exit zero, the parity
message and (when supplied) the full ZIP check. Keep these data files
out of source control.

## What the experiment checks

1. Refuse incompatible schemas. Compare every table in integer primary-key
   order, including links with no modification timestamp. A row missing
   from the newer public snapshot is a deletion, regardless of why it
   disappeared. Do not infer public visibility from a flag.
2. Stream one JSON line per change: table, key and either a full replacement
   row or a null deletion marker. The manifest identifies the schema and
   both logical endpoints. Fingerprints cover the schema, table names and
   ordered typed rows, not SQLite page layout or internal sequence counters.
   Blobs use tagged hex; the archive contains no executable SQL.
3. Check the ZIP checksum and the installed content. Apply only to a private
   copy. Remove all touched keys before inserting replacements so unique
   values can swap. Do not cascade deletes or silently repair orphan links.
4. Check the resulting logical fingerprint and SQLite integrity, then
   independently compare every table, index, relationship declaration,
   row, value and storage class against the new full export.

## Weekly lab

Use the [weekly builder](../../scripts/catalog_export/weekly.py) only
with the [isolated synthetic source](CATALOG_SELECTION.md#stage-a-full-zip-in-the-lab).
Run the controlled-clock tests without MySQL:

```sh
python -m unittest apps.stats.tests.test_catalog_delta apps.stats.tests.test_catalog_weekly
```

For a lab run, pass an existing private directory outside the checkout,
the previous **weekly** directory (not a standalone full package), a
timezone-aware simulated publication time and the lab reader options:

```python
from scripts.catalog_export.weekly import stage_week

bundle = stage_week(private_root, previous=previous_bundle,
                    as_of=release_time, **reader_options)
```

Use `previous=None` for the first run or an explicit full-only reset.
The source observation date in UTC names the directory. It contains
`current_sqlite.zip`, the extraction receipt `manifest.json`, the private
index `release.json` and up to eight `delta-<id>.zip` files. Do not serve
the directory or either JSON file. A gap other than seven days or a
change to the schema, selection, fingerprint or delta version starts a
full-only chain. Backwards dates and existing destinations are errors.

For compatible weeks the builder replays the new patch on a private copy
and compares it against the new packaged database. It checks carried
patches against their sizes, hashes and logical endpoints. Any failure
stops staging before the final directory rename. It never replaces an
earlier bundle or quietly drops a failed patch.

Read the new index with `eligible_deltas(release, now=clock)`. Links
expire exactly 56 days after first simulated publication, even if no
new bundle is built. Given verified release records,
`plan_updates(installed, latest, now=clock)` returns an empty list for
matching compatible content, the required patches for a cheaper complete
path, or `None` for a full ZIP. Pass `installed=None` on first use.
No-op links advance the release ID without a download. Invalid metadata
is an error. Retention limits the new bundle and eligible transfers;
older private directories are not deleted.

A client should retain its last verified copy on any error. Checksums
in this rehearsal detect mismatches; they do not establish who published
a patch. The optional [API v2 download service](CATALOG_DOWNLOADS.md)
requires trusted storage and authenticated access. Test consecutive weeks,
cleanup and recovery before rollout. Do not extrapolate a weekly patch
size from a longer interval.

## Rehearse failure and rollback

Run the [selector](../../scripts/catalog_export/recovery.py) in a separate
private lab directory on a local filesystem. Never expose that directory
or use one configured for delivery. Switching a selection in a configured
directory immediately changes the files available through the API.
Run `python -m unittest apps.stats.tests.test_catalog_recovery` to test
it with disposable fixtures.

```python
from scripts.catalog_export.recovery import pin, select_week, selected
from scripts.catalog_export.weekly import stage_week

prior = selected(private_root, now=release_time)
expected = prior.revision if prior else 0
base = prior.next_base if prior else None
bundle = stage_week(private_root, previous=base, as_of=release_time,
                    **reader_options)
target = pin(bundle)
choice = select_week(private_root, target, expected=expected, now=release_time)
```

Keep the original target (date and hashes of both receipts) and expected
revision for retries. A selection is separate from building a directory.
The selector checks the full ZIP, logical database identity, patch bytes
and chain before replacing one private `.sqlite-selection.json` file.
It does not choose the newest directory automatically. `selected()`
returns a metadata view with expired links removed. It does **not** read
large ZIPs again or authorize their transfer.

| Interruption | Next step |
| --- | --- |
| No finished bundle | Keep the prior selection. Resolve the error, then start a fresh snapshot. Never resume a partial read. |
| Complete bundle, switch failed or acknowledgment lost | Retry only `select_week` with the same target, expected revision, operation and current clock. It verifies the bytes again. An already completed switch keeps its revision and original expiry times. |
| Worker exited leaving `.sqlite-package.lock` | Inspect the worker, lock, staging files and selected revision. New writes are blocked. Never automatically clear a lock, discard files or force a stale write. |
| Damaged data, mismatched receipt or unexpected revision | Stop and investigate. Do not substitute another bundle or recreate the selection file. |

For an approved rollback, pass the **previously selected** target to
`select_week` with `rollback=True`, the current revision and clock.
Only the prior full is eligible. The selector verifies it again, hides
all deltas and sets `next_base=None`. It does not edit or delete the saved
bundles. The next selection must be full-only and newer than the rolled
back release. If an invalidated candidate already occupies that date,
wait for a fresh later snapshot. Never reuse the abandoned chain.

The process-exit tests cover atomic local rename, not durability after
power loss, multi-host locking, privacy withdrawal or live delivery.
