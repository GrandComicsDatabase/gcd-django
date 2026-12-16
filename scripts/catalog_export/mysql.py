"""Read one consistent InnoDB snapshot on a dedicated mysqlclient session."""

from datetime import UTC

import MySQLdb
from MySQLdb.cursors import SSCursor

from scripts.catalog_export.reader import TABLES, SelectionError, read_catalog


def read_snapshot(
    write_batch,
    *,
    host,
    port,
    user,
    password,
    database,
    batch_size=1000,
    on_snapshot=None,
):
    """Stream the projection once, closing the connection on every exit.

    Use only the restricted lab login. Never borrow a Django connection,
    retry a partial read, or keep the transaction open for index builds.
    """
    if host != '127.0.0.1' or type(port) is not int or not 0 < port < 65536:
        raise ValueError('Expected a loopback address and explicit lab port')
    with MySQLdb.connect(
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
        charset='utf8mb4',
        autocommit=True,
        connect_timeout=5,
        read_timeout=60,
        local_infile=False,
    ) as db:
        with db.cursor(SSCursor) as cursor:
            cursor.execute(
                'SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ, '
                'READ ONLY'
            )
            cursor.execute('SET SESSION lock_wait_timeout = 5')
            cursor.execute(
                'START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY'
            )
            cursor.execute(
                'SELECT CONNECTION_ID(), @@session.transaction_isolation, '
                '@@session.transaction_read_only, UTC_TIMESTAMP(6)'
            )
            [(session, isolation, readonly, observed)] = cursor.fetchall()
            if isolation != 'REPEATABLE-READ' or readonly != 1:
                raise SelectionError('Expected read-only repeatable read')
            if on_snapshot is not None:
                # Server observation, not a replication freshness guarantee.
                on_snapshot(observed.replace(tzinfo=UTC))

            # Hold shared metadata locks through preflight and extraction.
            # This does not block ordinary inserts, updates or deletes.
            for table in TABLES:
                cursor.execute(f'SELECT 1 FROM `{table.name}` LIMIT 0')
                cursor.fetchall()

            counts = read_catalog(cursor, write_batch, batch_size=batch_size)
            cursor.execute('SELECT CONNECTION_ID()')
            if cursor.fetchall() != ((session,),):
                raise SelectionError('Lost MySQL snapshot')
        db.rollback()
    return counts
