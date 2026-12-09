"""Fixtures for the tests of bulk changes."""
import pytest

from django.contrib.auth.models import Permission, User

from apps.indexer.models import Indexer
from apps.mycomics.models import Collector, ConditionGradeScale
from apps.oi import states
from apps.oi.models import (
    Changeset, IndiciaPublisherRevision, IssueRevision, CTYPES,
    _get_revision_lock)


@pytest.fixture
def bulk_change(any_indexer):
    """
    Return a function that builds a bulk change of issues by hand: for
    each issue a lock and a cloned revision with the given values, in a
    new OPEN bulk change of any_indexer or in the given changeset.
    """
    def build(issues, changeset=None, **values):
        if changeset is None:
            changeset = Changeset.objects.create(
              indexer=any_indexer, state=states.OPEN,
              change_type=CTYPES['bulk'])
        for issue in issues:
            assert _get_revision_lock(issue, changeset) is not None
            revision = IssueRevision.clone(data_object=issue,
                                           changeset=changeset)
            for name, value in values.items():
                setattr(revision, name, value)
            revision.save()
        return changeset
    return build


@pytest.fixture
def approve_change(any_approver):
    """Return a function that submits a change and approves it."""
    def approve(changeset):
        changeset.submit()
        changeset.assign(any_approver)
        changeset.approve()
    return approve


@pytest.fixture
def indicia_publisher_add_values(indicia_publisher_add_values):
    """
    The values of the shared fixture with years that cover 1947, the key
    date of the approved issues, so that their edit form offers it.
    """
    return dict(indicia_publisher_add_values, year_began=1940)


@pytest.fixture
def approved_issues(any_added_issue, any_adding_changeset):
    """Three approved issues of one series."""
    issues = [any_added_issue]
    for number in ('43', '44'):
        revision = IssueRevision(
          changeset=any_adding_changeset, number=number, after=issues[-1],
          series=any_added_issue.series, no_title=True, no_volume=True,
          indicia_publisher=any_added_issue.indicia_publisher,
          publication_date='January 1947', key_date='1947-01-00',
          price='0.10 USD', indicia_frequency='monthly')
        revision.save()
        revision.commit_to_display()
        issues.append(revision.issue)
    return issues


@pytest.fixture
def approved_variant(approved_issues, any_adding_changeset):
    """An approved variant of the last of the approved issues."""
    base = approved_issues[-1]
    revision = IssueRevision(
      changeset=any_adding_changeset, number=base.number, after=base,
      series=base.series, variant_of=base, variant_name='Direct',
      no_title=True, no_volume=True,
      indicia_publisher=base.indicia_publisher,
      publication_date='January 1947', key_date='1947-01-00',
      price='0.10 USD', indicia_frequency='monthly')
    revision.save()
    revision.commit_to_display()
    return revision.issue


@pytest.fixture
def add_indicia_publisher(indicia_publisher_add_values,
                          any_adding_changeset):
    """
    Return a function that adds an approved indicia publisher with the
    given name and certain years.
    """
    def add(name, began, ended):
        revision = IndiciaPublisherRevision(
          changeset=any_adding_changeset,
          **dict(indicia_publisher_add_values, name=name, year_began=began,
                 year_ended=ended, year_began_uncertain=False,
                 year_ended_uncertain=False))
        revision.save()
        revision.commit_to_display()
        return revision.indicia_publisher
    return add


@pytest.fixture
def any_approver(any_country):
    """An indexer who may reserve and approve changes."""
    user = User.objects.create_user('approver', email='noreply@comics.org',
                                    password='approver')
    Indexer.objects.create(user=user, country=any_country)
    user.user_permissions.add(*Permission.objects.filter(
      content_type__app_label='indexer',
      codename__in=['can_reserve', 'can_approve']))
    return user


@pytest.fixture
def indexer(any_indexer, any_language):
    """An indexer with the collector that a confirmed account gets."""
    Collector.objects.create_collector(
      any_indexer,
      grade_system=ConditionGradeScale.objects.create(name='Test scale'),
      default_language=any_language)
    return any_indexer


@pytest.fixture
def reserving_indexer(indexer):
    """An indexer who may reserve changes."""
    indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    return indexer
