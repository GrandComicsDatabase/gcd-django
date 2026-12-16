"""Run one private weekly SQLite build, verification and selection."""

import json
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

from scripts.catalog_export.recovery import pin, select_week, selected
from scripts.catalog_export.weekly import stage_week


class RunFailure(Exception):
    """Identify the failed step without including source values or secrets."""

    def __init__(self, stage):
        """Keep the original exception available only to the local caller."""
        super().__init__(stage)
        self.stage = stage


def run_once(root: Path, *, as_of, source, verify):
    """Build once from the isolated source and check the ZIP before selection.

    A failed switch may have already completed. Never retry automatically
    or manufacture a fresh release when a completed directory exists.
    """
    start = monotonic()
    stage = 'selection'
    try:
        prior = selected(root, now=as_of or datetime.now(UTC))
        stage = 'build'
        folder = stage_week(
            root,
            previous=prior.next_base if prior else None,
            as_of=as_of,
            **source,
        )
        stage = 'verify'
        target = pin(folder)
        receipt = json.loads((folder / 'manifest.json').read_text('utf-8'))
        verify(folder, receipt['rows'])
        stage = 'switch'
        choice = select_week(
            root,
            target,
            expected=prior.revision if prior else 0,
            now=as_of or datetime.now(UTC),
        )
    except (Exception, KeyboardInterrupt) as error:
        raise RunFailure(stage) from error

    release = choice.release
    links = release['deltas']
    return {
        'snapshot': release['snapshot'],
        'snapshot_at': release['snapshot_at'],
        'revision': choice.revision,
        'release_id': release['release_id'],
        'tables': len(receipt['rows']),
        'rows': sum(receipt['rows'].values()),
        'full_bytes': release['size_bytes'],
        'full_sha256': release['sha256'],
        'deltas': len(links),
        'delta_bytes': links[-1]['size_bytes'] if links else 0,
        'elapsed_seconds': round(monotonic() - start, 3),
    }
