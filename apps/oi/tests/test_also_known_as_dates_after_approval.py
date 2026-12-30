"""An approved new date of an issue reaches the search index entry of its
"also known as" record, which holds the dates of the issue it names.

Source: #1179, "Its other fields stay empty: cover, sequences and issue
data are shown from the indexed issue". The search index is updated for
each issue that is saved (apps/gcd/search_signals.py), so the record must
be saved when the dates of its issue change, and only then.
"""

import pytest
from django.db.models.signals import post_save

from apps.gcd.models import Issue
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, IssueRevision
from apps.oi.tests.test_also_known_as_change_pages import (
    _published, catalog, indexer)

# the fixtures of the shared file, which pytest finds by these names
__all__ = ['catalog', 'indexer']


@pytest.mark.django_db
@pytest.mark.parametrize('field, value, indexed_again', (
    ('key_date', '1948-07-00', True),
    ('publication_date', 'July 1948', True),
    ('notes', 'Reprints a daily strip.', False)))
def test_record_is_indexed_again(catalog, indexer,  # noqa: F811
                                 field, value, indexed_again):
    """The record is saved with a new date of its issue, not with a new
    note; its own dates stay empty."""
    issue = _published(indexer, catalog.second, number='40')
    record = Issue.objects.create(
        series=issue.series, number='41', sort_code=90, variant_of=issue,
        relation_type=2)
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.OPEN, change_type=CTYPES['issue'])
    revision = IssueRevision.clone(data_object=issue, changeset=changeset)
    setattr(revision, field, value)
    revision.save()
    saved = []

    def note_saved(instance, **kwargs):
        """Note the id of each issue that is saved."""
        saved.append(instance.id)

    post_save.connect(note_saved, sender=Issue)
    try:
        revision.commit_to_display()
    finally:
        post_save.disconnect(note_saved, sender=Issue)

    assert (record.id in saved) is indexed_again
    record.refresh_from_db()
    assert (record.key_date, record.publication_date) == ('', '')
