import pytest

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import strip_tags

from apps.gcd.models import (
  Creator, CreatorNameDetail, CreditType, Issue, Publisher, Series, Story,
  StoryCredit)
from apps.gcd.models.story import CREDIT_TYPES, STORY_TYPES
from apps.stddata.models import Country, Language, Script


def _series(issue_count):
    """A series with issues numbered from 1, for the runs pages."""
    country = Country.objects.get(code='us')
    series = Series.objects.create(
      name='Some Series', country=country, year_began=2020,
      language=Language.objects.get(code='en'),
      publisher=Publisher.objects.get_or_create(
        name='Some Publisher', defaults={'country': country})[0])
    Issue.objects.bulk_create(Issue(series=series, number=str(number),
                                    sort_code=number)
                              for number in range(1, issue_count + 1))
    return series


def _name(name, sort_name=None):
    """A creator and the name that a credit links to."""
    script = Script.objects.get_or_create(id=Script.LATIN_PK, defaults={
      'code': 'Latn', 'name': 'Latin', 'number': Script.LATIN_PK})[0]
    creator = Creator.objects.create(gcd_official_name=name,
                                     sort_name=sort_name or name)
    return CreatorNameDetail.objects.create(name=name, creator=creator,
                                            in_script=script)


def _url(credit, series):
    """The address of the runs page of a series for a credit type."""
    return '/series/%d/details/%s_runs/' % (series.id, credit)


def _rows(client, series, cells=strip_tags):
    """The rows of the script runs and of the pencils runs, and the
    content of the two pages."""
    rows, content = [], []
    for credit in ('script', 'pencils'):
        response = client.get(_url(credit, series))
        assert response.status_code == 200
        rows.append([tuple(cells(cell) for cell in row)
                     for row in response.context['table'].rows])
        content.append(response.content.decode())
    return rows, content


def _story(issue, pages, script=(), pencils=(), number=1,
           type_name='comic story', deleted=False):
    """A story of an issue with its script and pencils credits."""
    story = Story.objects.create(issue=issue, sequence_number=number,
                                 page_count=pages, deleted=deleted,
                                 type_id=STORY_TYPES[type_name])
    for credit_name, names in (('script', script), ('pencils', pencils)):
        type_id = CREDIT_TYPES[credit_name]
        credit_type = CreditType.objects.get_or_create(id=type_id, defaults={
          'name': credit_name, 'sort_code': type_id})[0]
        for name in names:
            StoryCredit.objects.create(story=story, creator=name,
                                       credit_type=credit_type)
    return story


@pytest.mark.django_db
def test_runs_group_the_issues_with_the_same_creators(client):
    """Issues in a row with the same creators make one run (#666)."""
    series = _series(6)
    issue = dict(enumerate(series.active_issues(), start=1))
    writer, some, other = (_name('Some Writer'), _name('Some Penciller'),
                           _name('Other Penciller'))
    _story(issue[1], 20, [writer], [some])
    # the longest comic story counts, and a deleted credit does not
    _story(issue[2], 5, pencils=[other], number=2)
    story = _story(issue[2], 22, [writer], [some, other])
    StoryCredit.objects.filter(story=story, creator=other).update(deleted=True)
    _story(issue[3], 22, [writer], [other])
    # no comic story, or only a deleted one, ends a run
    _story(issue[4], 1, pencils=[other], type_name='cover')
    _story(issue[4], 22, pencils=[other], number=2, deleted=True)
    # two pencillers on one story make one run
    _story(issue[5], 22, [writer], [other, some])
    _story(issue[6], 22, pencils=[some, other])
    variant = Issue.objects.create(series=series, number='2', sort_code=7,
                                   variant_of=issue[2])
    _story(variant, 30, pencils=[other])

    rows, content = _rows(client, series)

    assert rows == [
      [('#1 - #3', 'Some Writer'), ('#4', 'no main story'),
       ('#5', 'Some Writer'), ('#6', 'no linked credit')],
      [('#1 - #2', 'Some Penciller'), ('#3', 'Other Penciller'),
       ('#4', 'no main story'),
       ('#5 - #6', 'Other Penciller, Some Penciller')]]
    assert '>Script</th>' in content[0] and '>Pencils</th>' in content[1]
    assert '<a href="%s">#1</a> - <a href="%s">#2</a>' % (
      issue[1].get_absolute_url(), issue[2].get_absolute_url()) in content[1]
    # the series page links to the runs
    page = client.get(reverse('show_series', args=[series.id])).content
    for credit in ('script', 'pencils'):
        assert "href='%s'>" % _url(credit, series) in page.decode()


@pytest.mark.django_db
def test_runs_link_each_creator_once_in_sort_order(client):
    """A run names each creator once, in the order of the sort names."""
    series = _series(3)
    issue = dict(enumerate(series.active_issues(), start=1))
    anna = _name('Anna Writer', 'Writer, Anna')
    bert = _name('Bert Author', 'Author, Bert')
    # another name of the same creator, credited on the same story
    alias = CreatorNameDetail.objects.create(
      name='A. Writer', creator=anna.creator, in_script=anna.in_script)
    _story(issue[1], 22, [anna, alias, bert], [bert])
    _story(issue[2], 22, [bert, anna], [bert])
    _story(issue[3], 22, [bert], [bert])

    rows, _ = _rows(client, series, cells=str)

    link = '<a href="{}">{}</a>'.format
    number = {n: link(issue[n].get_absolute_url(), '#%d' % n)
              for n in issue}
    name = {creator: link(creator.creator.get_absolute_url(),
                          creator.creator.gcd_official_name)
            for creator in (anna, bert)}
    assert rows == [
      [(number[1] + ' - ' + number[2], name[bert] + ', ' + name[anna]),
       (number[3], name[bert])],
      [(number[1] + ' - ' + number[3], name[bert])]]


@pytest.mark.django_db
def test_runs_take_the_first_of_the_longest_comic_stories(client):
    """Of two comic stories with the most pages, the first one in the
    issue is the main story."""
    series = _series(1)
    issue = series.active_issues().get()
    _story(issue, 22, [_name('Second Writer')], number=2)
    _story(issue, 22, [_name('First Writer')], number=1)

    rows, _ = _rows(client, series)

    assert rows[0] == [('#1', 'First Writer')]


@pytest.mark.django_db
def test_runs_need_no_query_per_issue(client):
    """A series of 20 issues needs the queries of a series of 1."""
    small, large = _series(1), _series(20)
    names = [_name('Some Writer'), _name('Some Penciller')]
    for number, issue in enumerate(Issue.objects.order_by('pk')):
        _story(issue, 22, [names[0]], [names[number % 2]])
    client.get(_url('pencils', small))

    with CaptureQueriesContext(connection) as small_queries:
        client.get(_url('pencils', small))
    with CaptureQueriesContext(connection) as large_queries:
        response = client.get(_url('pencils', large))

    assert response.status_code == 200

    assert len(response.context['table'].rows) == 20
    assert len(large_queries) == len(small_queries)


@pytest.mark.django_db
def test_runs_show_one_hundred_runs_per_page(client):
    """The runs page shows 100 runs per page, as the other lists do."""
    series = _series(101)
    names = [_name('Some Penciller'), _name('Other Penciller')]
    for number, issue in enumerate(series.active_issues().order_by('pk')):
        _story(issue, 22, pencils=[names[number % 2]])
    url = _url('pencils', series)

    first, last = client.get(url), client.get(url, {'page': 2})

    assert (first.status_code, last.status_code) == (200, 200)
    assert [strip_tags(row.get_cell('issues'))
            for row in first.context['table'].paginated_rows] == [
      '#%d' % number for number in range(1, 101)]
    assert [strip_tags(row.get_cell('issues'))
            for row in last.context['table'].paginated_rows] == ['#101']
    assert '1 to 100 of 101 runs' in ' '.join(first.content.decode().split())
