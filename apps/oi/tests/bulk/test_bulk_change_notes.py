"""
The page of a bulk change: the notes of the compare page of one issue on
a key date outside the years of its indicia publisher or brand emblems.
"""
import pytest

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import strip_tags

from apps.oi.models import BrandRevision, IssueRevision


def note(label, name, used, words):
    """A note as the compare page of one issue writes it."""
    return '<br><br>Note: %s "%s" used in %d, %s.' % (label, name, used,
                                                      words)


def cells(client, changeset, label):
    """The Old and New cells of the rows of one field, in page order."""
    client.force_login(changeset.indexer)
    response = client.get(reverse('compare', kwargs={'id': changeset.id}))
    return [(old, new) for revision, fields in response.context['rows']
            for field, old, new in fields if field == label]


@pytest.fixture
def add_emblem(brand_add_values, any_adding_changeset,
               any_added_brand_group1):
    """Return a function that adds an approved brand emblem."""
    def add(name, began, ended):
        revision = BrandRevision(
          changeset=any_adding_changeset,
          **dict(brand_add_values, name=name, year_began=began,
                 year_ended=ended))
        revision.save()
        revision.group.add(any_added_brand_group1)
        revision.commit_to_display()
        return revision.brand
    return add


@pytest.fixture
def add_issues(any_added_issue, any_adding_changeset):
    """Return a function that adds approved issues to one series."""
    issues = [any_added_issue]

    def add(count, key_date, indicia_publisher, emblems=()):
        for _ in range(count):
            revision = IssueRevision(
              changeset=any_adding_changeset, number=str(len(issues) + 42),
              after=issues[-1], series=any_added_issue.series,
              no_title=True, no_volume=True, key_date=key_date,
              indicia_publisher=indicia_publisher, price='0.10 USD',
              indicia_frequency='monthly')
            revision.save()
            revision.brand_emblem.set(emblems)
            revision.commit_to_display()
            issues.append(revision.issue)
        return issues[-count:]
    return add


@pytest.fixture
def years_publisher(add_indicia_publisher):
    """An indicia publisher used from 1980 to 1990."""
    return add_indicia_publisher('Years Publisher', 1980, 1990)


@pytest.mark.django_db
def test_notes_in_the_key_date_row(client, bulk_change, add_issues,
                                   add_emblem, years_publisher):
    """
    Each cell of the Key Date row ends with the notes of its own key date
    outside the years of the indicia publisher and of a brand emblem, the
    indicia publisher first.
    """
    emblems = [add_emblem('Inside Emblem', 1980, 2000),
               add_emblem('Outside Emblem', 1980, 1990)]
    [inside] = add_issues(1, '1985-01-00', years_publisher, emblems)
    [outside] = add_issues(1, '1995-01-00', years_publisher)
    changeset = bulk_change([inside], key_date='1995-01-00')
    bulk_change([outside], changeset=changeset, key_date='1985-01-00')

    [(old, new), (back_old, back_new)] = cells(client, changeset,
                                               'Key Date')

    publisher_note = note('Indicia publisher', 'Years Publisher', 1995,
                          'after its last year 1990')
    notes = publisher_note + note('Brand emblem', 'Outside Emblem', 1995,
                                  'after its last year 1990')
    assert strip_tags(old) == '1985-01-00'
    assert new.endswith(notes)
    assert strip_tags(new[:-len(notes)]) == '1995-01-00'
    assert back_old.endswith(publisher_note)
    assert strip_tags(back_old[:-len(publisher_note)]) == '1995-01-00'
    assert strip_tags(back_new) == '1985-01-00'


@pytest.mark.django_db
def test_note_in_the_row_of_the_indicia_publisher(client, bulk_change,
                                                  add_issues,
                                                  add_indicia_publisher,
                                                  years_publisher):
    """
    When the key date and the indicia publisher change, the note is in
    the Indicia Publisher row; the Key Date cells are the plain values.
    """
    other = add_indicia_publisher('Older Publisher', 1960, 1970)
    [issue] = add_issues(1, '1985-01-00', years_publisher)
    changeset = bulk_change([issue], key_date='1995-01-00',
                            indicia_publisher=other)

    assert cells(client, changeset, 'Indicia Publisher') == [(
      "<span class='deleted'>Years Publisher</span>",
      "<span class='added'>Older Publisher</span>" + note(
        'Indicia publisher', 'Older Publisher', 1995,
        'after its last year 1970'))]
    [(old, new)] = cells(client, changeset, 'Key Date')
    assert (strip_tags(old), strip_tags(new)) == ('1985-01-00', '1995-01-00')
    assert '<br>' not in old + new


@pytest.mark.django_db
def test_queries_do_not_grow_with_the_rows(client, bulk_change, add_issues,
                                           add_emblem, years_publisher):
    """A page of three issues with notes needs the queries of one of two."""
    emblems = [add_emblem('Inside Emblem', 1980, 2000),
               add_emblem('Outside Emblem', 1980, 1990)]
    issues = add_issues(3, '1985-01-00', years_publisher, emblems)
    counts = []
    for some in (issues[:2], issues):
        changeset = bulk_change(some, key_date='1995-01-00')
        # The first request also logs in and fills the caches of the site.
        cells(client, changeset, 'Key Date')
        with CaptureQueriesContext(connection) as queries:
            client.get(reverse('compare', kwargs={'id': changeset.id}))
        counts.append(len(queries))
        changeset.discard(changeset.indexer)

    assert counts[0] == counts[1]
