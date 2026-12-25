"""The export of Details by Issue and the ids of the issue page header.

Sources: issue #1179 ("Details by Issue, which gets an 'Also Known As'
column, hidden when empty"; "its Details by Issue shows for 34: 'Bonelli
Pocket (Sergio Bonelli Editore, 2026 series) #[1] (34)'"; "The issue
page header gets a third line, with the classes of the two lines above
it: 'Also known as <series> #<number>', with the Previous Issue, issue
menu and Next Issue of that series") and ballot 179 ("the issue display
would note that the issue is known under two names",
https://www.comics.org/voting/ballot/179/).

Details by Issue can be downloaded as a CSV file by a logged-in user
(the "_export=csv" of its table). The download is the same table as the
page, so its "Also Known As" column says what the page cell says,
without the link. The issue page header shows the series navigation
twice, once per series; the ids of a page are unique (HTML standard:
the value of an id "must be unique amongst all the IDs in the element's
tree", https://html.spec.whatwg.org/multipage/dom.html#the-id-attribute).
"""

import csv
import io
from collections import Counter
from html.parser import HTMLParser

from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.tests.test_also_known_as_details_of_base import catalog

# the fixture of the shared file, which pytest finds by this name
__all__ = ['catalog']

COLUMN = 'Also Known As'
SECOND_NAME = 'Second Series (Test Publisher, 1995 series)'
BASE_NAME = 'Test Series (Test Publisher, 2026 series)'


def _export(client, series):
    """Return the rows of the CSV download of Details by Issue of `series`.

    The download is asked as a logged-in user, as the site asks; each row
    is a {header: value} dict.
    """
    client.force_login(User.objects.get_or_create(
        username='details_exporter')[0])
    response = client.get(reverse('series_details',
                                  kwargs={'series_id': series.id}),
                          {'_export': 'csv'})
    assert response.status_code == 200
    rows = list(csv.reader(io.StringIO(response.content.decode('utf-8'))))
    header = rows[0]
    return [dict(zip(header, row)) for row in rows[1:] if row]


def _by_number(rows):
    """Return the export rows by issue number ("34", "35", ...).

    The number is the last word of the row's Issue value.
    """
    found = {}
    for row in rows:
        number = row['Issue'].split()[-1].lstrip('#')
        found[number] = row
    return found


def test_details_export_names_both_sides(client, catalog):
    """The CSV download of Details by Issue holds the "Also Known As"
    column on both sides: the indexed issue's row names its record, the
    record's row names the indexed issue, every other row is empty.

    (a) Test Series: the row of #1 holds "Second Series (Test Publisher,
    1995 series) #34", the series and number of its record, as the page
    cell without the link (ballot 179: "the issue display would note that
    the issue is known under two names"; the row by row reading of the
    column for Bonelli Pocket "[1] (34)" -> Martin Mystere Albo Gigante
    #34); #2 has no record and an empty cell.
    (b) Second Series: the row of the record 34 holds "Test Series (Test
    Publisher, 2026 series) #1" (#1179: "its Details by Issue shows for
    34: 'Bonelli Pocket (Sergio Bonelli Editore, 2026 series) #[1]
    (34)'"); 12, 13 and 35 are empty.
    """
    base_rows = _by_number(_export(client, catalog.base_series))
    assert set(base_rows) == {'1', '2'}
    assert COLUMN in base_rows['1']
    assert base_rows['1'][COLUMN] == '%s #34' % SECOND_NAME
    assert base_rows['2'][COLUMN] == ''

    second_rows = _by_number(_export(client, catalog.second))
    assert set(second_rows) == {'12', '13', '34', '35'}
    assert second_rows['34'][COLUMN] == '%s #1' % BASE_NAME
    for number in ('12', '13', '35'):
        assert second_rows[number][COLUMN] == ''


class _Ids(HTMLParser):
    """Collect the value of every id attribute of a page."""

    def __init__(self):
        """Start with no id values."""
        super().__init__(convert_charrefs=True)
        self.ids = []

    def handle_starttag(self, tag, attrs):
        """Keep the value of the id attribute of a tag."""
        for name, value in attrs:
            if name == 'id':
                self.ids.append(value)

    handle_startendtag = handle_starttag


def test_issue_header_ids_are_unique(client, catalog):
    """The page of an issue with a record repeats no id.

    #1179: the header gets a third line "with the Previous Issue, issue
    menu and Next Issue of that series", so the series navigation is in
    the page twice; HTML standard: an id "must be unique amongst all the
    IDs in the element's tree".
    """
    response = client.get(reverse('show_issue',
                                  kwargs={'issue_id': catalog.base.id}))
    assert response.status_code == 200
    page = _Ids()
    page.feed(response.content.decode(response.charset))
    # the page has the third line, so both navigations are in it
    assert 'Also known as' in response.content.decode(response.charset)

    repeated = {value: count for value, count in Counter(page.ids).items()
                if count > 1}

    assert repeated == {}
