# SQLite delta rehearsal

This offline experiment takes two **finished public SQLite exports** in
chronological order. It does not extract live data, modify the downloads,
publish files, schedule a job or change any client. Use only trusted local
inputs. See [SQLite download compatibility](SQLITE_EXPORT.md) for the full
export contract.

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

## Weekly update model

Each successful weekly release would keep one current full download and
offer a patch from the prior compatible release. The local planner uses
the last eight entries of a chronological history. It returns an empty
list for current content, a chain for a reachable target, or `None` when
a full download is needed. No files are pruned by this experiment.

A client should retain its last verified copy on any error. Checksums
in this rehearsal detect mismatches; they do not establish who published
a patch. A real download service still needs trusted release metadata,
access controls, retention, rollback and tests with consecutive weekly
exports. Do not extrapolate a weekly patch size from a longer interval.
