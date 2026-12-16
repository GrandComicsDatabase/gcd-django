# SQLite delta and fingerprint format v1

These are the byte-level rules for the **private** [delta codec](../../scripts/catalog_export/delta.py).
Use verified, closed SQLite catalogs only. No download, authorization or
publication is implied. See the [rehearsal](SQLITE_DELTA.md) for the CLI.

## What the three hashes mean

All digests use SHA-256 as 64 lowercase hexadecimal characters.

1. **Schema.** Serialize `[[encoding,user_version,application_id],tables]`.
   The three settings are SQLite PRAGMA results. The exact table map is
   [catalog_schema](../../scripts/catalog_export/parity.py): table names
   map to the primary key name, autoincrement flag, ordered column metadata,
   sorted foreign keys and named indexes with their key metadata. Include
   only the supported plain tables and indexes. Use Python 3.13
   `json.dumps` with sorted object keys, ASCII escaping and separators
   `, ` and `: ` (one space after each). No trailing newline.
2. **Content.** Start the digest with the 64 ASCII bytes of the schema
   hash, not its binary value. For each table in SQLite name order,
   append the compact JSON string of the table name and LF, even if
   empty. Append each full row as a compact JSON array and LF, in
   ascending integer primary-key order. Use column order, not field
   names. The primary key need not be the first column. Ignore SQLite
   page layout and internal sequence counters.
3. **Transfer.** Hash the entire finished ZIP as delivered. No fixed ZIP
   checksum follows from logical content; ZIP metadata alone can change
   the bytes. The trusted caller must bind this checksum and the logical
   endpoints to the selected release IDs and data contract.

Compact JSON means UTF-8, no BOM or extra whitespace, no Unicode
normalization, Python 3.13 JSON escapes with `ensure_ascii=False`, and
separators `,` and `:`. Use JSON null, text, signed 64-bit integers,
finite binary64 reals (Python float spelling, so `7.0` differs from
`7`), and `{"hex":"00ff"}` for blobs (lowercase pairs). No booleans,
nested values, unpaired surrogates or numeric coercion. The schema
encoding deliberately differs from the compact encoding for compatibility
with the offline proof.

## Archive and replay

Write one unencrypted ZIP, DEFLATE level 1, with exactly the following
two root members. ZIP64 is supported. The local reader also accepts
stored members. Member order and ZIP timestamps carry no meaning.

- `manifest.json`: compact object, keys in the order shown in the
  vector below, no trailing LF. Maximum 4 KiB uncompressed.
- `changes.jsonl`: compact `[table,key,row]` records, each terminated by
  LF. Sort by table then integer key; each pair occurs at most once.
  A non-null row is a full replacement including its matching key.
  A null row deletes an existing key, without retaining its old values.
  No changes means an empty member. The lab limits uncompressed data
  to 16 MiB per line (including LF) and 64 GiB for this member.

Verify the expected ZIP checksum first. Validate the schema and base
content. Always use a disposable copy. Remove all touched keys before
inserting replacements in one transaction so unique values can swap.
Derive SQL only from the verified base schema, never from patch text.
Disable cascades: transferred rows include the exact relationship changes,
including any historical missing parents. Require the target hash and
SQLite integrity before retaining the reconstructed file. A release
builder must independently compare it with the corresponding full export.

## Test vector

Both inputs use fresh databases with default settings:

```sql
CREATE TABLE link (value, story_ptr_id INTEGER PRIMARY KEY);
```

Base only: `INSERT INTO link VALUES (7,1),('gone',2);`.
Target only: `INSERT INTO link VALUES (7.0,1),('É' || char(10),3),(x'00ff',4),(NULL,5);`.

Expected manifest including the two content hashes:

```json
{"version":1,"schema":"a641a06a273f12fbbdbeb7415fd049b9110f98f810170b23218f849d800c3b57","base":"a3721b2f3d685c68fa6c37cb04fa7489f357cd5021b35beb562e824e663c23e6","target":"37b1f3b6f735603b24e95d1f82b27b2c1728cd5cec41aec14b5bc60c61312cc0"}
```

Expected changes (the last record also ends with LF):

```jsonl
["link",1,[7.0,1]]
["link",2,null]
["link",3,["É\n",3]]
["link",4,[{"hex":"00ff"},4]]
["link",5,[null,5]]
```

Run `python -m unittest apps.stats.tests.test_catalog_delta` to check
the [fixed bytes](../../apps/stats/tests/test_catalog_delta.py). A change to
the encoding needs a new version and a full baseline, not revised v1 hashes.
