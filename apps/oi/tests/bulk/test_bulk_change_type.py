"""The bulk change type: queues, approval, clearing and history."""
import re
from datetime import timedelta
from types import SimpleNamespace

import pytest

from django.contrib.auth.models import Permission
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from apps.gcd.models import (
    Creator, CreatorNameDetail, CreditType, Issue, IssueCredit)
from apps.gcd.models.story import CREDIT_TYPES
from apps.gcd.templatetags.display import changed_fields
from apps.oi import states
from apps.oi.models import (
    Changeset, IssueCreditRevision, IssueRevision, RevisionLock,
    ACTION_MODIFY, CTYPES, CTYPES_INLINE)
from apps.oi.templatetags.compare import field_value
from apps.stddata.models import Script

# What the queues call a change that is not edited inline, by its type;
# they call any other such change 'issue variant add (with base)'.
QUEUE_LABELS = {
    CTYPES['issue']: 'issue',
    CTYPES['issue_add']: 'issue skeletons',
    CTYPES['issue_bulk']: 'issue bulk changes',
    CTYPES['bulk']: 'bulk changes',
}


@pytest.mark.django_db
def test_bulk_change_in_the_pending_queue(client, bulk_change,
                                          approved_issues, any_approver):
    """The pending queue lists the change among the bulk changes."""
    changeset = bulk_change(approved_issues, price='0.25 USD')
    changeset.submit()
    client.force_login(any_approver)

    content = client.get(reverse('pending')).content.decode()

    assert 'Bulk Changes' in content
    assert 'Issue Bulk Changes' not in content
    assert escape('%s and 2 other issues' % approved_issues[0]) in content
    assert '[BULK]' in content
    assert ACTION_MODIFY in content


@pytest.mark.django_db
def test_queue_labels_of_every_change_type(monkeypatch, any_indexer):
    """
    Each change type keeps its label in the queues, linked to its
    compare page; a change edited inline names the type of its object.
    """
    monkeypatch.setattr(Changeset, 'changeset_action',
                        lambda self: 'action')
    monkeypatch.setattr(Changeset, '__str__', lambda self: 'Change')
    monkeypatch.setattr(
      Changeset, 'inline_revision',
      lambda self, cache_safe=False: SimpleNamespace(
        source_name='object %d' % self.change_type, source=None))
    changesets = [Changeset.objects.create(indexer=any_indexer,
                                           state=states.APPROVED,
                                           change_type=change_type)
                  for change_type in sorted(CTYPES.values())]

    html = render_to_string('oi/bits/activity_queues.html',
                            {'items': changesets, 'CTYPES': CTYPES,
                             'no_indexer': True})

    labels = [' '.join(cell.split()) for cell in re.findall(
      r'<tr class="hover:bg-blue-50[^"]*">\s*<td class="action">(.*?)</td>',
      html, re.S)]
    assert labels == [
      '<a href="%s">%s</a>' % (
        reverse('compare', kwargs={'id': changeset.id}),
        'object %d' % changeset.change_type
        if changeset.change_type in CTYPES_INLINE else
        QUEUE_LABELS.get(changeset.change_type,
                         'issue variant add (with base)'))
      for changeset in changesets]


@pytest.mark.django_db
def test_approval(bulk_change, approved_issues, approve_change):
    """
    Approval writes the values, frees every lock and gives the points:
    three changed prices are one field; volume and its flag in two issues
    are one more; a rating in the second issue only is a third.
    """
    changeset = bulk_change(approved_issues, price='0.25 USD')
    first, second = changeset.issuerevisions.order_by('id')[:2]
    # a volume beside "no volume" would fail the check of the submission
    first.volume, first.no_volume = '2', False
    first.save()
    second.no_volume = False
    second.rating = 'All Ages'
    second.save()

    approve_change(changeset)

    assert changeset.state == states.APPROVED
    assert set(Issue.objects.filter(id__in=[issue.id for issue
                                            in approved_issues])
                            .values_list('price', flat=True)) == \
        {'0.25 USD'}
    assert not RevisionLock.objects.filter(changeset=changeset).exists()
    assert changeset.imps == 3


@pytest.mark.django_db
def test_old_bulk_change_is_discarded_not_submitted(
        client, bulk_change, approved_issues, any_approver):
    """The clearing of old reservations never submits a bulk change."""
    changeset = bulk_change(approved_issues, price='0.25 USD')
    Changeset.objects.filter(id=changeset.id).update(
      created=timezone.now() - timedelta(weeks=4),
      modified=timezone.now() - timedelta(weeks=4))
    any_approver.user_permissions.add(Permission.objects.get(
      content_type__app_label='oi', codename='change_ongoingreservation'))
    client.force_login(any_approver)

    client.get(reverse('clear_issues'))

    changeset.refresh_from_db()
    assert changeset.state == states.DISCARDED
    assert not RevisionLock.objects.filter(changeset=changeset).exists()
    assert changeset.comments.filter(
      text='This is an automatic discard of a bulk change which was not '
           'submitted in time.').exists()


def _kept(credit):
    """The values of credit as stored, to compare after an approval."""
    return type(credit).objects.filter(id=credit.id).values(
      'creator', 'credit_type', 'deleted').get()


def _test_creator():
    """The official name of a creator, for credits."""
    return CreatorNameDetail.objects.create(
      name='Test Creator', is_official_name=True,
      creator=Creator.objects.create(
        gcd_official_name='Test Creator', sort_name='Test Creator'),
      in_script=Script.objects.get_or_create(code='Tst', number=999,
                                             name='Test Script')[0])


@pytest.mark.django_db
def test_issue_credits_stay_unchanged(bulk_change, approved_issues,
                                      any_adding_changeset, approve_change):
    """
    A bulk change of issues keeps their credits, unchanged: it clones
    none, and its approval keeps the credit of the issue as it was.
    """
    issue = approved_issues[0]
    name = _test_creator()
    editing = CreditType.objects.get_or_create(
      id=CREDIT_TYPES['editing'],
      defaults={'name': 'editing', 'sort_code': 6})[0]
    credit = IssueCredit.objects.create(issue=issue, creator=name,
                                        credit_type=editing)
    IssueCreditRevision.objects.create(
      changeset=any_adding_changeset, issue_credit=credit, creator=name,
      credit_type=editing,
      issue_revision=issue.revisions.get(committed=True))
    kept = _kept(credit)
    changeset = bulk_change([issue], price='0.25 USD')
    revision = changeset.issuerevisions.get()

    revision.compare_changes()

    assert [field for field, changed in revision.changed.items()
            if changed] == ['price']
    assert not changeset.issuecreditrevisions.exists()
    approve_change(changeset)
    assert list(issue.active_credits) == [credit]
    assert _kept(credit) == kept


@pytest.mark.django_db
def test_compare_shows_the_kept_issue_credits(bulk_change, approved_issues):
    """
    The compare value of the editing field of a bulk change of issues
    shows the credits the issue keeps, as for an issue bulk change.
    """
    issue = approved_issues[0]
    editing = CreditType.objects.get_or_create(
      id=CREDIT_TYPES['editing'],
      defaults={'name': 'editing', 'sort_code': 6})[0]
    IssueCredit.objects.create(issue=issue, creator=_test_creator(),
                               credit_type=editing)
    changeset = bulk_change([issue], price='0.25 USD')

    shown = field_value(changeset.issuerevisions.get(), 'editing')

    assert 'Test Creator' in shown


@pytest.mark.django_db
def test_copy_takes_the_kept_issue_credits(client, bulk_change,
                                           approved_issues, approve_change,
                                           reserving_indexer):
    """
    Copying the editing from an issue whose last approved revision is of
    a bulk change copies the credits that the issue keeps, as for an
    issue bulk change.
    """
    source, issue = approved_issues[:2]
    editing = CreditType.objects.get_or_create(
      id=CREDIT_TYPES['editing'],
      defaults={'name': 'editing', 'sort_code': 6})[0]
    IssueCredit.objects.create(issue=source, creator=_test_creator(),
                               credit_type=editing)
    approve_change(bulk_change([source], price='0.25 USD'))
    reserving_indexer.indexer.max_reservations = 10
    reserving_indexer.indexer.save()
    client.force_login(reserving_indexer)
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'issue', 'id': issue.id}))
    revision = IssueRevision.objects.get(issue=issue,
                                         changeset__state=states.OPEN)

    response = client.post(
      reverse('compare_issues_copy', kwargs={
        'issue_revision_id': revision.id, 'issue_id': source.id}),
      {'field_to_copy': ['editing']})

    assert response.status_code == 302
    assert list(revision.issue_credit_revisions.filter(deleted=False)
                .values_list('creator__name', flat=True)) == ['Test Creator']


@pytest.mark.django_db
def test_history_lists_the_exact_changes(bulk_change, approved_issues):
    """
    The history of a bulk change lists its exact changes, as its page
    shows them, a change of spaces too; the other change types keep
    comparing without spaces.
    """
    issue = approved_issues[0]
    edit = bulk_change([issue], price='0.25 USD',
                       indicia_frequency='monthly ')

    for change_type in sorted(CTYPES.values()):
        Changeset.objects.filter(id=edit.id).update(change_type=change_type)
        changeset = Changeset.objects.get(id=edit.id)
        assert changed_fields(changeset, issue) == (
          'Indicia Frequency, Price' if change_type == CTYPES['bulk']
          else 'Price')
