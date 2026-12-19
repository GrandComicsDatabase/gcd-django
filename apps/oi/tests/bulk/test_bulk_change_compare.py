"""The page of a bulk change: rows of exact changes, pages, actions."""
from decimal import Decimal

import pytest

from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils.html import escape

from apps.oi import states
from apps.oi.bulk import _shown_change, exact_diff
from apps.oi.models import IssueRevision


def compare_url(changeset):
    """The address of the page of a change."""
    return reverse('compare', kwargs={'id': changeset.id})


@pytest.mark.django_db
def test_one_row_for_each_changed_field(client, bulk_change,
                                        approved_issues):
    """
    Each changed object links to its page, in the order of its series,
    not in the order in which the change made the revisions; spaces and
    case show; the page is never cached.
    """
    changeset = bulk_change(approved_issues[::-1], indicia_frequency='Monthly',
                            price='0.10  USD')
    changeset.issuerevisions.filter(issue=approved_issues[1]).update(
      indicia_frequency='monthly', price='0.10 USD')
    client.force_login(changeset.indexer)

    response = client.get(compare_url(changeset))

    assert response.context['heading'] == '3 issues'
    case = ('Indicia Frequency', "<span class='deleted'>m</span>onthly",
            "<span class='added'>M</span>onthly")
    spaces = ('Price', '0.10 USD',
              "0.10 <span class='added'>\u00a0</span>USD")
    assert [(revision.issue, fields) for revision, fields
            in response.context['rows']] == \
        [(approved_issues[0], [case, spaces]),
         (approved_issues[2], [case, spaces])]
    content = response.content.decode()
    for issue in (approved_issues[0], approved_issues[2]):
        assert 'href="%s"' % issue.get_absolute_url() in content
    assert 'rowspan="2"' in content
    assert 'no-store' in response['Cache-Control']


@pytest.mark.parametrize('old, new, shown', [
  ('X', 'A  B', "<span class='added'>A\xa0\xa0B</span>"),
  ('X', 'A\tB', "<span class='added'>A\xa0B</span>"),
  ('X', 'A B', "<span class='added'>A B</span>")])
def test_changed_text_keeps_the_spaces_html_hides(old, new, shown):
    """
    A changed part shows as no-break spaces the spaces that HTML would
    merge or hide, as the value lists of the entry page do; a single
    space between words stays a space.
    """
    field = IssueRevision._meta.get_field('notes')

    assert _shown_change(field, old, new, {})[1] == shown


@pytest.mark.parametrize('old, new, shown', [
  ('X', ' A', ("<span class='deleted'>X</span>",
               "<span class='added'>\u00a0A</span>")),
  ('X', 'A ', ("<span class='deleted'>X</span>",
               "<span class='added'>A\u00a0</span>")),
  (' X', 'A', ("<span class='deleted'>\u00a0X</span>",
               "<span class='added'>A</span>")),
  ('X A', ' A', ("<span class='deleted'>X</span> A", "\u00a0A")),
  ('A X', 'A Y', ("A <span class='deleted'>X</span>",
                  "A <span class='added'>Y</span>"))])
def test_a_space_at_the_edge_of_a_value_is_shown(old, new, shown):
    """
    A space at the start or at the end of a value, which HTML hides at
    the edge of a cell, is a no-break space, in a changed part or not; a
    space between words stays a space.
    """
    field = IssueRevision._meta.get_field('notes')

    assert _shown_change(field, old, new, {}) == shown


@pytest.mark.django_db
def test_related_objects_flags_and_page_counts(client, bulk_change,
                                               approved_issues,
                                               add_indicia_publisher,
                                               any_added_indicia_printer):
    """
    A relation shows names, a flag Yes or No, a page count as on the
    site, in model order.
    """
    issue = approved_issues[1]
    changeset = bulk_change([issue], no_volume=False,
                            page_count=Decimal('32.500'),
                            indicia_publisher=add_indicia_publisher(
                              'Second Publisher', 1940, 2000))
    changeset.issuerevisions.get().indicia_printer.add(
      any_added_indicia_printer)
    client.force_login(changeset.indexer)

    [(revision, fields)] = client.get(compare_url(changeset)) \
        .context['rows']

    assert fields == [
      ('No Volume', "<span class='deleted'>Yes</span>",
       "<span class='added'>No</span>"),
      ('Page Count', '', "<span class='added'>32.5</span>"),
      ('Indicia Publisher',
       "<span class='deleted'>%s</span>" % issue.indicia_publisher,
       "<span class='added'>Second Publisher</span>"),
      ('Indicia Printer', '',
       "<span class='added'>%s</span>" % escape(any_added_indicia_printer))]


@pytest.mark.django_db
def test_page_follows_the_limit(client, settings, bulk_change,
                                approved_issues):
    """A page holds BULK_CHANGE_MAX objects, the most that a change has."""
    settings.BULK_CHANGE_MAX = 2
    changeset = bulk_change(approved_issues, price='0.25 USD')
    client.force_login(changeset.indexer)

    assert len(client.get(compare_url(changeset)).context['rows']) == 2


@pytest.mark.django_db
def test_second_page_after_100_objects(client, bulk_change,
                                       approved_issues,
                                       any_adding_changeset):
    """
    The page holds the first 100 objects, in the order of the list; the
    next ones are on page 2.
    """
    issues = list(approved_issues)
    while len(issues) < 101:
        revision = IssueRevision(
          changeset=any_adding_changeset, number=str(len(issues) + 42),
          after=issues[-1], series=issues[0].series, no_title=True,
          no_volume=True, price='0.10 USD')
        revision.save()
        revision.commit_to_display()
        issues.append(revision.issue)
    changeset = bulk_change(issues, price='0.25 USD')
    client.force_login(changeset.indexer)

    first = client.get(compare_url(changeset))
    second = client.get(compare_url(changeset), {'page': 2})

    assert first.context['heading'] == '101 issues'
    assert 'page=2' in first.content.decode()
    issue_ids = [issue.id for issue in issues]
    for response, shown in ((first, issue_ids[:100]),
                            (second, issue_ids[100:])):
        assert [revision.issue_id for revision, fields
                in response.context['rows']] == shown


@pytest.mark.django_db
def test_comments_and_actions_of_any_change(client, bulk_change,
                                            approved_issues):
    """
    The page has the comments and the buttons of any change; the edit
    address of the change leads to it.
    """
    changeset = bulk_change(approved_issues, price='0.25 USD')
    changeset.comments.create(commenter=changeset.indexer,
                              text='Prices of the reprint edition.',
                              old_state=states.OPEN, new_state=states.OPEN)
    changeset.indexer.user_permissions.add(Permission.objects.get(
      content_type__app_label='indexer', codename='can_reserve'))
    client.force_login(changeset.indexer)

    response = client.get(reverse('edit', kwargs={'id': changeset.id}),
                          follow=True)

    assert response.redirect_chain == [(compare_url(changeset), 302)]
    content = response.content.decode()
    assert 'Prices of the reprint edition.' in content
    assert 'action="%s"' % reverse('process',
                                   kwargs={'id': changeset.id}) in content
    for name in ('submit', 'discard', 'add_comment'):
        assert 'name="%s"' % name in content


@pytest.mark.django_db
def test_discarded_revision_compared_with_the_one_before(
      bulk_change, approved_issues, approve_change):
    """
    A discarded revision, which has lost its link, is compared with the
    latest approved revision of its object made before it, not with an
    earlier or a later one.
    """
    issue = approved_issues[0]
    approve_change(bulk_change([issue], price='0.11 USD'))
    changeset = bulk_change([issue], price='0.12 USD')
    changeset.discard(changeset.indexer)
    approve_change(bulk_change([issue], price='0.15 USD'))
    revision = changeset.issuerevisions.get()

    assert revision.previous_revision is None
    assert exact_diff(IssueRevision, [revision.id]) == \
        {revision.id: {'price': ('0.11 USD', '0.12 USD')}}
