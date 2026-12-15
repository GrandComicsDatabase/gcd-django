# Catalog extraction: selection rehearsal

The independent [reader](../../scripts/catalog_export/reader.py) selects
rows from one caller-owned snapshot and sends bounded batches to a
private writer. It has no command-line database access, credentials,
scheduler, network client or publication path. Do not connect it to the
site. The existing [offline converter](SQLITE_EXPORT.md) and
[delta experiment](SQLITE_DELTA.md) remain separate.

## Run the local checks

From the repository root with Python 3.13:

```sh
python -m unittest -v apps.stats.tests.test_catalog_reader
```

These tests run the selection queries against synthetic in-memory SQLite
tables with simulated MySQL metadata. They exercise mixed private and
public data, including overlapping numeric IDs, not MySQL execution
plans, native type conversion or live snapshot isolation.

## Selection contract

The [December 15 support script](https://github.com/GrandComicsDatabase/gcd-support/blob/31f288eb0f662e3dc4d8b4012899cd16e929ff18/scripts/gcd-export.pl#L20-L85)
defines the table groups and row predicates. The December 1, 2026 public
MySQL and SQLite downloads define the [pinned projection](../../scripts/catalog_export/columns.csv).
The CSV records the rule, ordered column names, MySQL column types,
nullability and primary keys. It contains no catalog rows. Names are
projected explicitly, never discovered from a model or table prefix.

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
An unresolved link does not establish a public use. Unlinked dictionary
terms have unknown provenance. Review these and any source redactions
before authorizing real data. Do not assume historical publication is
proof of eligibility.

## Reader boundary

- The future adapter must supply a dedicated, restricted, read-only
  consistent snapshot and an **unbuffered tuple cursor**. Calling
  `fetchmany` on a buffered driver does not bound its memory. No
  reconnects, per-table transactions or concurrent DDL. Check visibility
  of the full mapped schema before relying on metadata.
- Call `read_catalog(cursor, write_batch, batch_size=1000)`. Each call to
  `write_batch(table_name, rows)` receives native values in projection
  order, sorted by primary key. No dump-string unescaping. The returned
  counts include empty tables. Abort the complete candidate on any error.
- Validate native decimal, datetime, partial-date, escape and Unicode
  handling separately. Close the source transaction before index creation,
  compression, integrity checks and delta generation. The writer, snapshot
  adapter and release gating are not implemented by these tests.
- To change the projection, review the source DDL, support-script filters,
  approved public fields and independent matched output first. Compare
  every ordered field, type, key and rule. Update the CSV and its test pin
  together. Never accept new columns by refreshing the checksum alone.
