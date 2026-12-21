"""
The page after a cover upload offers to edit the issue when data that the
front cover usually shows is missing: the publication date, the price or
the publisher's brand emblem.  The page names the missing fields.  There
is no offer when the issue is reserved by a change.  The button reserves
the issue as the Edit button of the issue page does, so the data goes
through the usual issue edit.
"""
import html as html_module
import io
import os
import re

import pytest
from PIL import Image as pyImage

from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from apps.gcd.models import Issue
from apps.oi import covers, states
from apps.oi.models import Changeset, CoverRevision, CTYPES, \
                           IssueRevision, RevisionLock

BUTTON = 'Add the Missing Data'
DATE = 'Publication date'
PRICE = 'Price'
BRAND = "Publisher's brand emblem"


@pytest.fixture
def media_root(tmp_path):
    """Store the uploaded scans in a temporary media folder."""
    os.makedirs(tmp_path / 'img' / 'gcd' / 'new_covers' / 'tmp')
    with override_settings(MEDIA_ROOT=f'{tmp_path}/'):
        yield tmp_path


@pytest.fixture
def issue_without_date(any_added_issue):
    """The sample issue with its publication date left empty."""
    Issue.objects.filter(id=any_added_issue.id).update(publication_date='')
    return Issue.objects.get(id=any_added_issue.id)


def _without(issue, field):
    """Empty one field of issue and return the issue read again."""
    if field == BRAND:
        issue.brand_emblem.clear()
    else:
        values = {DATE: {'publication_date': ''}, PRICE: {'price': ''}}
        Issue.objects.filter(id=issue.id).update(**values[field])
    return Issue.objects.get(id=issue.id)


def _reserve_url(issue):
    """The address the Edit button of the issue page posts to."""
    return reverse('reserve_revision',
                   kwargs={'model_name': 'issue', 'id': issue.id})


def _upload(client, issue):
    """Upload a cover for issue and return the page shown after it."""
    scan = io.BytesIO()
    pyImage.new('RGB', (400, 600), 'white').save(scan, 'JPEG')
    return client.post(
      reverse('upload_cover', kwargs={'issue_id': issue.id}),
      {'scan': SimpleUploadedFile('cover.jpg', scan.getvalue()),
       'source': 'scanned myself', 'comments': ''}, follow=True)


def _complete_page(client, issue, indexer):
    """The page after the upload of a pending cover of issue."""
    changeset = Changeset.objects.create(
      indexer=indexer, state=states.PENDING, change_type=CTYPES['cover'])
    revision = CoverRevision.objects.create(changeset=changeset, issue=issue)
    return client.get(reverse('upload_cover_complete',
                              kwargs={'revision_id': revision.id}))


def _page_text(response):
    """The page as text, with the HTML entities turned back into signs."""
    assert response.status_code == 200
    return html_module.unescape(response.content.decode())


@pytest.mark.django_db
def test_upload_offers_to_add_the_date(client, any_indexer,
                                       issue_without_date, media_root):
    """The upload leaves the issue free, so the page has the button."""
    client.force_login(any_indexer)

    response = _upload(client, issue_without_date)

    assert response.redirect_chain[-1][0] == reverse(
      'upload_cover_complete',
      kwargs={'revision_id': CoverRevision.objects.get().id})
    html = _page_text(response)
    assert 'action="%s"' % _reserve_url(issue_without_date) in html
    assert BUTTON in html
    assert 'Missing: %s.' % DATE in html


@pytest.mark.django_db
def test_complete_issue_has_no_button(client, any_indexer,
                                      any_added_issue):
    """An issue with date, price and brand emblem gets no button."""
    client.force_login(any_indexer)

    html = _page_text(_complete_page(client, any_added_issue, any_indexer))

    assert _reserve_url(any_added_issue) not in html
    assert BUTTON not in html
    assert 'Missing:' not in html


@pytest.mark.django_db
@pytest.mark.parametrize('field', [DATE, PRICE, BRAND])
def test_each_missing_field_is_named(client, any_indexer, any_added_issue,
                                     field):
    """Each field the cover shows, when empty, gives the button."""
    issue = _without(any_added_issue, field)
    client.force_login(any_indexer)

    html = _page_text(_complete_page(client, issue, any_indexer))

    assert BUTTON in html
    assert 'Missing: %s.' % field in html


@pytest.mark.django_db
def test_all_missing_fields_are_named(any_added_issue):
    """The missing fields come in the order of the issue form."""
    issue = any_added_issue
    for field in (BRAND, PRICE, DATE):
        issue = _without(issue, field)

    assert covers.missing_cover_data(issue) == [DATE, PRICE, BRAND]


@pytest.mark.django_db
def test_no_brand_counts_as_given(client, any_indexer, any_added_issue):
    """The No brand emblem flag says the cover has none: no button."""
    issue = _without(any_added_issue, BRAND)
    Issue.objects.filter(id=issue.id).update(no_brand=True)
    issue = Issue.objects.get(id=issue.id)
    client.force_login(any_indexer)

    html = _page_text(_complete_page(client, issue, any_indexer))

    assert BUTTON not in html
    assert 'Missing:' not in html


@pytest.mark.django_db
def test_price_none_counts_as_given(any_added_issue):
    """[none] is the price of an issue without a printed price."""
    Issue.objects.filter(id=any_added_issue.id).update(price='[none]')

    issue = Issue.objects.get(id=any_added_issue.id)
    assert covers.missing_cover_data(issue) == []


@pytest.mark.django_db
def test_reserved_issue_has_no_button(client, any_indexer,
                                      issue_without_date):
    """An issue reserved by a change gets no button."""
    editing = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN, change_type=CTYPES['issue'])
    RevisionLock.objects.create(locked_object=issue_without_date,
                                changeset=editing)
    client.force_login(any_indexer)

    html = _page_text(_complete_page(client, issue_without_date,
                                     any_indexer))

    assert _reserve_url(issue_without_date) not in html
    assert BUTTON not in html
    assert 'Missing:' not in html


@pytest.mark.django_db
def test_checks_add_no_query_per_field(client, any_indexer, any_added_issue,
                                       django_assert_max_num_queries):
    """Three missing fields cost no more queries than one missing field."""
    client.force_login(any_indexer)
    issue = _without(any_added_issue, DATE)
    with django_assert_max_num_queries(100) as one:
        assert BUTTON in _page_text(
          _complete_page(client, issue, any_indexer))
    issue = _without(_without(issue, PRICE), BRAND)
    with django_assert_max_num_queries(100) as three:
        assert BUTTON in _page_text(
          _complete_page(client, issue, any_indexer))

    assert len(three.captured_queries) == len(one.captured_queries)


@pytest.mark.django_db
def test_button_opens_the_issue_edit(client, any_indexer,
                                     issue_without_date):
    """The button reserves the issue and opens the change of the issue."""
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(any_indexer)
    html = _complete_page(client, issue_without_date,
                          any_indexer).content.decode()
    form = re.search(r'<form method="POST"\s+action="([^"]+)">'
                     r'(?:(?!</form>).)*' + BUTTON, html, re.S)
    assert form, 'no form with the button on the page'

    response = client.post(form.group(1))

    revision = IssueRevision.objects.get(issue=issue_without_date,
                                         changeset__state=states.OPEN)
    assert revision.changeset.indexer == any_indexer
    assert response.status_code == 302
    assert response.url == reverse('edit',
                                   kwargs={'id': revision.changeset.id})
    assert client.get(response.url).status_code == 200
