"""Build public catalog snapshots independently of the web application."""

from functools import partial


def extract_sqlite(destination, **source):
    """Build a new private SQLite file from the supplied MySQL source."""
    # Keep the driver optional for offline schema and writer tests.
    from scripts.catalog_export.mysql import read_snapshot
    from scripts.catalog_export.sqlite import build_sqlite

    return build_sqlite(destination, partial(read_snapshot, **source))
