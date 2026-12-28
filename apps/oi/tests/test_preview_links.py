"""
The preview of a change links only to records that the site has.

"Preview changes" on the compare page opens the page of the record as the
change would leave it. A new record has no id before its approval, thus
the preview shows its data as text and leaves out what only leads to
other pages of the record. The public page and the preview of an edit
keep all links.
"""
import re
from urllib.parse import urljoin

import pytest
from django.urls import reverse

from apps.gcd.models import Cover, VCS_Codes
from apps.oi.tests.test_preview_credit_labels import (
    _get, _preview, _reserve)
from apps.oi.tests.test_preview_keywords import ROW_TYPES

# the counts of a page that link to a list: the type, the label of the
# count and the end of the address of the list
COUNT_LINKS = [
    ('publisher', 'Number of Ongoing Series', 'current_series/'),
    ('publisher', 'Number of Issues', 'issues/'),
    ('printer', 'Number of Issues', 'issues/'),
    ('indicia_printer', 'Number of Issues', 'issues/'),
]

# the records whose page has lists or buttons of its own: the type, the
# fixture of a saved record and the fixture of the change that adds one
RECORDS = {name: (name, *ROW_TYPES[name])
           for name in ('publisher', 'brand_group', 'brand', 'printer')}
RECORDS.update({
    'series': ('series', 'any_added_series', 'any_added_series_rev'),
    'issue': ('issue', 'any_added_issue', 'any_added_issue_rev'),
    'variant': ('issue', 'any_added_variant', 'any_added_variant_rev'),
    'award': ('award', 'any_added_award', 'any_added_award_rev'),
    'universe': ('universe', 'any_added_universe',
                 'any_added_universe_rev'),
    'creator': ('creator', 'any_added_creator', 'any_added_creator_rev'),
    'character': ('character', 'any_added_character',
                  'any_added_character_rev'),
})

# the addresses of these lists and buttons, with the id of the record as
# {0}; those of the counts are in COUNT_LINKS
ISSUE_LINKS = [
    '/issue/{0}/cache/', '/issue/{0}/add_to_collection/',
    'https://my.comics.org/issue/{0}/', '/issue/{0}/image/']
RECORD_LINKS = {
    'publisher': [
        '/publisher/{0}/monthly_covers_on_sale/',
        '/publisher/{0}/monthly_covers_pub_date/',
        '/publisher/{0}/monthly_issues_on_sale/',
        '/publisher/{0}/monthly_issues_pub_date/',
        '/publisher/{0}/creators/', '/indicia_publisher/add/parent/{0}/',
        '/brand_group/add/parent/{0}/', '/brand/add/publisher/{0}/',
        '/series/add/publisher/{0}/'],
    'brand_group': ['/brand/add/group/{0}/'],
    'brand': ['/brand/{0}/upload_image/BrandScan/',
              '/brand_use/add/brand/{0}/'],
    'printer': ['/indicia_printer/add/parent/{0}/'],
    'series': [
        '/series/{0}/details/', '/series/{0}/details/timeline/',
        '/series/{0}/details/index_status/', '/series/{0}/overview/',
        '/series/{0}/details/creators/',
        '/series/{0}/details/creator_names/', '/series/{0}/characters/',
        '/series/{0}/reprints_in_language/', '/series/{0}/add_issues/',
        '/series_bond/add/{0}/', '/series/{0}/add_to_collection/',
        'https://my.comics.org/series/{0}/'],
    'issue': ['/issue/{0}/add_variant_issue/'] + ISSUE_LINKS,
    'variant': ISSUE_LINKS,
    'award': ['/award/{0}/received_award/add/'],
    'universe': [
        '/universe/{0}/characters/', '/universe/{0}/groups/',
        '/universe/{0}/issues/', '/universe/{0}/sequences/'],
    'creator': [
        '/creator/{0}/issues/', '/creator/{0}/overview/',
        '/creator/{0}/edited_issues/', '/creator/{0}/covers/',
        '/creator/{0}/series/', '/creator/{0}/characters/',
        '/creator/{0}/features/', '/creator/{0}/sequences/',
        '/creator/{0}/creators/'],
    'character': [
        '/character/{0}/creators/', '/character/{0}/creator_names/',
        '/character/{0}/issues/', '/character/{0}/covers/',
        '/character/{0}/series/', '/character/{0}/features/',
        '/character/{0}/characters/', '/character/{0}/groups/',
        '/character/{0}/sequences/', '/character/{0}/relation/add/',
        '/character/{0}/membership/add/'],
}

pytestmark = pytest.mark.django_db


def _addresses(page):
    """Return every address that a link or a form of the page opens."""
    return re.findall(r"""\s(?:href|action|hx-get)=\s*["']([^"']*)""", page)


def _edit_preview(client, editor, record, model_name):
    """Reserve the record on the site and return the preview of it."""
    changeset = _reserve(client, editor, record, model_name)
    return _preview(client, editor,
                    record.revisions.get(changeset=changeset), model_name)


def _name_parts(page, name):
    """Return how the page shows the name in its lists of names."""
    page = page[page.index('Name:</h3>'):]
    return re.findall(rf'(<a [^>]*>)?\s*{name}\s*<', page)


def _cover_link(page):
    """Return the address behind the cover of the issue, if any."""
    cover = page[:page.index('Cover Gallery</a>')]
    return re.findall('(?:<a href="([^"]*)">)?'
                      '<img [^>]*alt="Cover Thumbnail for [^>]*>', cover)


def _count(page, label):
    """Return the HTML of the count that stands behind this label."""
    counts = re.findall(rf'{label}:</span>(.*?)</li>', page, re.DOTALL)
    assert len(counts) == 1
    return counts[0].strip()


@pytest.mark.parametrize('model_name, label, list_url', COUNT_LINKS)
def test_preview_of_a_new_record_shows_count_without_link(
  client, editor, request, model_name, label, list_url):
    """A record that no save has made yet has no list to open."""
    revision = request.getfixturevalue(ROW_TYPES[model_name][1])
    assert revision.source is None

    page = _preview(client, editor, revision, model_name)

    assert _count(page, label) == '0'


@pytest.mark.parametrize('model_name, label, list_url', COUNT_LINKS)
def test_count_of_a_saved_record_links_to_its_list(
  client, editor, request, model_name, label, list_url):
    """The public page and the preview of an edit open the same list."""
    record = request.getfixturevalue(ROW_TYPES[model_name][0])
    link = f'/{model_name}/{record.id}/{list_url}'

    public_page = _get(client, editor, record.get_absolute_url())
    preview = _edit_preview(client, editor, record, model_name)

    for page in (public_page, preview):
        assert re.fullmatch(rf"""<a href=["']{link}["']>\s*0</a>""",
                            _count(page, label))
    _get(client, editor, link)


@pytest.mark.parametrize('kind', RECORDS)
def test_preview_of_a_new_record_opens_no_record_0(client, editor, request,
                                                   kind):
    """No link and no button asks the site for a record with the id 0."""
    model_name, _, added = RECORDS[kind]
    revision = request.getfixturevalue(added)
    assert revision.source is None

    page = _preview(client, editor, revision, model_name)

    assert [url for url in _addresses(page) if '/0/' in url] == []


@pytest.mark.parametrize('kind', RECORDS)
def test_saved_record_keeps_its_lists_and_buttons(client, editor, request,
                                                  kind):
    """The public page and the preview of an edit have all of them."""
    model_name, saved, _ = RECORDS[kind]
    record = request.getfixturevalue(saved)
    links = {link.format(record.id) for link in RECORD_LINKS[kind]}

    public_page = _get(client, editor, record.get_absolute_url())
    preview = _edit_preview(client, editor, record, model_name)

    for page in (public_page, preview):
        assert links - set(_addresses(page)) == set()


@pytest.mark.parametrize('kind', ['issue', 'variant'])
def test_preview_of_a_new_issue_says_that_it_has_no_scans(
  client, editor, request, kind):
    """The words stay, only the link to the page of the scans goes."""
    revision = request.getfixturevalue(RECORDS[kind][2])

    page = _preview(client, editor, revision)

    # the page has the box twice: side column and narrow screen
    assert len(re.findall(r'<li>\s*No Issue Scans</li>', page)) == 2


@pytest.mark.parametrize('model_name, names', [
  ('creator', ['Test Creator', 'Other Name']),
  ('character', ['Test Hero'])])
@pytest.mark.parametrize('fixture', ['any_added_%s_rev', 'any_added_%s'])
def test_preview_shows_names_without_link(client, editor, request,
                                          model_name, names, fixture):
    """
    The names in a change are revisions: a link with such an id would
    open the list of another name or of none.
    """
    record = request.getfixturevalue(fixture % model_name)
    if fixture.endswith('_rev'):
        page = _preview(client, editor, record, model_name)
    else:
        page = _edit_preview(client, editor, record, model_name)

    for name in names:
        assert _name_parts(page, name) == ['']


@pytest.mark.parametrize('model_name, names, list_url', [
  ('creator', ['Test Creator', 'Other Name'], 'creator_name_sequences'),
  ('character', ['Test Hero'], 'character_name_issues')])
def test_public_page_links_names_to_their_lists(client, editor, request,
                                                model_name, names, list_url):
    """Each saved name opens the list of the sequences or issues of it."""
    record = request.getfixturevalue('any_added_' + model_name)
    page = _get(client, editor, record.get_absolute_url())

    for name in names:
        saved = record.active_names().get(name=name)
        link = reverse(list_url, args=[saved.id])
        parts = _name_parts(page, name)
        assert [re.findall('["\'](.*?)["\']', part) for part in parts] \
            == [[link]]
        _get(client, editor, link)


def test_cover_of_a_saved_issue_links_to_its_cover_page(client, editor,
                                                        any_added_issue):
    """The public page and the preview of an edit open the same page."""
    Cover.objects.create(issue=any_added_issue)
    cover_page = f'/issue/{any_added_issue.id}/cover/4/'
    public_url = any_added_issue.get_absolute_url()

    public_page = _get(client, editor, public_url)
    changeset = _reserve(client, editor, any_added_issue)
    preview_url = reverse('preview_revision', kwargs={
      'model_name': 'issue', 'id': changeset.issuerevisions.get().id})
    preview = _get(client, editor, preview_url)

    for url, page in ((public_url, public_page), (preview_url, preview)):
        assert [urljoin(url, link) for link in _cover_link(page)] \
            == [cover_page]
    _get(client, editor, cover_page)


def test_new_variant_shows_the_cover_of_its_base_without_link(
  client, editor, any_added_variant_rev):
    """The new variant has no cover page of its own yet."""
    Cover.objects.create(issue=any_added_variant_rev.variant_of)
    any_added_variant_rev.variant_cover_status = VCS_Codes.NO_DIFFERENCE
    any_added_variant_rev.save()

    page = _preview(client, editor, any_added_variant_rev)

    assert _cover_link(page) == ['']
