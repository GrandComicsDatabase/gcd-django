# SQLite download compatibility

A new exporter should produce a **standalone, read-only catalog** that an
existing client can open without changes. Compare the extracted SQLite
database, not the ZIP bytes. The offline converter and packager below
are independent of the download site. Neither connects to a database
server, downloads a source, or publishes files to the site.

Use the **same source snapshot** for the reference and the new export.
A nearby date, a database that has since been migrated, or a fresh export
from the live site is not a control. Record the provenance of both inputs.
A backup of the reference can exercise the checker but cannot establish
that an exporter works.

## What must match

1. **Public scope.** Use the approved public selection, not every Django
   model or column. The reference defines the complete table and column
   set, including `django_content_type`, `stddata_*` and both taggit
   tables. No extra tables, columns, views, triggers or private rows.
   Do not export the whole production database and delete private data
   afterward. These tests check logical content, not unused file pages.
2. **Schema.** Match the encoding, application ID and user version, column
   names and order, declared types, nullability, defaults, integer primary
   keys, autoincrement declarations, foreign keys and actions. Match index
   names, uniqueness, origin, indexed columns, order and collation. Retain
   the single-column keys used by these releases. Unsupported constructs
   such as partial or expression indexes and explicit table collations
   require review, not silent omission.
3. **All data.** Stream both sides in primary-key order and compare every
   row, value and SQLite storage class. Preserve native IDs, timestamps,
   exact Unicode text, fractional pages, partial dates, issue numbers,
   flags, and the difference between NULL, empty text and zero. Match
   relationship rows even if multiple links lead to the same Issue.
   `gcd_biblio_entry` uses `story_ptr_id`, not `id`.
4. **Client reads.** Exercise Series/Publisher/language joins, Issues and
   variants, ordered Stories, linked credits through creator **names**,
   Issue credits, Story Arcs, reprints and keyword content types.
   These probes complement the exhaustive comparison; they do not replace it.
5. **File health.** Require a clean SQLite quick check on the pinned
   reference and an integrity check including indexes on the candidate.
   Reject journal, WAL and shared-memory sidecars. Do not depend on the
   client's ability to write to the catalog.

File hashes identify the **reference**, not equivalent exports. Page size,
insertion order, physical layout, SQLite internal tables (including sequence
counters), SQL formatting and compression need not match. Packaging,
distribution, speed and refresh scheduling are separate decisions.

## Reference releases

Both files use UTF-8, application ID 0 and user version 0. They have 79
catalog tables and 120 declared foreign keys. Index counts include 24
automatic indexes for unique constraints. Row counts exclude SQLite
internal tables.

| Snapshot | Columns | Indexes | Rows | Foreign-key violations |
| --- | ---: | ---: | ---: | ---: |
| 2026-11-15 | 682 | 353 | 30,865,984 | 12,432 |
| 2026-12-01 | 684 | 364 | 31,042,844 | 12,498 |

December adds `created` and `modified` to `gcd_series_bond` and has
11 more indexes. The figures are observations, not future quotas. Useful
checkpoints when investigating missing data:

| Table | 2026-11-15 | 2026-12-01 |
| --- | ---: | ---: |
| `gcd_series` | 234,352 | 234,688 |
| `gcd_issue` | 2,633,469 | 2,636,650 |
| `gcd_story` | 4,596,882 | 4,613,600 |
| `gcd_creator_name_detail` | 161,892 | 162,254 |
| `gcd_story_credit` | 12,203,282 | 12,252,977 |
| `gcd_issue_credit` | 1,359,236 | 1,364,052 |
| `gcd_reprint` | 1,579,167 | 1,584,640 |
| `gcd_story_story_arc` | 6,168 | 6,458 |
| `gcd_story_universe` | 104,513 | 107,405 |
| `taggit_tag` | 95,135 | 95,735 |
| `taggit_taggeditem` | 673,723 | 678,552 |

Both downloads already have relationships to missing parents. For example,
some `gcd_story_universe` rows reference absent Stories. A clean SQLite
integrity check is not the same as zero foreign-key violations. The tests
record the reference's `foreign_key_check` total. Exact foreign keys and
row-by-row equality must preserve **which** links are present, not just
that total. Do not silently drop or repair rows to make a check pass.
Any cleanup is a separate data decision.

## Build a local candidate

Use **only a trusted, already filtered public MySQL download**. Never use
a production backup or an arbitrary SQL file. The converter checks schema
compatibility, not the provenance or completeness of the selected rows.
It performs no redaction or second filtering pass. In particular, a global
`deleted = 0` filter would drop creator signatures in the reference files.

Run from the repository root with Python 3.13. Use a new path outside the
repository on a local filesystem that supports hard links. Allow room for
the database, temporary indexes and SQLite journal.

```sh
python -m scripts.sqlite_export /path/to/public.zip /path/to/candidate.db
```

The converter supports the October 16 and December 1, 2026 public MySQL
schemas. It expects a ZIP with one `.sql` member, MySQL 8 extended INSERTs,
UTF-8, backslash escapes and lines no larger than 4 MiB. It is not a general
SQL parser. It reads the ZIP twice without extracting it:

1. Check table boundaries and the SHA-256 of the reviewed table definitions.
   A schema change stops conversion. Review the changed declarations,
   indexes, public selection and tests before accepting another schema.
   Do not update the hash just to get past the check.
2. Translate the approved schema, bind the row values as SQLite parameters
   and create secondary indexes after loading. Check the new file with
   `quick_check`, close it and link it into place without overwriting an
   existing file. A failed conversion leaves no partial file at that path.

To match the official SQLite download, the converter folds CRLF line
endings to LF but preserves lone carriage returns. It stores the MySQL
`\Z` escape as a literal backslash and Z, not the ASCII SUB character.
The parity checks compare the stored text exactly, without normalization.

Use the December 1 MySQL ZIP and December 1 SQLite download together for
the comparison below. The October input and November SQLite download have
matching schemas, not matching data. Neither a cross-date comparison nor
a successful quick check proves export parity.

## Rehearse a packaged export

Use a private local staging directory outside the checkout and the site's
media tree. Create it first. Allow space for a temporary copy of the MySQL
ZIP, the database and its temporary files, and the compressed output.
The input must contain exactly one root-level `YYYY-MM-DD.sql` file.

```sh
python -m scripts.sqlite_package /path/to/public.zip /path/to/staging
```

For the December 1 snapshot, this runs the converter and produces:

- `2026-12-01/current_sqlite.zip`: one root-level `2026-12-01.db` member,
  compressed with DEFLATE using ZIP64 for large databases.
- `2026-12-01/manifest.json`: the snapshot date and SHA-256 hashes of the
  MySQL ZIP, SQLite database and SQLite ZIP. Keep this outside the archive.

The date comes from the SQL member, not the run date or file timestamp.
The ZIP uses the default SQLite storage name. The site's download view
uses `current.zip` as the browser filename for all formats. Do not replace
the MySQL ZIP or point staging at the site's dump directory.

The job reads the compressed member back to verify its CRC and SHA-256,
rechecks the source and then renames the completed directory into place.
A repeat verifies the existing package without reconverting. A conflicting
source for the same date, a corrupt or incomplete release, or a concurrent
run fails without replacing the previous output. The manifest checks
consistency, not source authenticity or parity with an official release.

### Preparing a weekly job

This command runs **once**. No scheduler, credentials, download or
publication step is included. A weekly run needs a fresh, completed,
publicly filtered MySQL ZIP from an approved upstream process. Running
the converter more often cannot create fresher data.

For example, a future weekly job could run from the checkout after the
upstream export succeeds, accepting only the last seven UTC dates:

```sh
python -m scripts.sqlite_package /path/to/current.zip /path/to/staging \
  --max-age-days 6
```

Omit the age limit for historical rehearsals. Future snapshots are always
rejected. Log the exit status and the `Built` or `Verified existing` result.
Investigate nonzero exits before retrying. If a killed process leaves
`.sqlite-package.lock` in staging, first confirm no job is active. Only
then remove the empty lock directory. Keep older releases until a retention
and rollback policy is agreed.

Before scheduling or publishing, confirm upstream timing, storage and
alert ownership, and who will approve releases. Extract the staged member
into an empty directory and run the same-snapshot parity checks below.

## Run the checks locally

Use Python 3.13 from the repository root. The tests use the standard library
and do not require Django setup. Start with small temporary fixtures:

```sh
python -m unittest -v apps.stats.tests.test_sqlite_export \
  apps.stats.tests.test_sqlite_values apps.stats.tests.test_sqlite_converter \
  apps.stats.tests.test_sqlite_package
```

Keep downloads outside the repository. Use only closed, static files, not
a mounted live database. The checker opens inputs read-only and immutable.
To check just an extracted reference, set only the first variable:

```sh
GCD_SQLITE_REFERENCE=/path/to/2026-12-01.db \
python -m unittest -v apps.stats.tests.test_sqlite_export
```

To validate a new export, set both variables to **different files**:

```sh
GCD_SQLITE_REFERENCE=/path/to/2026-12-01.db \
GCD_SQLITE_CANDIDATE=/path/to/candidate.db \
python -m unittest -v apps.stats.tests.test_sqlite_export
```

A skipped candidate test is **not** export parity. The comparison stops
at the first difference and reports the table and, for data, the position
in primary-key order. Check the snapshot identity before investigating a
difference. Expect a full scan of both files, not a sample.

To admit a new official reference, independently verify its source, review
schema and filtering changes, then add its uncompressed SHA-256 and measured
totals to [the release list](../../apps/stats/tests/test_sqlite_export.py).
Review any changed probe values by release. Never use a candidate to set
its own expectations.
