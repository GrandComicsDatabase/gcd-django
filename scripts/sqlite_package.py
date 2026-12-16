"""Build one dated SQLite download in private staging, never on the site."""

import argparse
import json
import os
import shutil
import sqlite3
import tempfile
import zlib
from contextlib import contextmanager
from datetime import UTC, date, datetime
from hashlib import file_digest
from pathlib import Path
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from scripts.sqlite_export import convert

ARCHIVE = 'current_sqlite.zip'


def _sha256(path):
    with path.open('rb') as source:
        return file_digest(source, 'sha256').hexdigest()


def _identity(path):
    # A rename can leave an open file pointing at the previous snapshot.
    info = path.stat()
    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _snapshot(source, max_age_days):
    with ZipFile(source) as archive:
        members = archive.infolist()
        if len(members) != 1:
            raise ValueError('Expected one dated SQL member')
        name = members[0].orig_filename
    day = date.fromisoformat(name.removesuffix('.sql'))
    if name != f'{day}.sql':
        raise ValueError('Expected YYYY-MM-DD.sql at the root of the ZIP')
    age = (datetime.now(UTC).date() - day).days
    if age < 0 or (max_age_days is not None and age > max_age_days):
        raise ValueError(f'Unexpected snapshot age: {age} days')
    return str(day)


def _verify(path, snapshot, expected):
    # Reading to EOF also checks the ZIP member's CRC.
    with ZipFile(path) as archive:
        if archive.namelist() != [f'{snapshot}.db']:
            raise ValueError('Unexpected SQLite ZIP contents')
        (member,) = archive.infolist()
        if member.orig_filename != member.filename:
            raise ValueError('Unexpected SQLite ZIP member name')
        if member.compress_type != ZIP_DEFLATED or member.flag_bits & 1:
            raise ValueError('Expected an unencrypted DEFLATE member')
        with archive.open(member) as db:
            if file_digest(db, 'sha256').hexdigest() != expected:
                raise ValueError('SQLite ZIP failed readback')


def write_archive(db, path, snapshot, db_digest):
    """Compress one closed SQLite database and verify the member bytes."""
    # ZipFile.write knows the size of the closed DB and selects ZIP64.
    with ZipFile(path, 'x', ZIP_DEFLATED, compresslevel=1) as archive:
        archive.write(db, f'{snapshot}.db')
    _verify(path, snapshot, db_digest)


def _build(source, directory, snapshot, digest):
    db = source.parent / f'{snapshot}.db'
    convert(source, db)
    db_digest = _sha256(db)
    path = directory / ARCHIVE
    write_archive(db, path, snapshot, db_digest)
    receipt = {
        'snapshot': snapshot,
        'mysql_sha256': digest,
        'sqlite_sha256': db_digest,
        'zip_sha256': _sha256(path),
    }
    (directory / 'manifest.json').write_text(
        json.dumps(receipt, indent=2) + '\n', encoding='utf-8'
    )


def verify_existing(directory, snapshot, expected):
    """Require the source-specific receipt and verify the stored ZIP."""
    path = directory / ARCHIVE
    manifest = directory / 'manifest.json'
    if (
        directory.is_symlink()
        or manifest.is_symlink()
        or path.is_symlink()
        or not manifest.is_file()
        or not path.is_file()
    ):
        raise ValueError('Incomplete or linked staging release')
    receipt = json.loads(manifest.read_text(encoding='utf-8'))
    if (
        not isinstance(receipt, dict)
        or receipt.get('snapshot') != snapshot
        or any(receipt.get(k) != v for k, v in expected.items())
        or receipt.get('zip_sha256') != _sha256(path)
    ):
        raise ValueError('Existing release does not match this snapshot')
    _verify(path, snapshot, receipt.get('sqlite_sha256'))
    return receipt


@contextmanager
def staging(output):
    """Serialize local builders and clean up only their private workspace."""
    lock = output / '.sqlite-package.lock'
    lock.mkdir()
    try:
        with tempfile.TemporaryDirectory(dir=output) as temp:
            yield Path(temp)
    finally:
        lock.rmdir()


def run(source: Path, output: Path, max_age_days: int | None = None):
    """Return the staged archive path and whether it was newly built."""
    with staging(output) as temp:
        # Do not let rotation of current.zip mix two different inputs.
        pinned = temp / 'source.zip'
        initial = _identity(source)
        shutil.copyfile(source, pinned)
        snapshot = _snapshot(pinned, max_age_days)
        digest = _sha256(pinned)
        destination = output / snapshot
        build = not os.path.lexists(destination)
        if build:
            ready = temp / 'ready'
            ready.mkdir(mode=0o700)
            _build(pinned, ready, snapshot, digest)
        else:
            verify_existing(destination, snapshot, {'mysql_sha256': digest})
        if _sha256(source) != digest or _identity(source) != initial:
            raise ValueError('MySQL source changed during packaging')
        if build:
            if os.path.lexists(destination):
                raise FileExistsError(destination)
            ready.rename(destination)
        return destination / ARCHIVE, build


def main():
    """Run once against a completed public MySQL download."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Filtered public MySQL ZIP')
    parser.add_argument('output', type=Path, help='Private staging directory')
    parser.add_argument(
        '--max-age-days',
        type=int,
        help='Reject older snapshots (UTC calendar days)',
    )
    args = parser.parse_args()
    try:
        path, built = run(args.source, args.output, args.max_age_days)
    except (
        BadZipFile,
        EOFError,
        NotImplementedError,
        OSError,
        ValueError,
        sqlite3.Error,
        zlib.error,
    ) as error:
        parser.exit(1, f'Cannot package SQLite download: {error}\n')
    print(f'{"Built" if built else "Verified existing"} {path}')


if __name__ == '__main__':
    main()
