"""The Pending Review navigation and tables share one set of counts."""

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth.models import Permission
from django.db import connection
from django.shortcuts import resolve_url
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, IssueRevision, PublisherRevision


pytestmark = pytest.mark.django_db


@pytest.fixture
def pending_reader(any_indexer):
    any_indexer.user_permissions.add(Permission.objects.get(
        codename='can_reserve', content_type__app_label='indexer'))
    return any_indexer


def _get_pending_queue(client, reader):
    client.force_login(reader)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('pending'))
    assert response.status_code == 200
    return response.content.decode(response.charset), queries


def _visible_counts(html):
    def entries(pattern):
        for section, label in re.findall(pattern, html, re.S):
            label = ' '.join(label.split())
            if re.search(r'\(\d+(?: changes?)?\)$', label):
                yield section, label

    nav = list(entries(r'<a\b[^>]*href="#([^"]+)"[^>]*>(.*?)</a>'))
    headings = list(entries(r'<h2\b[^>]*id="([^"]+)"[^>]*>(.*?)</h2>'))
    return nav, headings


def _assert_one_grouped_changeset_count(queries):
    table = Changeset._meta.db_table
    normalized = [
        ' '.join(row['sql'].replace('`', '').replace('"', '').split())
        for row in queries
    ]
    counts = [sql for sql in normalized
              if re.search(r'\bCOUNT\s*\(', sql, re.I)
              and re.search(rf'\bFROM\s+{table}\b', sql, re.I)]
    assert len(counts) == 1, f'Expected one changeset count, got {len(counts)}'
    assert re.search(
        rf'\bGROUP BY\s+(?:1\b|(?:{table}\.)?change_type\b)', counts[0], re.I)
    assert re.search(r'\bchange_type\b', counts[0], re.I)


def test_empty_pending_queue_uses_one_grouped_count(client, pending_reader):
    html, queries = _get_pending_queue(client, pending_reader)

    assert 'No changes are pending review.' in html
    assert _visible_counts(html) == ([], [])
    _assert_one_grouped_changeset_count(queries)


def test_unlisted_pending_type_does_not_show_empty_message(client, pending_reader):
    Changeset.objects.create(state=states.PENDING, indexer=pending_reader,
                             change_type=CTYPES['reprint'])

    html, queries = _get_pending_queue(client, pending_reader)

    assert 'No changes are pending review.' not in html
    assert _visible_counts(html) == ([], [])
    _assert_one_grouped_changeset_count(queries)


def test_pending_queue_keeps_sections_counts_and_order(
        client, pending_reader, any_country, any_language):
    publisher = Publisher.objects.create(
        name='Pending count publisher', country=any_country, year_began=1991)
    series = Series.objects.create(
        name='Pending count series', sort_name='Pending count series',
        publisher=publisher, country=any_country, language=any_language,
        year_began=1991)
    first, second = [Issue.objects.create(series=series, number=str(number),
                                          sort_code=number)
                     for number in (1, 2)]
    when = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def change(kind, state, modified=when):
        item = Changeset.objects.create(
            state=state, indexer=pending_reader, approver=pending_reader,
            change_type=CTYPES[kind])
        Changeset.objects.filter(pk=item.pk).update(modified=modified)
        return item

    def revision(item, number, **fields):
        IssueRevision.objects.create(changeset=item, series=series,
                                     number=str(number), **fields)

    pair = change('two_issues', states.REVIEWING)
    revision(pair, 1, issue=first)
    revision(pair, 2, issue=second)
    variant = change('variant_add', states.DISCUSSED)
    revision(variant, 1, issue=first)
    revision(variant, 1, variant_of=first, variant_name='Cover B')

    later = change('issue', states.PENDING, when + timedelta(days=1))
    tied_first = change('issue', states.PENDING)
    tied_second = change('issue', states.PENDING)
    for item in (later, tied_first, tied_second):
        revision(item, 1, issue=first)

    skeleton = change('issue_add', states.PENDING)
    revision(skeleton, 3)
    bulk = change('issue_bulk', states.PENDING)
    revision(bulk, 1, issue=first)
    revision(bulk, 2, issue=second)
    pub_change = change('publisher', states.PENDING)
    PublisherRevision.objects.create(changeset=pub_change, name=publisher.name,
                                     country=any_country, publisher=publisher)
    excluded = [change('issue', state)
                for state in (states.OPEN, states.APPROVED)]

    html, queries = _get_pending_queue(client, pending_reader)

    counts = [('Publishers', 1), ('Issue Skeletons', 1),
              ('Issue Bulk Changes', 1), ('Issues', 5)]
    assert _visible_counts(html) == (
        [(name, f'{name} ({total})') for name, total in counts],
        [(name, f'{name} ({total} change{"s" if total != 1 else ""})')
         for name, total in counts],
    )
    assert 'No changes are pending review.' not in html
    assert '[VARIANT + BASE]' in html

    expected_order = [pub_change, skeleton, bulk, tied_first, tied_second,
                      later, variant, pair]
    expected_urls = [reverse('compare', args=[item.pk])
                     for item in expected_order]
    candidates = set(expected_urls) | {
        reverse('compare', args=[item.pk]) for item in excluded
    }
    links = [urlsplit(href).path
             for href in re.findall(r'<a\b[^>]*href="([^"]+)"', html)]
    assert [href for href in links if href in candidates] == expected_urls
    _assert_one_grouped_changeset_count(queries)


def test_pending_queue_requires_reserve_permission(
        client, settings, any_indexer):
    client.force_login(any_indexer)
    path = reverse('pending')
    response = client.get(path)

    assert response.status_code == 302
    login = urlsplit(response.url)
    assert login.path == urlsplit(resolve_url(settings.LOGIN_URL)).path
    assert parse_qs(login.query)['next'] == [path]
