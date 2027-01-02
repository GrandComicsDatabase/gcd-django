"""
The points (IMPs) of a change that removes a part of a record: an external
link, a publisher code number or a name.

The wiki page IMPs gives 1 point for each field changed and 1 point for a
deletion. A removed part is one deletion, and the points of the other
fields of the same change stay.
"""
import pytest

from django.contrib.auth.models import Permission
from django.http import QueryDict
from django.urls import reverse

from apps.gcd.models import CreditType, FeatureType
from apps.gcd.models.datasource import ExternalSite
from apps.gcd.models.issue import CodeNumberType
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi import states
from apps.oi.models import (
    CTYPES, Changeset, ExternalLinkRevision, FeatureNameDetailRevision,
    FeatureRevision, GroupNameDetailRevision, GroupRevision, IssueRevision,
    PublisherCodeNumberRevision, PublisherRevision)
from apps.oi.views import _add_form_data, _add_formset_data

FORMSETS = ['credits_formset', 'code_number_formset',
            'external_link_formset', 'feature_names_formset',
            'group_names_formset']
LINK = 'https://parts.example.org/1'
CODE_NUMBER = 'X-42'
MAIN_NAME = 'Main Name'
OTHER_NAME = 'Other Name'
# Two fields of each form, each with points of its own.
EDITS = {
  'issue': {'notes': 'New notes', 'price': '2.50 USD'},
  'publisher': {'notes': 'New notes', 'keywords': 'new keyword'},
  'feature': {'notes': 'New notes', 'description': 'New description'},
  'group': {'notes': 'New notes', 'description': 'New description'}}
# Each part: the formset of its row, and the field and value of the row.
LINK_PART = ('external_link_formset', 'link', LINK)
CODE_NUMBER_PART = ('code_number_formset', 'number', CODE_NUMBER)
FEATURE_NAME_PART = ('feature_names_formset', 'name', OTHER_NAME)
GROUP_NAME_PART = ('group_names_formset', 'name', OTHER_NAME)


@pytest.fixture
def indexer_client(client, any_indexer):
    """A client logged in as an indexer who can reserve many changes."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return client


@pytest.fixture
def make_record(any_added_issue, any_country, any_language, any_indexer):
    """
    Return a function that adds a record of the given model with its parts
    by an approved change, as the site adds it. Two records that it makes
    for one model have the same values.
    """
    series = any_added_issue.series
    series.has_publisher_code_number = True
    series.save()
    CreditType.objects.get_or_create(
      id=CREDIT_TYPES['editing'],
      defaults={'name': 'editing', 'sort_code': CREDIT_TYPES['editing']})
    site = ExternalSite.objects.create(site='Parts',
                                       matching='parts.example.org')
    code_type = CodeNumberType.objects.create(name='Test code')
    feature_type = FeatureType.objects.get_or_create(
      id=1, defaults={'name': 'feature'})[0]
    link = ExternalLinkRevision, 'object_revision', {'site': site,
                                                     'link': LINK}
    code_number = PublisherCodeNumberRevision, 'issue_revision', {
      'number': CODE_NUMBER, 'number_type': code_type}
    feature_names = [
      (FeatureNameDetailRevision, 'feature_revision',
       {'name': name, 'is_official_name': name == MAIN_NAME})
      for name in (MAIN_NAME, OTHER_NAME)]
    group_names = [
      (GroupNameDetailRevision, 'group_revision',
       {'name': name, 'sort_name': name,
        'is_official_name': name == MAIN_NAME})
      for name in (MAIN_NAME, OTHER_NAME)]
    records = {
      'issue': (IssueRevision, {'series': series, 'number': '100'},
                [link, code_number]),
      'publisher': (PublisherRevision,
                    {'name': MAIN_NAME, 'country': any_country,
                     'year_began': 1960}, [link]),
      'feature': (FeatureRevision,
                  {'name': MAIN_NAME, 'genre': 'humor',
                   'language': any_language, 'feature_type': feature_type},
                  feature_names),
      'group': (GroupRevision,
                {'name': MAIN_NAME, 'sort_name': MAIN_NAME,
                 'language': any_language}, group_names)}

    def make(model_name):
        """Add a record of the model with its parts, and return it."""
        revision_class, values, parts = records[model_name]
        changeset = Changeset.objects.create(
          state=states.OPEN, indexer=any_indexer,
          change_type=CTYPES[model_name])
        record = revision_class.objects.create(changeset=changeset, **values)
        for part_class, parent, part_values in parts:
            part_class.objects.create(changeset=changeset,
                                      **{parent: record}, **part_values)
        for revision in changeset.revisions:
            revision.refresh_from_db()
            revision.commit_to_display()
        changeset.state = states.APPROVED
        changeset.save()
        record.refresh_from_db()
        return record.source

    return make


def _points(client, model_name, record, edits, removed):
    """
    Edit the record on its form as the indexer, tick the delete box of the
    rows of the removed parts, submit, and return the points of the change.
    """
    response = client.post(reverse(
      'reserve_revision', kwargs={'model_name': model_name,
                                  'id': record.id}))
    assert response.status_code == 302
    changeset = Changeset.objects.exclude(state=states.APPROVED).get(
      **{'%srevisions__%s' % (model_name, model_name): record})
    assert response.url == reverse('edit', kwargs={'id': changeset.id})
    if model_name == 'issue':
        # the form of an issue is one step below the page of the change
        row = {'model_name': 'issue',
               'id': changeset.issuerevisions.get().id}
        page = client.get(reverse('edit_revision', kwargs=row))
        action, button = reverse('process_revision', kwargs=row), \
            'save_return'
    else:
        page = client.get(response.url)
        action, button = reverse('process', kwargs={'id': changeset.id}), \
            'submit'
    data = QueryDict(mutable=True)
    _add_form_data(data, page.context['form'])
    for name in FORMSETS:
        if page.context.get(name) is not None:
            _add_formset_data(data, page.context[name])
    for name, field, value in removed:
        row, = [form for form in page.context[name]
                if getattr(form.instance, field) == value]
        data[row.add_prefix('DELETE')] = 'on'
    for field, value in edits.items():
        assert field in data
        data[field] = value
    data[button] = ''
    data['comments'] = 'A comment'
    assert client.post(action, data).status_code == 302
    if model_name == 'issue':
        assert client.post(
          reverse('submit', kwargs={'id': changeset.id}),
          {'comments': 'A comment'}).status_code == 302
    changeset.refresh_from_db()
    assert changeset.state == states.PENDING
    deleted = [revision for revision in changeset.revisions
               if revision.deleted]
    assert len(deleted) == len(removed)
    return changeset.imps


def _points_with_and_without(client, make_record, model_name, removed):
    """
    Return the points of two changes with the same edits of two equal
    records: one that also removes the parts, and one that does not.
    """
    edits = EDITS[model_name]
    without = _points(client, model_name, make_record(model_name), edits, [])
    assert without >= 2
    return _points(client, model_name, make_record(model_name), edits,
                   removed), without


@pytest.mark.django_db
@pytest.mark.parametrize('model_name, part', [
  pytest.param('issue', LINK_PART, id='external-link'),
  pytest.param('issue', CODE_NUMBER_PART, id='code-number'),
  pytest.param('feature', FEATURE_NAME_PART, id='feature-name'),
  pytest.param('group', GROUP_NAME_PART, id='group-name')])
def test_removed_part_adds_one_point(indexer_client, make_record,
                                     model_name, part):
    """A removed part adds 1 point to those of the other fields."""
    points, without = _points_with_and_without(
      indexer_client, make_record, model_name, [part])
    assert points == without + 1


@pytest.mark.django_db
def test_removed_link_of_another_record(indexer_client, make_record):
    """The link of a publisher counts as the link of an issue does."""
    points, without = _points_with_and_without(
      indexer_client, make_record, 'publisher', [LINK_PART])
    assert points == without + 1


@pytest.mark.django_db
def test_two_removed_parts_add_two_points(indexer_client, make_record):
    """Each removed part of one change adds its own point."""
    points, without = _points_with_and_without(
      indexer_client, make_record, 'issue', [LINK_PART, CODE_NUMBER_PART])
    assert points == without + 2


@pytest.mark.django_db
@pytest.mark.parametrize('model_name, part', [
  pytest.param('issue', LINK_PART, id='external-link'),
  pytest.param('issue', CODE_NUMBER_PART, id='code-number'),
  pytest.param('feature', FEATURE_NAME_PART, id='feature-name'),
  pytest.param('group', GROUP_NAME_PART, id='group-name')])
def test_only_a_removed_part_is_one_point(indexer_client, make_record,
                                          model_name, part):
    """A change that only removes a part has 1 point."""
    assert _points(indexer_client, model_name, make_record(model_name), {},
                   [part]) == 1


@pytest.mark.django_db
@pytest.mark.parametrize('model_name, parts', [
  ('issue', 2), ('feature', 2), ('group', 2)])
def test_deleted_record_is_one_point(indexer_client, make_record,
                                     model_name, parts):
    """
    A deleted record has 1 point, however many parts the deletion takes
    with it.
    """
    record = make_record(model_name)
    response = indexer_client.post(
      reverse('delete_revision', kwargs={'model_name': model_name,
                                         'id': record.id}),
      {'comments': 'A comment'})
    assert response.status_code == 302
    changeset = Changeset.objects.exclude(state=states.APPROVED).get(
      **{'%srevisions__%s' % (model_name, model_name): record})
    assert changeset.state == states.PENDING
    revisions = list(changeset.revisions)
    assert len(revisions) == 1 + parts
    assert all(revision.deleted for revision in revisions)
    assert changeset.imps == 1
