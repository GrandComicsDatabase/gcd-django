"""
Copy from another issue: one checkbox for each row of issue credits.

The page that copies fields from another issue (Copy From Preceding
Issue and the like) shows the issue credits in two rows, "Editing" and,
after ballot 382 (https://www.comics.org/voting/ballot/382/),
"Publishing and Business". Each row has its own checkbox, and each
checkbox copies and removes only the credits that its row shows, so that
ticking Editing does not remove a publisher credit that the page did not
show in that row.
"""
import pytest

from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.gcd.models import CreditType
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi.models import IssueCreditRevision, IssueRevision
from apps.stddata.models import Date, Script

# The id that the migration of the tiers gives the new credit type.
PUBLISHING_AND_BUSINESS = 15


@pytest.fixture
def credit_types(db):
    """The two types of the issue credits, with the names of the site."""
    return (
      CreditType.objects.get_or_create(
        id=CREDIT_TYPES['editing'],
        defaults={'name': 'editing', 'sort_code': 50})[0],
      CreditType.objects.get_or_create(
        id=PUBLISHING_AND_BUSINESS,
        defaults={'name': 'publishing and business',
                  'sort_code': 60})[0])


@pytest.fixture
def copying_client(client, any_indexer):
    """A client logged in as the indexer of both changesets."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(any_indexer)
    return client


def _credit(revision, name, credit_type, credit_name):
    """Put a credit of a new creator of the name on an issue revision."""
    creator = CreatorNameDetail.objects.create(
      name=name, is_official_name=True,
      in_script=Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0],
      creator=Creator.objects.create(
        gcd_official_name=name, sort_name=name,
        birth_date=Date.objects.create()))
    return IssueCreditRevision.objects.create(
      changeset=revision.changeset, issue_revision=revision,
      creator=creator, credit_type=credit_type, credit_name=credit_name)


@pytest.fixture
def base_issue_revision(any_added_issue, any_variant_adding_changeset):
    """
    The revision of the base issue in the changeset that adds the
    variant, as a variant changeset has it, made before the variant's.
    """
    return IssueRevision.clone(data_object=any_added_issue,
                               changeset=any_variant_adding_changeset)


@pytest.fixture
def issues(any_added_issue, any_added_issue_rev, base_issue_revision,
           any_added_variant_rev, credit_types):
    """
    The approved issue that the credits are copied from, with an editor
    and a publisher, and the revision of a new variant that they are
    copied to, with an editor and a publisher of its own.
    """
    editing, business = credit_types
    _credit(any_added_issue_rev, 'Other Editor', editing, 'editor')
    _credit(any_added_issue_rev, 'Other Publisher', business, 'publisher')
    _credit(any_added_variant_rev, 'Own Editor', editing, 'editor')
    _credit(any_added_variant_rev, 'Own Publisher', business, 'publisher')
    return any_added_issue, any_added_variant_rev


def _url(issues):
    """The address of the copy page from the issue to the revision."""
    issue, revision = issues
    return reverse('compare_issues_copy',
                   kwargs={'issue_revision_id': revision.id,
                           'issue_id': issue.id})


def _active(revision, credit_type):
    """The creator names of the active credits of the type, sorted."""
    return sorted(revision.issue_credit_revisions.filter(
      deleted=False, credit_type=credit_type)
      .values_list('creator__name', flat=True))


@pytest.mark.django_db
def test_copy_page_has_a_checkbox_for_publishing_and_business(
      copying_client, issues):
    """The Publishing and Business row has its own checkbox."""
    page = copying_client.get(_url(issues))

    assert page.status_code == 200
    content = page.content.decode()
    assert ('name="field_to_copy" value="publishing_and_business"'
            in content)
    assert 'name="field_to_copy" value="editing"' in content


@pytest.mark.django_db
def test_editing_checkbox_copies_and_removes_editing_credits_only(
      copying_client, issues, credit_types):
    """
    Editing copies the editor of the other issue and removes this
    issue's own editor; the publishers of both issues stay as they are.
    """
    response = copying_client.post(_url(issues),
                                   {'field_to_copy': ['editing']})

    assert response.status_code == 302
    revision = issues[1]
    editing, business = credit_types
    assert _active(revision, editing) == ['Other Editor']
    assert _active(revision, business) == ['Own Publisher']


@pytest.mark.django_db
def test_business_checkbox_copies_and_removes_business_credits_only(
      copying_client, issues, credit_types):
    """
    Publishing and Business copies the publisher of the other issue and
    removes this issue's own publisher; the editors stay as they are.
    """
    response = copying_client.post(
      _url(issues), {'field_to_copy': ['publishing_and_business']})

    assert response.status_code == 302
    revision = issues[1]
    editing, business = credit_types
    assert _active(revision, business) == ['Other Publisher']
    assert _active(revision, editing) == ['Own Editor']
