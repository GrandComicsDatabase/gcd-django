"""Stream a fixed catalog projection from a caller-owned source snapshot."""

import csv
import json
import re
from dataclasses import dataclass
from hashlib import sha256
from itertools import groupby
from pathlib import Path


class SelectionError(ValueError):
    """The source requires review before any rows may be written."""


@dataclass(frozen=True)
class Column:
    """One projected source field, in its output position."""

    name: str
    mysql_type: str
    nullable: bool
    primary: bool


@dataclass(frozen=True)
class Table:
    """A table and the row rule applied to its explicit projection."""

    name: str
    rule: str
    columns: tuple[Column, ...]


# gcd-support/scripts/gcd-export.pl at 31f288eb0. Dates deliberately
# include references from deleted creators. Never resolve a content type
# using a development database's numeric IDs.
_PREDICATES = {
    'all': '',
    'active': ' WHERE deleted = 0',
    'dates': (
        ' WHERE id IN (SELECT birth_date_id FROM gcd_creator)'
        ' OR id IN (SELECT death_date_id FROM gcd_creator)'
    ),
    'tags': (
        ' WHERE content_type_id NOT IN (SELECT id FROM django_content_type'
        " WHERE app_label = 'mycomics')"
    ),
}


def _contract():
    with (
        Path(__file__)
        .with_name('columns.csv')
        .open(encoding='utf-8', newline='') as source
    ):
        rows = csv.DictReader(source)
        seen = set()
        for name, group in groupby(rows, key=lambda row: row['table']):
            fields = list(group)
            rule = fields[0]['rule']
            if name in seen or rule not in _PREDICATES:
                raise SelectionError('Duplicate table or unknown rule')
            seen.add(name)
            columns = []
            for row in fields:
                if (
                    row['rule'] != rule
                    or row['nullable'] not in ('YES', 'NO')
                    or row['primary'] not in ('0', '1')
                ):
                    raise SelectionError('Invalid projection')
                columns.append(
                    Column(
                        row['column'],
                        row['mysql_type'],
                        row['nullable'] == 'YES',
                        row['primary'] == '1',
                    )
                )
            names = {c.name for c in columns}
            if (
                len(names) != len(columns)
                or any(
                    not re.fullmatch('[a-z][a-z0-9_]*', key)
                    for key in names | {name}
                )
                or not columns[0].primary
                or any(c.primary for c in columns[1:])
            ):
                raise SelectionError('Invalid identifiers or primary key')
            yield Table(name, rule, tuple(columns))


TABLES = tuple(_contract())


def _check_schema(cursor):
    # Only these identifiers from the packaged contract enter SQL.
    names = ', '.join(f"'{table.name}'" for table in TABLES)
    cursor.execute(f"""
        SELECT c.table_name, c.ordinal_position, c.column_name, c.column_type,
               c.is_nullable, c.column_key, c.extra
        FROM information_schema.columns c
        JOIN information_schema.tables t
          ON t.table_schema = c.table_schema AND t.table_name = c.table_name
        WHERE c.table_schema = DATABASE() AND c.table_name IN ({names})
          AND t.table_type = 'BASE TABLE' AND t.engine = 'InnoDB'
        ORDER BY c.table_name, c.ordinal_position
    """)
    actual = {}
    for name, index, field, kind, nullable, key, extra in cursor:
        columns = actual.setdefault(name, [])
        if (
            index != len(columns) + 1
            or extra not in ('', 'auto_increment')
            or nullable not in ('YES', 'NO')
        ):
            raise SelectionError('Unexpected source column metadata')
        if name == 'gcd_publisher' and field == 'sort_name':
            if key != 'MUL' or extra:
                raise SelectionError('Review publisher sort key')
        columns.append(Column(field, kind, nullable == 'YES', key == 'PRI'))
    for table in TABLES:
        source = tuple(actual.get(table.name, ()))
        # Migration 0078 appends an indexed sort key. Accept that exact
        # source layout without adding the field to the public projection.
        if table.name == 'gcd_publisher' and source == (
            *table.columns,
            Column('sort_name', 'varchar(255)', False, False),
        ):
            continue
        if source != table.columns:
            raise SelectionError(f'Review schema for {table.name}')


# These keys are exact model names, not guesses based on table prefixes.
_TAG_TARGETS = {
    'brand': 'gcd_brand',
    'brandgroup': 'gcd_brand_group',
    'character': 'gcd_character',
    'feature': 'gcd_feature',
    'group': 'gcd_group',
    'indiciaprinter': 'gcd_indicia_printer',
    'indiciapublisher': 'gcd_indicia_publisher',
    'issue': 'gcd_issue',
    'printer': 'gcd_printer',
    'publisher': 'gcd_publisher',
    'series': 'gcd_series',
    'story': 'gcd_story',
}
_AWARD_TARGETS = {'creator', 'issue', 'series', 'story'}


def _check_shared_data(cursor, reviewed_tags):
    # Compare exact type names in Python, not under the source collation.
    # Keep the ID in DISTINCT so case variants on different IDs survive.
    cursor.execute("""
        SELECT DISTINCT i.content_type_id, t.app_label, t.model
        FROM taggit_taggeditem i
        LEFT JOIN django_content_type t ON t.id = i.content_type_id
    """)
    private_links = False
    for _, app, model in cursor:
        if app == 'mycomics':
            private_links = True
        elif app != 'gcd' or model not in _TAG_TARGETS:
            raise SelectionError('Unreviewed keyword target')

    cursor.execute("""
        SELECT DISTINCT a.content_type_id, t.app_label, t.model,
                        a.object_id IS NULL
        FROM gcd_received_award a
        LEFT JOIN django_content_type t ON t.id = a.content_type_id
        WHERE a.deleted = 0
    """)
    for type_id, app, model, missing_id in cursor:
        if type_id is None and missing_id:
            continue
        if missing_id or app != 'gcd' or model not in _AWARD_TARGETS:
            raise SelectionError('Unreviewed award target')
    if private_links:
        _check_private_tags(cursor)

    # No link remains to establish where these terms came from. Check
    # every snapshot, even when there is no longer any MyComics use.
    cursor.execute("""
        SELECT t.id, t.name, t.slug FROM taggit_tag t
        WHERE NOT EXISTS (
            SELECT 1 FROM taggit_taggeditem i WHERE i.tag_id = t.id
        )
    """)
    for row in cursor:
        term = json.dumps(row, ensure_ascii=False, separators=(',', ':'))
        if sha256(term.encode('utf-8')).hexdigest() not in reviewed_tags:
            raise SelectionError('Review unlinked keywords')


def _check_private_tags(cursor):
    # A private use needs at least one live public use before the legacy
    # dictionary can be safely reproduced. Never export private link rows.
    uses = ' OR '.join(
        f"(ct.model = '{model}' AND EXISTS ("
        f'SELECT 1 FROM `{table}` p '
        'WHERE p.id = link.object_id AND p.deleted = 0))'
        for model, table in _TAG_TARGETS.items()
    )
    cursor.execute(f"""
        SELECT 1 FROM taggit_taggeditem i
        JOIN django_content_type t ON t.id = i.content_type_id
        WHERE t.app_label = 'mycomics' AND NOT EXISTS (
            SELECT 1 FROM taggit_taggeditem link
            JOIN django_content_type ct ON ct.id = link.content_type_id
            WHERE link.tag_id = i.tag_id AND ct.app_label = 'gcd'
              AND ({uses})
        ) LIMIT 1
    """)
    if cursor.fetchone() is not None:
        raise SelectionError('Review private-only keywords')


def read_catalog(cursor, write_batch, *, batch_size=1000,
                 reviewed_tags=frozenset()):
    """Read one already-open, read-only snapshot into a private sink.

    The caller owns the transaction and an unbuffered tuple cursor. If any
    step fails, discard the entire staging area; never resume mid-snapshot.
    No output format, database connection or publication is selected here.
    """
    if type(batch_size) is not int or batch_size <= 0:
        raise ValueError('Expected a positive batch size')
    _check_schema(cursor)
    _check_shared_data(cursor, reviewed_tags)
    counts = {}
    for table in TABLES:
        fields = ', '.join(f'`{col.name}`' for col in table.columns)
        key = table.columns[0].name
        cursor.execute(
            f'SELECT {fields} FROM `{table.name}`'
            f'{_PREDICATES[table.rule]} ORDER BY `{key}`'
        )
        counts[table.name] = 0
        while rows := cursor.fetchmany(batch_size):
            write_batch(table.name, rows)
            counts[table.name] += len(rows)
    return counts
