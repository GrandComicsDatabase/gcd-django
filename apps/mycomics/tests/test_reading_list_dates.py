"""The dates of the issues on the page of a reading list."""
import html
import re

import pytest

from apps.mycomics.tests.test_reading_order_item_cancel import (  # noqa: F401
    _reading_list_url, item, mycomics_site)


@pytest.mark.parametrize('flag, on_sale', ((False, '1990-02-03'),
                                           (True, '1990-02-03 ?')))
def test_dates_of_a_reading_list(client, item, flag, on_sale):  # noqa: F811
    """
    A guessed day on sale has its question mark, and the publication date is
    the printed one, not the date that sorts the issues.

    Source: wiki, "A question mark will appear next the Year Began", and
    the column heading Publication Date.
    """
    issue = item.issue
    issue.publication_date = 'Spring 1990'
    issue.key_date = '1990-04-00'
    issue.on_sale_date = '1990-02-03'
    issue.on_sale_date_uncertain = flag
    issue.save()

    response = client.get(_reading_list_url(item))

    cells = [' '.join(html.unescape(cell).split()) for cell
             in re.findall(r'<div[^>]*>([^<]*)</div>',
                           response.content.decode())]
    assert on_sale in cells
    assert 'Spring 1990' in cells
    assert '1990-04-00' not in cells
