"""Rehearse a weekly row delta between two offline public SQLite dumps."""

import argparse
import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from time import monotonic
from zipfile import ZipFile

from scripts.catalog_export.delta import Delta, apply_delta, build_delta
from scripts.catalog_export.parity import compare

__all__ = ['Delta', 'apply_delta', 'build_delta', 'main', 'plan_updates']


def plan_updates(installed, latest, history):
    """Select contiguous weekly deltas, or None for a fresh full download."""
    if installed == latest:
        return []
    chain = []
    for delta in history[-8:]:
        if delta.base == installed and delta.base != delta.target:
            chain.append(delta)
            installed = delta.target
            if installed == latest:
                return chain
    return None


def main():
    """Build, apply and independently compare a pair of local releases."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('directory', type=Path, help='New private directory')
    parser.add_argument(
        '--full-zip', type=Path, help='Compare with a ZIP of the exact target'
    )
    args = parser.parse_args()
    args.directory.mkdir(mode=0o700)
    patch = args.directory / 'delta.zip'
    result = args.directory / 'rebuilt.db'
    start = monotonic()
    delta = build_delta(args.base, args.target, patch)
    built = monotonic()
    print(json.dumps(asdict(delta)), flush=True)
    size = patch.stat().st_size
    print(f'Delta bytes: {size:,} in {built - start:.2f}s', flush=True)
    apply_delta(args.base, patch, result, delta.sha256)
    applied = monotonic()
    print(f'Rebuilt in {applied - built:.2f}s; checking parity', flush=True)
    compare(args.target, result)
    print(f'Full parity passed in {monotonic() - applied:.2f}s', flush=True)
    if args.full_zip:
        with ZipFile(args.full_zip) as archive, args.target.open('rb') as db:
            (member,) = archive.infolist()
            with archive.open(member) as stream:
                digest = hashlib.file_digest(stream, 'sha256').digest()
            if digest != hashlib.file_digest(db, 'sha256').digest():
                raise ValueError('Full ZIP does not contain the target')
        full = args.full_zip.stat().st_size
        print(
            f'Full ZIP: {full:,} bytes; saved {full - size:,} bytes '
            f'({1 - size / full:.2%})'
        )


if __name__ == '__main__':
    main()
