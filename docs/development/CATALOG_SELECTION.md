# Catalog extraction: MySQL to SQLite rehearsal

The independent [extractor](../../scripts/catalog_export/__init__.py)
streams a read-only snapshot of a **synthetic local MySQL database** into
a private SQLite file. There is no intermediate SQL dump, site connection,
scheduled job, ZIP publication or API route. The [offline converter](SQLITE_EXPORT.md)
and [delta experiment](SQLITE_DELTA.md) remain separate.

## Run the local checks

From the repository root with Python 3.13, no services required:

```sh
python -m unittest -v apps.stats.tests.test_catalog_reader apps.stats.tests.test_catalog_sqlite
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
