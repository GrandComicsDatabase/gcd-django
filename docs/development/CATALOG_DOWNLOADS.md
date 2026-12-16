# Weekly SQLite downloads for API v2

Downloads are **off by default**. There is no scheduled job or dependency
on the existing dump process. A maintainer can run the
[one-shot export](CATALOG_SELECTION.md#run-one-approved-weekly-export)
against a separate approved replica and make its verified selection
available to signed-in GCD users. Do not configure a rehearsal directory
as the source of public files.

## For client authors

1. Sign in to GCD and open `/download/`. Review the current license and
   crediting guidelines, check the separate box for automatic SQLite
   downloads and allow access. This applies to applications using that
   account, not to an individual token. A previous manual download does
   not opt you in. You can withdraw permission on the same page. A terms
   change stops transfers until you review and accept again.
2. Authenticate to the www API over HTTPS. Use the usual v2 token,
   Basic or session authentication. Do not include credentials in a URL.
   Discovery and metadata require authentication but not an active grant.
3. Poll metadata with `If-None-Match` and the most recent ETag. A
   `304` means the metadata is unchanged, not that a pending update was
   installed. The normal API request limits still apply. Neither polling
   nor HEAD on metadata counts as a download.
4. Use the full ZIP on first install. Save the release and content
   identities with the installed copy. On later polls, skip unchanged
   content. Use an ordered chain only from a verified matching base
   and only when the complete compatible chain costs fewer bytes than
   the full ZIP. Otherwise get the current full ZIP. Follow the
   [delta format](SQLITE_DELTA_V1.md) and [replay checks](SQLITE_DELTA.md).
5. Follow each advertised relative URL on the same HTTPS origin.
   Verify each ZIP's byte length and SHA-256 and stage it separately.
   Verify the resulting schema, SQLite integrity and logical content
   before replacing the installed copy. Keep the last good copy if any
   step fails. Never apply a partial chain to the active database.

| GET on the www API | Result |
| --- | --- |
| `/api/v2/downloads/` | Format list with a `metadata_url` per format. Initially SQLite only. |
| `/api/v2/downloads/sqlite/` | Current release metadata, full `download_url` and eligible `deltas`, oldest first. |
| `/api/v2/downloads/sqlite/download/?release_id=…` | That exact current full ZIP. |
| `/api/v2/downloads/sqlite/delta/?release_id=…&delta_id=…` | One retained patch listed by the current release. |

Use the enclosing **current** release ID, even for intermediate links.
Treat IDs as opaque. Transfers are GET-only; restart a failed file from
the beginning. Each eligible full or delta file counts as a separate
start, even if the client disconnects. A web SQLite download and all
API credentials on that account share the same `DOWNLOAD_DELTA` interval
in minutes. With a five-minute interval an eight-file catch-up takes at
least 35 minutes between the first and last start. A single weekly
update has no extra delay if the account is eligible.

- **401**: authenticate. **403 terms_required**: return to the website.
- **409**: the selection changed or a link expired. Recheck metadata.
- **429**: honor `Retry-After` in seconds. Recheck the chain before
  resuming. Do not switch to the full ZIP to bypass a cooldown.
- **503**: keep the installed copy. Retry later, not in a tight loop.

## For operators

First test the full and delta paths on isolated data. Confirm field
visibility, shared dictionary handling, legacy exceptions, source load,
license text and audit retention with the responsible maintainers.
Require a same-snapshot comparison before using a new real source.
The command checks read-only mode and privilege scope; it cannot
establish that the replica is current, complete or approved.

The following is an example **www settings override**, not a default:

```python
CATALOG_DOWNLOADS = {
    'root': '/private/catalog',
    'terms_version': 'example-v1',
    'terms_changed_at': '2026-12-01T00:00:00Z',
    'delivery': 'wsgi',
}
```

Use a new, never-reused version and the actual UTC change time whenever
licensing or crediting terms change. Update all workers together and
restart them when changing the configuration. Do not set this on MyComics
or in maintenance mode. With no configuration the API paths and separate
grant form are absent; existing manual downloads keep their original
behavior. There are no migrations or changes to API v1.

Keep files outside all public trees, including static files and media.
The operator writes to private storage. Give application workers only
read access to the selection, receipts and verified ZIPs, for example
via a read-only mount preserving the underlying file identities. Do not
copy the selection to a different filesystem, change file metadata,
replace a file in place or follow symlinks. Verification happens at
selection. At handoff the service checks the pinned receipts and the
file's inode, size and modification/change times, not a new hash of
several gigabytes. This requires trusted, immutable storage.

Choose **one** delivery mode:

- `'delivery': 'wsgi'` passes the verified open file to Django's
  `FileResponse`. Check the WSGI server's file handling, timeouts and
  worker utilization with a production-sized archive.
- Alternatively, **replace** the delivery setting with
  `'internal_url': '/_gcd_catalog/'` for a server configured to handle
  `X-Accel-Redirect`. The prefix must be internal only, map to the same
  private storage and serve only the requested dated ZIP. Do not allow
  direct requests, listings, ranges or caching. Test that an external
  request to that prefix fails and an authorized response returns
  exactly the advertised bytes. Without that server configuration the
  header alone does not deliver a file. No external redirect is used.

The `stats.Download` table records versioned grant/revoke decisions
(`api-v2:sqlite:consent:`) separately from API file starts
(`api-v2:sqlite:start:`). Both prefixes are followed by JSON. Do not
count the consent rows as downloads or remove a current revocation
while retaining an older grant. The legacy web format stays unchanged.
Grant changes and both kinds of SQLite starts lock the account row
during authorization and accounting, never during transfer.

Schedule the operator command outside the request path only after review.
Keep the last verified release for recovery and the ordered chain of at
most eight patches. Each expires 56 days after its initial publication.
Older files are not automatically deleted. Budget space, monitor
replica lag and failed runs, and preserve files still in use. Follow
the [rollback procedure](SQLITE_DELTA.md#rehearse-failure-and-rollback)
to revert to a verified full-only baseline. To suspend access, remove
the override and reload the www workers; do not delete any exports.
