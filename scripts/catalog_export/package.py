"""Stage one private SQLite ZIP directly from a synthetic MySQL snapshot."""

import json
import os
from datetime import UTC
from pathlib import Path

from scripts.catalog_export import extract_sqlite
from scripts.sqlite_package import (
    ARCHIVE,
    _sha256,
    staging,
    verify_existing,
    write_archive,
)


def stage_sqlite(output: Path, **source):
    """Return (archive, created) without publishing or replacing a release."""
    with staging(output) as temp:
        db = temp / 'catalog.db'
        observations = []
        rows = extract_sqlite(db, on_snapshot=observations.append, **source)
        (observed,) = observations
        snapshot = observed.astimezone(UTC).date().isoformat()
        directory = output / snapshot
        path = directory / ARCHIVE
        # Unlike a public input ZIP, a fresh snapshot has no upstream file
        # digest. Compare the actual database bytes even on same-day retries.
        receipt = {
            'snapshot': snapshot,
            'source': 'mysql-snapshot',
            'selection': 'gcd-support-31f288eb0/2026-12-01',
            'rows': rows,
            'sqlite_bytes': db.stat().st_size,
            'sqlite_sha256': _sha256(db),
        }
        if os.path.lexists(directory):
            previous = verify_existing(directory, snapshot, receipt)
            if previous.get('zip_bytes') != path.stat().st_size:
                raise ValueError('Incorrect or missing ZIP size')
            return path, False

        ready = temp / 'ready'
        ready.mkdir(mode=0o700)
        archive = ready / ARCHIVE
        write_archive(db, archive, snapshot, receipt['sqlite_sha256'])
        receipt['zip_bytes'] = archive.stat().st_size
        receipt['zip_sha256'] = _sha256(archive)
        (ready / 'manifest.json').write_text(
            json.dumps(receipt, indent=2) + '\n', encoding='utf-8'
        )
        if os.path.lexists(directory):
            raise FileExistsError(directory)
        ready.rename(directory)
        return path, True
