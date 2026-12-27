# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Regression tests for change-history comments."""

import re
from html import unescape
from importlib import import_module

import pytest

from django.contrib.auth.models import AnonymousUser
from django.db import connection, migrations
from django.template.loader import render_to_string
from django.urls import reverse

from apps.oi.forms.support import _get_comments_form_field
from apps.oi.models import CTYPES, ChangesetComment

HIDDEN = '[email address hidden]'


def _comment(changeset, commenter, text, revision=None):
    """Write a comment on the change, or on one of its revisions."""
    return ChangesetComment.objects.create(
        changeset=changeset,
        commenter=commenter,
        text=text,
        revision=revision,
        old_state=changeset.state,
        new_state=changeset.state,
    )


def _comment_with_addresses(story_revision, commenter):
    """Write an address in a comment on each part of the change.

    One comment is on the change, one on its issue, one on its sequence.
    """
    changeset = story_revision.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    _comment(changeset, commenter,
             'Ask change@example.com about the date.')
    _comment(changeset, commenter,
             'Ask issue@example.com about the price.',
             changeset.issuerevisions.get())
    _comment(changeset, commenter,
             'Ask sequence@example.com about the pencils.',
             story_revision)
    return changeset


def _compare_page(client, changeset):
    """Return the HTML of the compare page of the change."""
    response = client.get(reverse('compare', kwargs={'id': changeset.id}))
    assert response.status_code == 200
    return response.content.decode()


def _shown_to_visitor(comment):
    """Return the comment as a visitor who is not signed in reads it."""
    content = render_to_string(
        'oi/bits/comments.html',
        {'comments': comment.changeset.comments, 'user': AnonymousUser()},
    )
    cell = re.search(r"<td\s+class='changed'>(.*?)</td>", content, re.S)
    return unescape(re.sub(r'<[^>]+>', '', cell.group(1))).strip()


def test_changeset_comment_text_uses_utf8mb4_collation():
    """Comments declare a collation that supports four-byte Unicode."""
    text_field = ChangesetComment._meta.get_field('text')

    assert text_field.db_collation == 'utf8mb4_unicode_ci'


def test_changeset_comment_round_trips_four_byte_unicode(
    db,
    any_changeset,
    any_indexer,
):
    """A change-history comment can retain emoji text."""
    comment = ChangesetComment.objects.create(
        changeset=any_changeset,
        commenter=any_indexer,
        text='Looks good 👍',
        old_state=any_changeset.state,
        new_state=any_changeset.state,
    )

    assert ChangesetComment.objects.get(pk=comment.pk).text == 'Looks good 👍'


def test_comments_form_no_longer_claims_emojis_are_unsupported():
    """The user-facing comments help text reflects the database capability."""
    comment_field = _get_comments_form_field()

    assert 'emoji' not in comment_field.help_text.lower()


def test_comment_charset_migration_requires_online_ddl():
    """The production migration must fail instead of blocking writes."""
    migration_module = import_module(
        'apps.oi.migrations.0067_changeset_comment_utf8mb4',
    )
    operation = migration_module.Migration.operations[0]

    assert isinstance(operation, migrations.RunSQL)
    assert 'CHARACTER SET utf8mb4' in operation.sql
    assert 'COLLATE utf8mb4_unicode_ci' in operation.sql
    assert 'ALGORITHM=INPLACE' in operation.sql
    assert 'LOCK=NONE' in operation.sql


def test_comment_charset_migration_runs_online_on_legacy_mysql_column(db):
    """The online DDL works when converting a legacy utf8mb3 column."""
    migration_module = import_module(
        'apps.oi.migrations.0067_changeset_comment_utf8mb4',
    )
    operation = migration_module.Migration.operations[0]
    table_name = 'issue_629_comment_ddl_probe'
    sql = operation.sql.replace(
        '`oi_changeset_comment`',
        f'`{table_name}`',
    )

    with connection.cursor() as cursor:
        cursor.execute(f'DROP TABLE IF EXISTS `{table_name}`')
        try:
            cursor.execute(
                f'CREATE TABLE `{table_name}` ('
                'text longtext CHARACTER SET utf8mb3 '
                'COLLATE utf8mb3_unicode_ci NOT NULL'
                ') ENGINE=InnoDB',
            )
            cursor.execute(sql)
            cursor.execute(
                'SELECT CHARACTER_SET_NAME, COLLATION_NAME '
                'FROM information_schema.COLUMNS '
                'WHERE TABLE_SCHEMA = DATABASE() '
                'AND TABLE_NAME = %s AND COLUMN_NAME = %s',
                [table_name, 'text'],
            )

            assert cursor.fetchone() == ('utf8mb4', 'utf8mb4_unicode_ci')
        finally:
            cursor.execute(f'DROP TABLE IF EXISTS `{table_name}`')


@pytest.mark.django_db
def test_visitor_reads_comments_without_email_addresses(
    client,
    any_indexer,
    any_edit_story_rev,
):
    """Without a login, a placeholder takes the place of each address.

    The comments on the issue and on the sequence are shown twice: with
    their revision and in the list of the whole change.
    """
    changeset = _comment_with_addresses(any_edit_story_rev, any_indexer)

    content = _compare_page(client, changeset)

    assert '@example.com' not in content
    assert content.count(f'Ask {HIDDEN} about the date.') == 1
    assert content.count(f'Ask {HIDDEN} about the price.') == 2
    assert content.count(f'Ask {HIDDEN} about the pencils.') == 2


@pytest.mark.django_db
def test_signed_in_user_reads_the_email_addresses(
    client,
    any_indexer,
    any_edit_story_rev,
):
    """With a login, the addresses stay links to write a mail."""
    changeset = _comment_with_addresses(any_edit_story_rev, any_indexer)
    client.force_login(any_indexer)

    content = _compare_page(client, changeset)

    assert HIDDEN not in content
    for name, count in (('change', 1), ('issue', 2), ('sequence', 2)):
        address = f'{name}@example.com'
        link = f'<a href="mailto:{address}">{address}</a>'
        assert content.count(link) == count


@pytest.mark.django_db
def test_stored_comments_keep_their_email_addresses(
    client,
    any_indexer,
    any_edit_story_rev,
):
    """The visit of a reader does not change the stored comments."""
    changeset = _comment_with_addresses(any_edit_story_rev, any_indexer)

    _compare_page(client, changeset)

    texts = set(changeset.comments.values_list('text', flat=True))
    assert texts == {
        'Ask change@example.com about the date.',
        'Ask issue@example.com about the price.',
        'Ask sequence@example.com about the pencils.',
    }


@pytest.mark.django_db
@pytest.mark.parametrize('text, shown', [
    ('E-mail:one@example.org', f'E-mail:{HIDDEN}'),
    ('one@example.org,two@example.org', f'{HIDDEN},{HIDDEN}'),
    ('one@example.org/two@example.org', f'{HIDDEN}/{HIDDEN}'),
    ('Some Editor <one@example.org>', f'Some Editor <{HIDDEN}>'),
    ('Write to me (one@example.org).', f'Write to me ({HIDDEN}).'),
    ('mailto:one@example.org', f'mailto:{HIDDEN}'),
    ("o'neil@example.com", HIDDEN),
    ('jos\u00e9@ex\u00e4mple.com', HIDDEN),
    ('first.last+gcd@mail.example.co.uk.', f'{HIDDEN}.'),
    ('some-editor@my-mail.example', HIDDEN),
])
def test_visitor_does_not_read_an_email_address(
    any_changeset,
    any_indexer,
    text,
    shown,
):
    """Each usual way to write an address is recognised."""
    comment = _comment(any_changeset, any_indexer, text)

    assert _shown_to_visitor(comment) == shown


@pytest.mark.django_db
@pytest.mark.parametrize('text', [
    'https://www.flickr.com/photos/12345@N00/',
    'https://www.google.com/maps/@45.46,9.18,12z',
    '2@1.50',
    'https://medium.com/@user.name',
])
def test_visitor_reads_other_texts_with_an_at_sign(
    any_changeset,
    any_indexer,
    text,
):
    """An at sign alone does not make an e-mail address."""
    comment = _comment(any_changeset, any_indexer, text)

    assert _shown_to_visitor(comment) == text


@pytest.mark.django_db
@pytest.mark.parametrize('text, shown', [
    ("Ask 'one@example.org' now.", f"Ask '{HIDDEN}' now."),
    ("Ask 'o'neil@example.org' now.", f"Ask '{HIDDEN}' now."),
    ('Ask "one@example.org" now.', f'Ask "{HIDDEN}" now.'),
    ('Ask -one@example.org- now.', f'Ask -{HIDDEN}- now.'),
    ('Ask ...one@example.org now.', f'Ask ...{HIDDEN} now.'),
    ('one@example.org+two@example.org', f'{HIDDEN}+{HIDDEN}'),
    ("'one@example.org'+'two@example.org'", f"'{HIDDEN}'+'{HIDDEN}'"),
])
def test_visitor_reads_the_marks_around_an_email_address(
    any_changeset,
    any_indexer,
    text,
    shown,
):
    """A mark next to an address is of the sentence, not of the address."""
    comment = _comment(any_changeset, any_indexer, text)

    assert _shown_to_visitor(comment) == shown
