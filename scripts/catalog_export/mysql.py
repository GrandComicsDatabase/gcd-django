"""Read one consistent InnoDB snapshot on a dedicated mysqlclient session."""

from datetime import UTC

from scripts.catalog_export.reader import TABLES, SelectionError, read_catalog

READER = 'catalog_reader'


def check_replica(cursor, database, replica_uuid):
    """Require the approved read-only instance and direct table grants."""
    cursor.execute(
        'SELECT @@global.server_uuid, @@global.read_only, '
        '@@global.super_read_only, DATABASE(), CURRENT_USER()'
    )
    [(server, readonly, strict, schema, account)] = cursor.fetchall()
    user, _, host = account.partition('@')
    if (
        (server, readonly, strict, schema) != (replica_uuid, 1, 1, database)
        or user != READER
        or not host
        or '`' in host
    ):
        raise SelectionError('Expected the pinned read-only source')

    # Require the complete direct grant set. Extra privileges, roles,
    # grant options and unknown grant syntax all require operator review.
    subject = f'`{READER}`@`{host}`'
    expected = {f'GRANT USAGE ON *.* TO {subject}'}
    expected.update(
        f'GRANT SELECT ON `{database}`.`{table.name}` TO {subject}'
        for table in TABLES
    )
    cursor.execute('SHOW GRANTS')
    if {line for (line,) in cursor.fetchall()} != expected:
        raise SelectionError('Expected direct SELECT on catalog tables only')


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
    replica_uuid=None,
    reviewed_tags=frozenset(),
):
    """Stream the projection once, closing the connection on every exit.

    Use only a restricted login. Never borrow a Django connection,
    retry a partial read, or keep the transaction open for index builds.
    """
    import MySQLdb
    from MySQLdb.cursors import SSCursor

    if host != '127.0.0.1' or type(port) is not int or not 0 < port < 65536:
        raise ValueError('Expected a loopback address and explicit port')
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
            if replica_uuid is not None:
                check_replica(cursor, database, replica_uuid)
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

            counts = read_catalog(
                cursor, write_batch, batch_size=batch_size,
                reviewed_tags=reviewed_tags,
            )
            cursor.execute('SELECT CONNECTION_ID()')
            if cursor.fetchall() != ((session,),):
                raise SelectionError('Lost MySQL snapshot')
            if replica_uuid is not None:
                check_replica(cursor, database, replica_uuid)
        db.rollback()
    return counts
