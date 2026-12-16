"""Build and select one weekly SQLite bundle from an approved local replica."""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from uuid import UUID

from scripts.catalog_export.mysql import READER
from scripts.catalog_export.reader import TABLES
from scripts.catalog_export.runner import RunFailure, run_once


def _verify(folder, counts):
    # The writer checks integrity and per-table counts. Reject empty core
    # tables even when the source itself returned those counts.
    if set(counts) != {table.name for table in TABLES} or any(
        counts[name] <= 0 for name in ('gcd_issue', 'gcd_series', 'gcd_story')
    ):
        raise ValueError('Incomplete catalog')


def main(argv=None):
    """Run once, using only explicit configuration and a password on stdin."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('output', type=Path, help='Existing private directory')
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--database', required=True)
    parser.add_argument('--server-uuid', type=UUID, required=True)
    parser.add_argument(
        '--approved-replica',
        action='store_true',
        help='Confirm approval of this isolated source and release policy',
    )
    args = parser.parse_args(argv)
    try:
        root = args.output.resolve(strict=True)
        if (
            not args.approved_replica
            or not args.output.is_absolute()
            or args.output.is_symlink()
            or not root.is_dir()
            or root.is_relative_to(Path(__file__).resolve().parents[2])
            or root.stat().st_uid != os.geteuid()
            or root.stat().st_mode & 0o077
            or not 0 < args.port < 65536
            or not re.fullmatch('[a-zA-Z0-9_]{1,64}', args.database)
            or sys.stdin.isatty()
        ):
            raise RunFailure('configuration')
        password = sys.stdin.readline().rstrip('\r\n')
        if not password:
            raise RunFailure('configuration')
        source = {
            'host': '127.0.0.1',
            'port': args.port,
            'database': args.database,
            'user': READER,
            'password': password,
            'replica_uuid': str(args.server_uuid),
        }
        report = run_once(root, as_of=None, source=source, verify=_verify)
    except RunFailure as failure:
        print(json.dumps({'status': 'failed', 'stage': failure.stage}))
        return 130 if isinstance(failure.__cause__, KeyboardInterrupt) else 1
    except (OSError, ValueError, RuntimeError):
        print(json.dumps({'status': 'failed', 'stage': 'configuration'}))
        return 1
    print(json.dumps({'status': 'passed', 'stage': 'complete', **report}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
