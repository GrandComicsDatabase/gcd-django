"""Independent public catalog selection, not wired to the live site."""

from functools import partial


def extract_sqlite(destination, **source):
    """Build a new private SQLite file from the local MySQL lab."""
    # Keep the driver optional for offline schema and writer tests.
    from scripts.catalog_export.mysql import read_snapshot
    from scripts.catalog_export.sqlite import build_sqlite

    return build_sqlite(destination, partial(read_snapshot, **source))
