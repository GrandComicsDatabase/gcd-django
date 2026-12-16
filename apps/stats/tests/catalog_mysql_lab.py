"""Disposable, loopback-only MySQL for synthetic catalog extraction tests."""

import os
import re
import secrets
import subprocess
import time
from contextlib import closing, contextmanager

import MySQLdb

from scripts.catalog_export.reader import TABLES

_DATABASE = 'catalog_lab'
_READER = 'catalog_reader'


def grant_reader(admin):
    """Grant only read access to the mapped tables after fixture setup."""
    with admin.cursor() as cursor:
        for table in TABLES:
            cursor.execute(
                f'GRANT SELECT ON `{_DATABASE}`.`{table.name}` '
                f"TO '{_READER}'@'%'"
            )


def _docker(*args, env=None):
    return subprocess.run(
        ['docker', *args],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.strip()


def _connect(port, password):
    deadline = time.monotonic() + 60
    while True:
        try:
            return MySQLdb.connect(
                host='127.0.0.1',
                port=port,
                user='root',
                password=password,
                database=_DATABASE,
                charset='utf8mb4',
                autocommit=True,
                connect_timeout=2,
                read_timeout=10,
            )
        except MySQLdb.OperationalError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.5)


def local_socket():
    """Require the local Docker context without creating any resources."""
    host = _docker(
        'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}'
    )
    if not host.startswith('unix://'):
        raise RuntimeError('The catalog lab requires a local Docker socket')
    return host


def check_image():
    """Check for a cached lab image without pulling or starting it."""
    _docker(
        f'--host={local_socket()}',
        'image',
        'inspect',
        '--format',
        '{{.Id}}',
        'mysql:8.0',
    )


@contextmanager
def mysql_lab():
    """Yield a fixture administrator and an initially unprivileged login."""
    host = f'--host={local_socket()}'
    name = f'gcd-catalog-lab-{secrets.token_hex(16)}'
    label = f'org.comics.catalog-lab={secrets.token_hex(16)}'
    password = secrets.token_hex(32)
    container = None
    try:
        result = _docker(
            host,
            'run',
            f'--name={name}',
            f'--label={label}',
            '--pull=never',
            '--rm',
            '--detach',
            '--publish=127.0.0.1::3306',
            '--tmpfs=/var/lib/mysql:size=512m',
            '--env=MYSQL_ROOT_PASSWORD',
            '--env=MYSQL_ROOT_HOST=%',
            f'--env=MYSQL_DATABASE={_DATABASE}',
            'mysql:8.0',
            '--skip-log-bin',
            env={**os.environ, 'MYSQL_ROOT_PASSWORD': password},
        )
        if not re.fullmatch('[a-f0-9]{64}', result):
            raise RuntimeError('Expected a full Docker container ID')
        container = result
        address = _docker(host, 'port', container, '3306/tcp')
        ip, _, port = address.partition(':')
        if ip != '127.0.0.1' or not port.isdecimal():
            raise RuntimeError('Expected a single loopback port')
        reader = {
            'host': ip,
            'port': int(port),
            'user': _READER,
            'password': secrets.token_hex(32),
            'database': _DATABASE,
        }
        with closing(_connect(int(port), password)) as admin:
            with admin.cursor() as cursor:
                cursor.execute(
                    "CREATE USER %s@'%%' IDENTIFIED BY %s",
                    (_READER, reader['password']),
                )
            yield admin, reader
    except BaseException as error:
        try:
            if container is None:
                # Docker can start the lab before its client times out.
                # Match ownership as well as the name, then remove by ID.
                container = _docker(
                    host, 'ps', '--all', '--quiet', '--no-trunc',
                    f'--filter=name=^/{name}$', f'--filter=label={label}',
                )
            if container:
                if not re.fullmatch('[a-f0-9]{64}', container):
                    raise RuntimeError('Expected a single lab container ID')
                _docker(host, 'rm', '--force', container)
        except (OSError, RuntimeError, subprocess.SubprocessError) as cleanup:
            raise error from cleanup
        raise
    else:
        _docker(host, 'rm', '--force', container)
