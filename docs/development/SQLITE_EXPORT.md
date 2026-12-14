# SQLite download compatibility

A new exporter should produce a **standalone, read-only catalog** that an
existing client can open without changes. Compare the extracted SQLite
database, not the ZIP bytes. This is a test contract only. It does not run
an exporter, connect to MySQL, or change downloads or publication.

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

## Run locally

Use Python 3.13 from the repository root. The tests use the standard library
and do not require Django setup. Start with small temporary fixtures:

```sh
python -m unittest -v apps.stats.tests.test_sqlite_export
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
