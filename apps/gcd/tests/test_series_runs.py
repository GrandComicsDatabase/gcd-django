import re

import polib
import pytest

from django.contrib.auth.models import User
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


# the credit types of the runs page, in the order of its choice
RUN_CREDITS = ('script', 'pencils', 'inks', 'colors', 'letters')


def _url(series, credit=None):
    """The address of the runs page of a series, for a credit type when
    one is given."""
    url = '/series/%d/details/creator_runs/' % series.id
    if credit:
        url += '?credit_type=%d' % CREDIT_TYPES[credit]
    return url


def _rows(client, series, cells=strip_tags, credits=('script', 'pencils')):
    """The rows of the runs of each credit type in credits, and the
    content of their pages."""
    rows, content = [], []
    for credit in credits:
        response = client.get(_url(series, credit))
        assert response.status_code == 200
        rows.append([tuple(cells(cell) for cell in row)
                     for row in response.context['table'].rows])
        content.append(response.content.decode())
    return rows, content


def _choice(content):
    """The options of the credit type choice of a runs page, as pairs of
    label and selected."""
    select = re.search(r'<select name="credit_type"[^>]*>(.*?)</select>',
                       content, re.DOTALL)
    assert select, 'no credit type choice on the page'
    return [(label, bool(selected)) for selected, label in re.findall(
      r'<option value="[^"]*"( selected)?>([^<]*)</option>', select[1])]


def _story(issue, pages, script=(), pencils=(), number=1,
           type_name='comic story', deleted=False, **credits):
    """A story of an issue with its script and pencils credits, and the
    credits of the other types given by their name (inks=, editing=)."""
    story = Story.objects.create(issue=issue, sequence_number=number,
                                 page_count=pages, deleted=deleted,
                                 type_id=STORY_TYPES[type_name])
    credits.update(script=script, pencils=pencils)
    for credit_name, names in credits.items():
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
    assert "href='%s'>" % _url(series) in page.decode()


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
def test_runs_order_creators_with_the_same_sort_name(client):
    """Creators with the same sort name stand in the order in which they
    came into the database, whatever credit was entered first."""
    series = _series(3)
    issue = dict(enumerate(series.active_issues(), start=1))
    older, younger = (_name('John Smith (b. %d)' % year, 'Smith, John')
                      for year in (1940, 1970))
    _story(issue[1], 22, [younger, older])
    _story(issue[2], 22, [younger])
    _story(issue[3], 22, [older, younger])

    rows, _ = _rows(client, series, credits=('script',))

    both = 'John Smith (b. 1940), John Smith (b. 1970)'
    assert rows[0] == [('#1', both), ('#2', 'John Smith (b. 1970)'),
                       ('#3', both)]


@pytest.mark.django_db
def test_runs_take_the_first_of_the_longest_comic_stories(client):
    """Of the comic stories with the most pages, the first one in the
    issue is the main story, in whatever order they were entered."""
    series = _series(1)
    issue = series.active_issues().get()
    _story(issue, 22, [_name('Second Writer')], number=2)
    _story(issue, 22, [_name('First Writer')], number=1)
    _story(issue, 22, [_name('Third Writer')], number=3)

    rows, _ = _rows(client, series)

    assert rows[0] == [('#1', 'First Writer')]


@pytest.mark.django_db
def test_runs_need_no_query_per_issue(client):
    """A series of 20 issues needs the queries of a series of 1."""
    small, large = _series(1), _series(20)
    names = [_name('Some Writer'), _name('Some Penciller')]
    for number, issue in enumerate(Issue.objects.order_by('pk')):
        _story(issue, 22, [names[0]], inks=[names[number % 2]])
    client.get(_url(small, 'inks'))

    with CaptureQueriesContext(connection) as small_queries:
        client.get(_url(small, 'inks'))
    with CaptureQueriesContext(connection) as large_queries:
        response = client.get(_url(large, 'inks'))

    assert response.status_code == 200

    assert len(response.context['table'].rows) == 20
    assert len(large_queries) == len(small_queries)


@pytest.mark.django_db
def test_runs_read_the_names_of_the_issues_with_the_issues(client):
    """The name of an issue of a run, which the error report of a failed
    request reads, needs no query of its own."""
    series = _series(3)
    response = client.get(_url(series))
    issues = [issue for run in response.context['table'].data
              for issue in run['issues']]

    with CaptureQueriesContext(connection) as queries:
        names = [str(issue) for issue in issues]

    assert names == ['%s #%d' % (series, number) for number in (1, 2, 3)]
    assert len(queries) == 0


@pytest.mark.django_db
def test_runs_show_one_hundred_runs_per_page(client):
    """The runs page shows 100 runs per page, as the other lists do."""
    series = _series(101)
    names = [_name('Some Penciller'), _name('Other Penciller')]
    for number, issue in enumerate(series.active_issues().order_by('pk')):
        _story(issue, 22, pencils=[names[number % 2]])
    url = _url(series, 'pencils')

    first, last = client.get(url), client.get(url + '&page=2')

    assert (first.status_code, last.status_code) == (200, 200)
    assert [strip_tags(row.get_cell('issues'))
            for row in first.context['table'].paginated_rows] == [
      '#%d' % number for number in range(1, 101)]
    assert [strip_tags(row.get_cell('issues'))
            for row in last.context['table'].paginated_rows] == ['#101']
    assert '1 to 100 of 101 runs' in ' '.join(first.content.decode().split())


@pytest.mark.django_db
def test_runs_for_each_credit_type(client):
    """The runs page shows the runs of each of the five credit types of
    the series Creator List, chosen on the page; editing is not one."""
    series = _series(3)
    issue = dict(enumerate(series.active_issues(), start=1))
    names = {credit: _name('Some %s' % credit.capitalize())
             for credit in RUN_CREDITS + ('editing',)}
    other = _name('Other Creator')
    for number in (1, 2):
        _story(issue[number], 22, **{credit: [names[credit]]
                                     for credit in names})
    _story(issue[3], 22, **{credit: [other] for credit in names})

    rows, content = _rows(client, series, credits=RUN_CREDITS)

    for credit, credit_rows, page in zip(RUN_CREDITS, rows, content):
        label = credit.capitalize()
        assert credit_rows == [('#1 - #2', 'Some %s' % label),
                               ('#3', 'Other Creator')]
        assert '>%s</th>' % label in page
        assert 'of the %s credits on the main stories of' % credit in page
        assert _choice(page) == [
          (choice.capitalize(), choice == credit)
          for choice in RUN_CREDITS]
        assert 'Some Editing' not in page


@pytest.mark.django_db
def test_runs_show_script_without_a_choice(client):
    """Without a chosen credit type, or with an empty one, the runs page
    shows the script runs, with Script chosen."""
    series = _series(1)
    _story(series.active_issues().get(), 22, [_name('Some Writer')],
           [_name('Some Penciller')])

    for url in (_url(series), _url(series) + '?credit_type='):
        response = client.get(url)

        assert response.status_code == 200
        assert [tuple(strip_tags(cell) for cell in row)
                for row in response.context['table'].rows] == [
          ('#1', 'Some Writer')]
        assert _choice(response.content.decode())[0] == ('Script', True)


@pytest.mark.django_db
@pytest.mark.parametrize('value', ['9', '6', 'script'])
def test_runs_show_script_for_a_choice_not_offered(client, value):
    """A credit type that the choice does not offer shows the page as
    without a choice, as the keyword page does with a type of object that
    it does not offer: the script runs, with Script chosen."""
    series = _series(1)
    _story(series.active_issues().get(), 22, [_name('Some Writer')],
           [_name('Some Penciller')], editing=[_name('Some Editor')])

    response = client.get(_url(series), {'credit_type': value})

    assert response.status_code == 200
    assert [tuple(strip_tags(cell) for cell in row)
            for row in response.context['table'].rows] == [
      ('#1', 'Some Writer')]
    assert _choice(response.content.decode()) == [
      (choice.capitalize(), choice == 'script') for choice in RUN_CREDITS]


@pytest.mark.django_db
def test_runs_choice_follows_the_list_after_back(client):
    """The browser does not put an older choice back into the menu, so
    after its Back button the menu names the credit type of the list."""
    content = client.get(_url(_series(1), 'inks')).content.decode()

    menu = re.search(r'<select name="credit_type"[^>]*>', content)[0]
    assert 'autocomplete="off"' in menu


@pytest.mark.django_db
def test_runs_keep_the_credit_type_on_the_next_page(client):
    """The links to the other pages keep the chosen credit type."""
    series = _series(101)
    names = [_name('Some Inker'), _name('Other Inker')]
    for number, issue in enumerate(series.active_issues().order_by('pk')):
        _story(issue, 22, [_name('Some Writer')], inks=[names[number % 2]])
    url = _url(series, 'inks')

    first, last = client.get(url), client.get(url + '&page=2')

    assert (first.status_code, last.status_code) == (200, 200)
    assert 'credit_type=%d&amp;page=2' % CREDIT_TYPES['inks'] \
        in first.content.decode()
    assert [tuple(strip_tags(cell) for cell in row)
            for row in last.context['table'].paginated_rows] == [
      ('#101', 'Some Inker')]


@pytest.mark.django_db
def test_series_page_links_the_runs_once(client):
    """The series page has one link, Creator Runs, to the runs page; the
    two pages of the script and of the pencils runs are gone."""
    series = _series(1)

    page = client.get(reverse('show_series', args=[series.id]))

    content = page.content.decode()
    assert re.findall(r"href='%s'>\s*([^<]*?)\s*</a>" % re.escape(
      _url(series)), content) == ['Creator Runs']
    assert 'script_runs' not in content and 'pencils_runs' not in content
    for old in ('script', 'pencils'):
        response = client.get(
          '/series/%d/details/%s_runs/' % (series.id, old))
        assert response.status_code == 404


@pytest.mark.django_db
def test_runs_need_the_same_queries_for_each_credit_type(client):
    """Each of the five credit types needs the same number of queries
    on the same series."""
    series = _series(5)
    writer, artist = _name('Some Writer'), _name('Some Artist')
    for issue in series.active_issues():
        _story(issue, 22, [writer], [artist], inks=[artist],
               colors=[artist], letters=[writer])
    client.get(_url(series, 'script'))

    counts = []
    for credit in RUN_CREDITS:
        with CaptureQueriesContext(connection) as queries:
            response = client.get(_url(series, credit))
        assert response.status_code == 200
        counts.append(len(queries))

    assert counts == [counts[0]] * len(RUN_CREDITS)


@pytest.mark.django_db
@pytest.mark.parametrize('export', ['db_csv', 'db_json'])
def test_runs_answer_the_raw_database_fields_as_other_lists(client, export):
    """
    The page has no download links, also for a user who has logged in. A
    typed request for the raw database fields of the runs page gets the
    answer of generic_sortable_list: login required for a visitor. No
    code of its own for it, so no 404.
    """
    series = _series(1)
    _story(series.active_issues().get(), 22, [_name('Some Writer')])

    response = client.get(_url(series), {'_export': export})

    assert response.status_code == 403
    client.force_login(User.objects.create_user('runs_reader'))
    page = client.get(_url(series))
    assert page.status_code == 200
    assert '_export=' not in page.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize('credit', RUN_CREDITS)
def test_runs_count_a_variant_of_another_series(client, credit):
    """
    A variant of an issue of another series is an issue of this series,
    as Series.active_base_issues has it. Its main story is that of its
    base issue, whose stories its own page shows (Issue.shown_stories).
    """
    series, other = _series(5), _series(4)
    issue = dict(enumerate(series.active_issues(), start=1))
    base = dict(enumerate(other.active_issues(), start=1))
    some, another = _name('Some Creator'), _name('Other Creator')
    _story(issue[1], 22, **{credit: [some]})
    # without a sequence of its own, with its own cover, and with its
    # own comic story: the stories of the base count
    for number in (1, 2, 3):
        _story(base[number], 22, **{credit: [some]})
    _story(issue[3], 1, type_name='cover', **{credit: [another]})
    _story(issue[4], 30, **{credit: [another]})
    # the base has no comic story
    _story(base[4], 1, type_name='cover', **{credit: [some]})
    for number in base:
        Issue.objects.filter(id=issue[number + 1].id).update(
          variant_of=base[number])
    # a variant of an issue of this series stays out
    variant = Issue.objects.create(series=series, number='1', sort_code=6,
                                   variant_of=issue[1])
    _story(variant, 30, **{credit: [another]})

    rows, _ = _rows(client, series, credits=(credit,))

    assert rows[0] == [('#1 - #4', 'Some Creator'), ('#5', 'no main story')]


@pytest.mark.django_db
def test_runs_need_no_query_per_variant_of_another_series(client):
    """A series of 20 variants of issues of another series needs the
    queries of a series of 1."""
    small, large, other = _series(1), _series(20), _series(20)
    names = [_name('Some Writer'), _name('Other Writer')]
    for number, base in enumerate(other.active_issues().order_by('pk')):
        _story(base, 22, [names[number % 2]])
        for series in (small, large):
            series.active_issues().filter(number=base.number).update(
              variant_of=base)
    client.get(_url(small))

    with CaptureQueriesContext(connection) as small_queries:
        client.get(_url(small))
    with CaptureQueriesContext(connection) as large_queries:
        response = client.get(_url(large))

    assert len(response.context['table'].rows) == 20
    assert len(large_queries) == len(small_queries)


@pytest.mark.django_db
@pytest.mark.parametrize('credit', RUN_CREDITS)
def test_runs_mark_uncertain_credits(client, credit):
    """
    A run has the question mark of the issue page after a creator when a
    credit of this creator in it is uncertain. A certain and an uncertain
    credit stay in one run, and the other creators have no mark.
    """
    series = _series(6)
    issue = dict(enumerate(series.active_issues(), start=1))
    some, other = _name('A Creator'), _name('B Creator')
    alias = CreatorNameDetail.objects.create(
      name='A. C.', creator=some.creator, in_script=some.in_script)

    def credited(number, names, uncertain=()):
        """Credit the names on an issue, those in uncertain with a doubt."""
        story = _story(issue[number], 22, **{credit: names})
        StoryCredit.objects.filter(story=story, creator__in=uncertain)\
                           .update(uncertain=True)

    credited(1, [some, other])
    credited(2, [some, other], [some])
    credited(3, [some, other])
    credited(4, [some])
    credited(5, [other], [other])
    # two names of one creator on one story, the first one uncertain
    credited(6, [some, alias], [some])

    rows, _ = _rows(client, series, cells=str, credits=(credit,))

    link = '<a href="{}">{}</a>'.format
    some_url, other_url = (name.creator.get_absolute_url()
                           for name in (some, other))
    assert [creators for _, creators in rows[0]] == [
      link(some_url, 'A Creator ?') + ', ' + link(other_url, 'B Creator'),
      link(some_url, 'A Creator'), link(other_url, 'B Creator ?'),
      link(some_url, 'A Creator ?')]
    assert [strip_tags(issues) for issues, _ in rows[0]] == [
      '#1 - #3', '#4', '#5', '#6']


@pytest.mark.django_db
@pytest.mark.parametrize('export', ['db_csv', 'db_json'])
def test_runs_have_no_raw_export(client, export):
    """
    A run is no record of the database. A user who has logged in and asks
    for the raw database fields reads that there are none, as on the
    series list of a creator.
    """
    series = _series(1)
    creator = _name('Some Writer').creator
    client.force_login(User.objects.create_user('runs_exporter'))

    for url in (reverse('creator_series', args=[creator.id]), _url(series)):
        response = client.get(url, {'_export': export})

        assert response.status_code == 200
        assert 'There is no raw export for these objects.' \
            in response.content.decode()


# the texts of the runs page, and of the link to it, that the translators
# of the site get; the headings have the series in their own order
RUN_HEADINGS = {
  credit: 'of the %s credits on the main stories of %%(series)s' % credit
  for credit in RUN_CREDITS}
RUN_DISCLAIMER = (
  'A run is a sequence of issues with the same creators on the longest '
  'comic story. Variants are left out, except a variant of an issue of '
  'another series: it counts with the longest comic story of that issue. '
  'A question mark after a name means that at least one credit of this '
  'creator in the run is uncertain.')
RUN_TEXTS = (
  'Creator Runs', 'Credit Type', 'Issues', 'no main story',
  'no linked credit', RUN_DISCLAIMER) + tuple(
  credit.capitalize() for credit in RUN_CREDITS)


@pytest.fixture
def italian_texts(settings, tmp_path):
    """An Italian message file with "[it] " before each text of the runs
    page; its headings name the series first."""
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                        'Plural-Forms': 'nplurals=2; plural=(n != 1);'}
    for text in RUN_TEXTS:
        catalog.append(polib.POEntry(msgid=text, msgstr='[it] ' + text))
    for credit, heading in RUN_HEADINGS.items():
        catalog.append(polib.POEntry(
          msgid=heading, msgstr='[it] %%(series)s: %s' % credit))
    catalog.append(polib.POEntry(
      msgid='run', msgid_plural='runs',
      msgstr_plural={0: '[it] one run', 1: '[it] many runs'}))
    folder = tmp_path / 'it' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


def _words(response):
    """The text of a page, with one space between its words."""
    return ' '.join(strip_tags(response.content.decode()).split())


@pytest.mark.django_db
def test_runs_stay_in_the_order_of_the_issues(client):
    """The runs follow the order of the issues: no column heading is a
    link that sorts, and a sort typed in the address changes nothing."""
    series = _series(3)
    names = [_name('Some Writer'), _name('Other Writer')]
    for number, issue in enumerate(series.active_issues().order_by('pk')):
        _story(issue, 22, [names[number % 2]])

    for sort in ('', '&sort=issues', '&sort=-issues'):
        response = client.get(_url(series, 'script') + sort)

        assert response.status_code == 200
        headings = re.findall(r'<th(?: [^>]*)?>(.*?)</th>',
                              response.content.decode(), re.DOTALL)
        assert [heading.strip() for heading in headings] == [
          'Issues', 'Script']
        assert [strip_tags(row.get_cell('issues'))
                for row in response.context['table'].rows] == [
          '#1', '#2', '#3']


@pytest.mark.django_db
def test_runs_of_a_deleted_series_lead_to_its_history(client):
    """The runs page of a deleted series sends the reader to the change
    history of the series, as its other pages do."""
    series = _series(1)
    Series.objects.filter(id=series.id).update(deleted=True)

    response = client.get(_url(series))

    assert response.status_code == 302
    assert response.url == '/series/%d/history/' % series.id


@pytest.mark.django_db
def test_runs_heading_links_the_series_and_its_publisher(client):
    """The heading above and below the runs links the series and its
    publisher; the reader sees no HTML code in it."""
    series = _series(1)

    content = client.get(_url(series)).content.decode()

    assert content.count(
      'of the script credits on the main stories of '
      '<a href="/series/%d/">Some Series</a> '
      '(<a href="/publisher/%d/">Some Publisher</a>, 2020 series)' % (
        series.id, series.publisher_id)) == 2
    assert '&lt;a href' not in content


@pytest.mark.django_db
def test_runs_say_that_credits_may_be_missing(client):
    """The page says what a run is, and that the credits not yet moved to
    links are missing from it."""
    words = _words(client.get(_url(_series(1))))

    assert RUN_DISCLAIMER + (
      ' Text credits are currently being migrated to links. Therefore not '
      'all credits in our database are shown here.') in words


@pytest.mark.django_db
def test_runs_page_in_another_language(client, italian_texts):
    """Each text of the runs page is a whole text for the translators, so
    a page in Italian shows the Italian text of the message file."""
    series = _series(3)
    issue = dict(enumerate(series.active_issues(), start=1))
    _story(issue[1], 22, **{credit: [_name('Some %s' % credit)]
                            for credit in RUN_CREDITS})
    _story(issue[2], 22)

    for credit in RUN_CREDITS:
        response = client.get(_url(series, credit) + '&lang=it')

        assert response.status_code == 200
        content, words = response.content.decode(), _words(response)
        assert '[it] Some Series (Some Publisher, 2020 series): %s' % (
          credit) in words
        assert '[it] ' + RUN_DISCLAIMER in words
        assert '>[it] Credit Type' in content
        assert _choice(content) == [
          ('[it] ' + choice.capitalize(), choice == credit)
          for choice in RUN_CREDITS]
        assert [column.header for column
                in response.context['table'].columns] == [
          '[it] Issues', '[it] ' + credit.capitalize()]
        assert [tuple(strip_tags(cell) for cell in row)
                for row in response.context['table'].rows] == [
          ('#1', 'Some %s' % credit), ('#2', '[it] no linked credit'),
          ('#3', '[it] no main story')]
        assert '1 to 3 of 3 [it] many runs' in words


@pytest.mark.django_db
def test_runs_link_in_another_language(client, italian_texts):
    """The link of the series page to the runs is a text for the
    translators."""
    series = _series(1)

    page = client.get(reverse('show_series', args=[series.id]),
                      {'lang': 'it'}).content.decode()

    assert re.findall(r"href='%s'>\s*([^<]*?)\s*</a>" % re.escape(
      _url(series)), page) == ['[it] Creator Runs']


@pytest.mark.django_db
@pytest.mark.parametrize('issues, lang, text', [
  (0, 'en', 'No runs found.'), (1, 'en', '1 to 1 of 1 run'),
  (2, 'en', '1 to 1 of 1 run'), (0, 'it', 'No [it] many runs found.'),
  (1, 'it', '1 to 1 of 1 [it] one run')])
def test_runs_count_in_each_language(client, italian_texts, issues, lang,
                                     text):
    """The word for the runs agrees with their number, by the rule of the
    language of the page; one run can have two issues."""
    series = _series(issues)
    for issue in series.active_issues():
        _story(issue, 22)

    words = _words(client.get(_url(series), {'lang': lang}))

    assert text in words
    assert '1 runs' not in words
