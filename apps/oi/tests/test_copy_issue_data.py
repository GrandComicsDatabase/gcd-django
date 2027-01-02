"""The data of an issue that another issue takes over, on the two pages."""
import re
from html.parser import HTMLParser

import pytest
from django.urls import reverse

from apps.gcd.models import Brand, Cover, IndiciaPrinter, IndiciaPublisher, \
                            Issue
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision

pytestmark = pytest.mark.django_db

# Two issues that have no value in common, apart from the linked records.
SOURCE = {
    'number': '7', 'title': 'New title', 'no_title': True, 'volume': '2',
    'no_volume': True, 'volume_not_printed': True,
    'display_volume_with_number': True, 'indicia_pub_not_printed': True,
    'no_brand': True, 'publication_date': 'May 1980', 'year_on_sale': 1980,
    'month_on_sale': 5, 'day_on_sale': None, 'on_sale_date_uncertain': True,
    'key_date': '1980-05-00', 'indicia_frequency': 'monthly',
    'no_indicia_frequency': True, 'price': '0.40 USD', 'page_count': 36,
    'page_count_uncertain': True, 'editing': 'New editor',
    'no_editing': True, 'indicia_printer_not_printed': True,
    'indicia_printer_sourced_by': 'New source', 'isbn': '978-3-16-148410-0',
    'no_isbn': True, 'barcode': '761941200286', 'no_barcode': True,
    'rating': 'New rating', 'no_rating': True, 'notes': 'New notes',
    'keywords': 'bar; foo', 'variant_name': '', 'variant_cover_status': 1}
TARGET = {
    'number': '8', 'title': 'Old title', 'no_title': False, 'volume': '1',
    'no_volume': False, 'volume_not_printed': False,
    'display_volume_with_number': False, 'indicia_pub_not_printed': False,
    'no_brand': False, 'publication_date': 'June 1979', 'year_on_sale': 1979,
    'month_on_sale': 6, 'day_on_sale': 12, 'on_sale_date_uncertain': False,
    'key_date': '1979-06-00', 'indicia_frequency': 'weekly',
    'no_indicia_frequency': False, 'price': '0.20 USD', 'page_count': 20,
    'page_count_uncertain': False, 'editing': 'Old editor',
    'no_editing': False, 'indicia_printer_not_printed': False,
    'indicia_printer_sourced_by': 'Old source', 'isbn': '0-306-40615-2',
    'no_isbn': False, 'barcode': '9771234567003', 'no_barcode': False,
    'rating': 'Old rating', 'no_rating': False, 'notes': 'Old notes',
    'keywords': 'old', 'variant_name': 'Old name', 'variant_cover_status': 2}
LINKED = ('indicia_publisher', 'brand_emblem', 'indicia_printer')


@pytest.fixture
def editor(client, any_indexer):
    """Return the browser of an editor who may do everything."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.is_new = False
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return client


@pytest.fixture
def change(any_indexer):
    """Make an open change of the editor."""
    return lambda kind: Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN, change_type=CTYPES[kind])


def _approve(revision):
    """Approve the only revision of a change and return the issue."""
    revision.commit_to_display()
    revision.changeset.state = states.APPROVED
    revision.changeset.save()
    return Issue.objects.get(pk=revision.issue.pk)


def _values(revision):
    """Return the values of the fields of a saved revision, by name."""
    revision = IssueRevision.objects.get(pk=revision.pk)
    values = {name: getattr(revision, name) for name in SOURCE}
    values['indicia_publisher'] = revision.indicia_publisher.name
    for name in ('brand_emblem', 'indicia_printer'):
        values[name] = [each.name for each in getattr(revision, name).all()]
    return values


class _FormParser(HTMLParser):
    """Read what a browser sends for the form of a page, by field name."""

    def __init__(self):
        """Start with nothing read."""
        super().__init__()
        self.sent = {}
        self.name = None
        self.several = False
        self.options = []

    def handle_starttag(self, tag, attrs):
        """Keep an input that is sent, and the options of a list."""
        attrs = dict(attrs)
        if tag == 'form':
            # The form of the page comes after the search of the top bar.
            self.sent = {} if 'variant_name' not in self.sent else self.sent
        elif tag == 'input' and attrs.get('name'):
            kind = attrs.get('type')
            if kind not in ('submit', 'button', 'checkbox', 'radio') \
               or 'checked' in attrs:
                self._send(attrs['name'], attrs.get(
                  'value', 'on' if kind == 'checkbox' else ''))
        elif tag == 'textarea':
            self.name = attrs['name']
            self._send(self.name, '')
        elif tag == 'select':
            self.name = attrs['name']
            self.several = 'multiple' in attrs
            self.options = []
        elif tag == 'option':
            self.options.append((attrs.get('value', ''),
                                 'selected' in attrs))

    def handle_data(self, data):
        """Keep the text of a text area."""
        if self.lasttag == 'textarea' and self.name:
            # A browser leaves out the line break after the tag.
            self.sent[self.name][-1] += data.removeprefix('\n')

    def handle_endtag(self, tag):
        """Send the selected options, or the first where one is needed."""
        if tag == 'select':
            values = [value for value, selected in self.options if selected]
            if not values and self.options and not self.several:
                values = [self.options[0][0]]
            for value in values:
                self._send(self.name, value)
        if tag in ('select', 'textarea'):
            self.name = None

    def _send(self, name, value):
        """Add a value of a field."""
        self.sent.setdefault(name, []).append(value)


# Compare and copy

@pytest.fixture
def copy_page(any_added_issue, change):
    """
    Make the target of a copy and the page that compares it with the source:
    a new issue, a new variant of the source, or an issue being edited.
    """
    series = any_added_issue.series
    series.has_indicia_printer = True
    series.save()
    parent = any_added_issue.indicia_publisher.parent
    printer = any_added_issue.indicia_printer.get().parent

    def fill(revision, values, word):
        """Put the values and records of its own on a revision."""
        for name, value in values.items():
            setattr(revision, name, value)
        revision.indicia_publisher = IndiciaPublisher.objects.create(
          name=word + ' publisher', parent=parent, country=parent.country)
        revision.save()
        revision.brand_emblem.set(
          [Brand.objects.create(name=word + ' brand')])
        revision.indicia_printer.set([IndiciaPrinter.objects.create(
          name=word + ' printer', parent=printer, country=parent.country)])
        return revision

    def make(kind):
        """Return the target and the address of the page."""
        source = _approve(fill(IssueRevision(
          changeset=change('issue_add'), series=series), SOURCE, 'New'))
        if kind == 'edited issue':
            target = IssueRevision.clone(any_added_issue, change('issue'))
        elif kind == 'new variant':
            target = IssueRevision(changeset=change('issue_add'),
                                   series=series, variant_of=source)
        else:
            target = IssueRevision(changeset=change('issue_add'),
                                   series=series, after=source)
        fill(target, TARGET, 'Old')
        return target, reverse('compare_issues_copy', kwargs={
          'issue_revision_id': target.id, 'issue_id': source.id})
    return make


def _boxes(client, url):
    """Return the names of the boxes on the page."""
    return re.findall(r'name="field_to_copy" value="(\w+)"',
                      client.get(url).content.decode())


@pytest.mark.parametrize('kind', ['new issue', 'new variant', 'edited issue'])
def test_every_ticked_box_arrives(kind, copy_page, editor):
    """With all boxes ticked, each field on the page has the new value."""
    target, url = copy_page(kind)
    boxes = _boxes(editor, url)
    assert {'keywords', 'day_on_sale', *LINKED} <= set(boxes)
    assert ('variant_name' in boxes) == (kind == 'new variant')
    new = {**SOURCE, 'indicia_publisher': 'New publisher',
           'brand_emblem': ['New brand'], 'indicia_printer': ['New printer']}
    old = _values(target)
    assert not [name for name in boxes if old[name] == new[name]]

    response = editor.post(url, {'field_to_copy': boxes, 'copy_select': '1'},
                           follow=True)

    assert _values(target) == {
      name: new[name] if name in boxes else old[name] for name in old}
    # The editor lands on the form, which shows them.
    form = response.context['form']
    assert (form['title'].value(), form['keywords'].value()) == (
      'New title', 'bar; foo')


@pytest.mark.parametrize('sent, copied', [
    ({'field_to_copy': ['keywords'], 'copy_select': '1'}, ['keywords']),
    ({'field_to_copy': ['number'], 'copy_select': '1'}, []),
    ({'field_to_copy': ['changeset'], 'copy_select': '1'}, []),
    ({'field_to_copy': ['id'], 'copy_select': '1'}, []),
    ({'field_to_copy': ['title', 'keywords'], 'cancel': '1'}, [])],
    ids=['only keywords', 'number', 'changeset', 'id', 'cancel'])
def test_one_ticked_box_arrives_alone(sent, copied, copy_page, editor):
    """Only a ticked box that the page offers changes the issue."""
    target, url = copy_page('new issue')
    old = _values(target)
    others = IssueRevision.objects.exclude(pk=target.pk).order_by('pk')
    kept = [_values(other) for other in others]

    response = editor.post(url, sent)

    assert response.status_code == 302
    assert _values(target) == {
      **old, **{name: SOURCE[name] for name in copied}}
    assert IssueRevision.objects.get(pk=target.pk).changeset_id == \
        target.changeset_id
    # With the id of the source the copy would be saved over the source.
    assert kept and [_values(other) for other in others.all()] == kept


def test_a_copy_of_itself_keeps_every_value(copy_page):
    """The linked records stay when source and target are the same issue."""
    target, _url = copy_page('new issue')
    old = _values(target)

    target.copy_fields_from(IssueRevision.objects.get(pk=target.pk),
                            [*SOURCE, *LINKED])
    target.save()

    assert _values(target) == old


# Add variant

@pytest.fixture
def base_issue(any_added_issue_rev):
    """Make an approved issue with keywords and the given on-sale date."""
    def make(year=None, month=None, day=None):
        any_added_issue_rev.keywords = 'bar; foo'
        any_added_issue_rev.year_on_sale = year
        any_added_issue_rev.month_on_sale = month
        any_added_issue_rev.day_on_sale = day
        any_added_issue_rev.save()
        return _approve(any_added_issue_rev)
    return make


def _variant_url(source, issue, change):
    """Return the address of the form of a new variant."""
    if source == 'issue':
        return reverse('add_variant_issue', kwargs={'issue_id': issue.id})
    if source == 'cover':
        cover = Cover.objects.create(issue=issue)
        return reverse('add_variant_issue', kwargs={
          'issue_id': issue.id, 'cover_id': cover.id})
    revision = IssueRevision.clone(issue, change('issue'))
    return reverse('add_variant_to_issue_revision', kwargs={
      'issue_revision_id': revision.id,
      'changeset_id': revision.changeset.id})


def _form_as_sent(client, url):
    """Return what the browser sends for the form as the page opens it."""
    response = client.get(url)
    assert response.status_code == 200
    parser = _FormParser()
    parser.feed(response.content.decode())
    del parser.sent['csrfmiddlewaretoken']
    return parser.sent


def _date_boxes(sent):
    """Return the on-sale date of a form: in one text, then in its parts."""
    return [sent[name][0] for name in ('on_sale_date', 'year_on_sale',
                                       'month_on_sale', 'day_on_sale')]


@pytest.mark.parametrize('date, shown', [
    ((1980, 5), ['', '1980', '5', '']),
    ((1980, 5, 12), ['', '1980', '5', '12']),
    ((198,), ['', '198', '', '']),
    ((1954, None, 11), ['', '1954', '', '11']),
    ((), ['', '', '', ''])],
    ids=['no day', 'full', 'decade', 'no month', 'no date'])
def test_variant_form_opens_alike(date, shown, base_issue, change, editor):
    """The form has the same data from the issue, a cover and a change."""
    issue = base_issue(*date)
    opened = {source: _form_as_sent(editor,
                                    _variant_url(source, issue, change))
              for source in ('change', 'issue', 'cover')}
    for sent in opened.values():
        # The place in the series is chosen for each new variant.
        sent.pop('after', None)

    assert opened['change']['keywords'] == ['bar; foo']
    assert _date_boxes(opened['change']) == shown
    assert opened['issue'] == opened['change']
    assert opened['cover'] == opened['change']


@pytest.mark.parametrize('date, year', [('19366-03', 1936),
                                        ('19388-04', 1938)])
def test_variant_form_opens_with_a_broken_date(date, year, base_issue,
                                               change, editor):
    """A date with a digit too many can be opened, and so corrected."""
    issue = base_issue()
    Issue.objects.filter(pk=issue.pk).update(on_sale_date=date)

    sent = _form_as_sent(editor, _variant_url('issue', issue, change))
    assert sent['year_on_sale'] == [str(year)]
    assert sent['day_on_sale'] == ['']

    response = editor.post(reverse('reserve_revision', kwargs={
      'model_name': 'issue', 'id': issue.id}), {'edit': 'Edit'})
    assert response.status_code == 302
    assert issue.revisions.latest('id').year_on_sale == year


@pytest.mark.parametrize('source', ['issue', 'change'])
def test_variant_saved_as_it_opened(source, base_issue, change, editor):
    """A variant with only its name typed has the keywords and the date."""
    url = _variant_url(source, base_issue(1980, 5), change)

    response = editor.post(url, {**_form_as_sent(editor, url),
                                 'variant_name': 'Trial'})

    variant = IssueRevision.objects.filter(variant_name='Trial').first()
    assert variant, response.context['form'].errors
    assert (variant.keywords, variant.year_on_sale, variant.month_on_sale,
            variant.day_on_sale) == ('bar; foo', 1980, 5, None)
