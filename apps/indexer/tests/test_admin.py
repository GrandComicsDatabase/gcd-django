import re
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, timedelta
from html.parser import HTMLParser
from operator import attrgetter

import pytest
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, connection, connections, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from django_recaptcha.fields import ReCaptchaField
from rest_framework.authtoken.models import Token
from taggit.models import Tag, TaggedItem

from apps.gcd.models import Issue, Publisher, Series, StoryType
from apps.indexer import admin as indexer_admin
from apps.indexer.models import ImpGrant, Indexer
from apps.legacy.models import IndexCredit, Reservation
from apps.mycomics.models import (
    Collection, CollectionItem, Collector, ConditionGradeScale, Location,
    PurchaseLocation, ReadingOrder, ReadingOrderItem, Subscription)
from apps.oi import states
from apps.oi.models import (
    CTYPES, Changeset, ChangesetComment, OngoingReservation)
from apps.oi.tests.lock_waits import wait_for_lock_waits
from apps.stats.models import Download
from apps.stddata.models import Country, Date, Language
from apps.voting.models import (
    Agenda, AgendaItem, ExpectedVoter, Option, Receipt, Topic, Vote, VoteType)

pytestmark = pytest.mark.django_db

ADD_URL = '/admin/indexer/indexer/add/'
CHANGE_URL = '/admin/indexer/indexer/%d/change/'
DELETE_URL = '/admin/indexer/indexer/%d/delete/'
LIST_URL = '/admin/indexer/indexer/'
USER_CHANGE_URL = '/admin/auth/user/%d/change/'
USER_DELETE_URL = '/admin/auth/user/%d/delete/'
USER_LIST_URL = '/admin/auth/user/'
COUNTRY_DELETE_URL = '/admin/stddata/country/%d/delete/'


@pytest.fixture
def editor():
    group = Group.objects.create(name='editor')
    group.permissions.add(Permission.objects.get(codename='can_mentor'))
    user = User.objects.create_user('an_editor')
    user.groups.add(group)
    return user


@pytest.fixture
def former_editor():
    return User.objects.create_user('former_editor')


@pytest.fixture
def indexer():
    """
    An indexer whose own user, like the admin user, is not an editor.
    """
    country = Country.objects.get_or_create(code='XZZ',
                                            name='Test Country')[0]
    return Indexer.objects.create(user=User.objects.create_user('an_indexer'),
                                  country=country)


def _mentor_options(response):
    """
    The ids of the users offered in the Mentor list of the rendered page.
    """
    select = re.search(r'<select name="mentor".*?</select>',
                       response.content.decode(), re.DOTALL).group()
    return {int(pk) for pk in re.findall(r'<option value="(\d+)"', select)}


def _save(admin_client, indexer, mentor):
    language = Language.objects.get_or_create(code='xzz',
                                              name='Test Language')[0]
    return admin_client.post(
      CHANGE_URL % indexer.id,
      {'user': indexer.user_id, 'country': indexer.country_id,
       'languages': [language.id], 'max_reservations': 1, 'max_ongoing': 0,
       'mentor': mentor.id, '_save': 'Save'})


def test_change_page_offers_only_editors_as_mentor(admin_client, editor,
                                                   indexer):
    response = admin_client.get(CHANGE_URL % indexer.id)

    assert response.status_code == 200
    assert _mentor_options(response) == {editor.id}


def test_add_page_offers_only_editors_as_mentor(admin_client, editor, indexer):
    response = admin_client.get(ADD_URL)

    assert response.status_code == 200
    assert _mentor_options(response) == {editor.id}


def test_current_mentor_is_kept_if_no_longer_an_editor(admin_client, editor,
                                                       former_editor, indexer):
    indexer.mentor = former_editor
    indexer.save()

    response = admin_client.get(CHANGE_URL % indexer.id)

    assert _mentor_options(response) == {editor.id, former_editor.id}


def test_indexer_keeping_a_former_editor_as_mentor_can_be_saved(
      admin_client, former_editor, indexer):
    indexer.mentor = former_editor
    indexer.save()

    response = _save(admin_client, indexer, former_editor)

    assert response.status_code == 302
    indexer.refresh_from_db()
    assert indexer.mentor == former_editor


def test_user_who_is_not_an_editor_cannot_be_set_as_mentor(
      admin_client, editor, former_editor, indexer):
    response = _save(admin_client, indexer, former_editor)

    assert response.status_code == 200
    assert 'mentor' in response.context['adminform'].form.errors
    indexer.refresh_from_db()
    assert indexer.mentor is None


def test_editor_can_be_set_as_mentor(admin_client, editor, indexer):
    response = _save(admin_client, indexer, editor)

    assert response.status_code == 302
    indexer.refresh_from_db()
    assert indexer.mentor == editor


def test_page_opens_for_staff_who_can_only_view_it(client, indexer):
    staff = User.objects.create_user('view_only', is_staff=True)
    staff.user_permissions.add(Permission.objects.get(codename='view_indexer'))
    client.force_login(staff)

    response = client.get(CHANGE_URL % indexer.id)

    assert response.status_code == 200
    assert b'<select name="mentor"' not in response.content


class _FormFields(HTMLParser):
    """
    The fields of a rendered admin page, as a browser would send them.
    """

    def __init__(self):
        """Start with no fields."""
        super().__init__()
        self.data = {}
        self._name = None

    def handle_starttag(self, tag, attrs):
        """Keep the value of an input or of the selected options."""
        attrs = dict(attrs)
        if tag == 'input' and attrs.get('name'):
            kind = attrs.get('type')
            if kind == 'submit' or (kind == 'checkbox'
                                    and 'checked' not in attrs):
                return
            # A checked box without a value is sent as "on".
            default = 'on' if kind == 'checkbox' else ''
            self.data[attrs['name']] = attrs.get('value', default)
        elif tag in ('select', 'textarea'):
            self._name = attrs.get('name')
            if tag == 'textarea':
                self.data[self._name] = ''
        elif tag == 'option' and self._name and 'selected' in attrs:
            self.data.setdefault(self._name, []).append(attrs['value'])

    def handle_data(self, data):
        """Keep the text of a textarea."""
        if isinstance(self.data.get(self._name), str):
            self.data[self._name] += data

    def handle_endtag(self, tag):
        """Close a list or a textarea."""
        if tag in ('select', 'textarea'):
            self._name = None


def _fields(response):
    """
    The fields of the rendered page, to be sent back with the Save button.
    """
    parser = _FormFields()
    parser.feed(response.content.decode())
    return {**parser.data, '_save': 'Save'}


def _log_in(client, kind):
    """
    Log the client in as a superuser, or as a staff member who may add and
    change indexers but not see the users.
    """
    if kind == 'superuser':
        user = User.objects.create_superuser('a_superuser')
    else:
        user = _staff('view_indexer', 'add_indexer', 'change_indexer')
    client.force_login(user)


@pytest.mark.parametrize('kind', ['superuser', 'staff'])
def test_change_page_names_no_other_account(client, kind, former_editor,
                                            indexer):
    """
    The change page of an indexer names its own account, but does not list
    all the others: the browser takes seconds to leave a page with them.
    """
    _log_in(client, kind)
    response = client.get(CHANGE_URL % indexer.id)

    assert response.status_code == 200
    assert indexer.user.username in response.content.decode()
    assert former_editor.username not in response.content.decode()


@pytest.mark.parametrize('kind', ['superuser', 'staff'])
def test_add_page_names_no_account(client, kind, former_editor, indexer):
    """
    The page that adds an indexer does not list the accounts.
    """
    _log_in(client, kind)
    response = client.get(ADD_URL)

    assert response.status_code == 200
    assert indexer.user.username not in response.content.decode()
    assert former_editor.username not in response.content.decode()


@pytest.mark.parametrize('kind', ['superuser', 'staff'])
def test_saved_change_page_keeps_the_user(client, kind, indexer):
    """
    The change page, sent back as it is rendered with one new value, saves
    that value and keeps the account and the checked boxes of the indexer.
    """
    _log_in(client, kind)
    assert indexer.notify_on_approve
    indexer.languages.add(
      Language.objects.get_or_create(code='xzz', name='Test Language')[0])
    user = indexer.user
    fields = _fields(client.get(CHANGE_URL % indexer.id))

    response = client.post(CHANGE_URL % indexer.id,
                           {**fields, 'max_reservations': 7})

    assert response.status_code == 302
    indexer.refresh_from_db()
    assert indexer.user == user
    assert indexer.max_reservations == 7
    assert indexer.notify_on_approve


@pytest.mark.parametrize('kind', ['superuser', 'staff'])
def test_add_page_saves_the_user_of_the_given_id(client, kind,
                                                 former_editor, indexer):
    """
    An indexer is added for the account whose id is in the User field.
    """
    _log_in(client, kind)
    language = Language.objects.get_or_create(code='xzz',
                                              name='Test Language')[0]
    fields = _fields(client.get(ADD_URL))

    response = client.post(
      ADD_URL, {**fields, 'user': former_editor.id,
                'country': indexer.country_id, 'languages': [language.id]})

    assert response.status_code == 302
    assert Indexer.objects.get(user=former_editor).country == indexer.country


@pytest.mark.parametrize('kind', ['superuser', 'staff'])
def test_id_of_no_account_is_refused(client, kind, indexer):
    """
    An id that no account has gives an error at the User field.
    """
    _log_in(client, kind)
    user = indexer.user
    fields = _fields(client.get(CHANGE_URL % indexer.id))

    response = client.post(CHANGE_URL % indexer.id,
                           {**fields, 'user': 999999999})

    assert response.status_code == 200
    assert 'user' in response.context['adminform'].form.errors
    indexer.refresh_from_db()
    assert indexer.user == user


@pytest.fixture
def issue(indexer):
    """
    The one issue of a series, for the rows that need an issue or a series.
    """
    publisher = Publisher.objects.create(
      name='Test Publisher', country=indexer.country, year_began=1990)
    series = Series.objects.create(
      name='Test Series', sort_name='Test Series', year_began=1990,
      publication_dates='1990', is_comics_publication=True,
      publisher=publisher, country=indexer.country,
      language=Language.objects.get(code='en'))
    return Issue.objects.create(number='1', series=series, sort_code=1)


@pytest.fixture
def row_values(issue):
    """
    Per model, the values of a new row that belongs to another user; the
    related manager of a user puts that user in its own field.
    """
    other = User.objects.create_user('another_user')
    changeset = {'indexer': other, 'state': states.OPEN,
                 'change_type': CTYPES['issue']}
    agenda = Agenda.objects.create(
      name='Test Agenda', permission=Permission.objects.get(
        codename='can_vote'))
    topic = {'name': 'Test Topic', 'agenda': agenda, 'author': other,
             'vote_type': VoteType.objects.create(name='Test Type'),
             'deadline': timezone.now()}
    voted = Topic.objects.create(**topic)
    return {
      Changeset: changeset,
      ChangesetComment: {'changeset': Changeset.objects.create(**changeset),
                         'text': 'Test comment', 'old_state': states.OPEN,
                         'new_state': states.OPEN},
      OngoingReservation: {'indexer': other, 'series': issue.series},
      Agenda: {'name': 'Second Agenda', 'permission': agenda.permission},
      AgendaItem: {'name': 'Test Item', 'agenda': agenda},
      Topic: topic,
      Receipt: {'topic': voted, 'vote_key': 'key'},
      Vote: {'option': Option.objects.create(name='Yes', topic=voted)},
      ExpectedVoter: {'agenda': agenda, 'tenure_began': timezone.now()},
      Indexer: {'user': other, 'country': issue.series.country},
      ImpGrant: {'imps': 1, 'grant_type': 'test', 'notes': ''},
      IndexCredit: {'series': issue.series},
      Reservation: {'issue': issue, 'status': 1},
      Download: {'description': 'test'},
      LogEntry: {'action_flag': CHANGE, 'object_repr': 'test'},
    }


def _member(name, issue):
    """
    A new user with a profile and a row of every kind of My Comics.
    """
    user = User.objects.create_user(name)
    Indexer.objects.create(user=user, country=issue.series.country)
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(name='Scale'),
      default_language=issue.series.language)
    collector = user.collector
    location = Location.objects.create(user=collector, name='Shelf')
    shop = PurchaseLocation.objects.create(user=collector, name='Shop')
    collection = collector.default_have_collection
    collection.location_default = location
    collection.purchase_location_default = shop
    collection.save()
    collection.keywords.add('Test Keyword')
    item = CollectionItem.objects.create(issue=issue, location=location,
                                         purchase_location=shop)
    item.collections.add(collection)
    Subscription.objects.create(collection=collection, series=issue.series,
                                last_pulled=timezone.now())
    order = ReadingOrder.objects.create(collector=collector, name='Order')
    ReadingOrderItem.objects.create(reading_order=order, issue=issue,
                                    sequence_number=1)
    return user


def _my_comics_rows(user):
    """
    The My Comics rows of a user, as a dict of model name and ids.
    """
    rows = {
      'collector': Collector.objects.filter(user_id=user.pk),
      'collections': Collection.objects.filter(collector__user_id=user.pk),
      'items': CollectionItem.collections.through.objects.filter(
        collection__collector__user_id=user.pk),
      'subscriptions': Subscription.objects.filter(
        collection__collector__user_id=user.pk),
      'locations': Location.objects.filter(user__user_id=user.pk),
      'purchase locations': PurchaseLocation.objects.filter(
        user__user_id=user.pk),
      'reading orders': ReadingOrder.objects.filter(
        collector__user_id=user.pk),
      'reading order items': ReadingOrderItem.objects.filter(
        reading_order__collector__user_id=user.pk),
    }
    return {name: list(found.values_list('pk', flat=True))
            for name, found in rows.items()}


def _add_changesets(user, count):
    """
    Give the user that many open changesets.
    """
    for _ in range(count):
        user.changesets.create(state=states.OPEN,
                               change_type=CTYPES['issue'])


def _select_users(client, users, **data):
    """
    Post "Delete selected users" for the users from the user list.
    """
    return client.post(USER_LIST_URL,
                       {'action': 'delete_selected',
                        '_selected_action': [user.pk for user in users],
                        **data})


def _staff(*codenames):
    """
    A staff member, not a superuser, with these permissions.
    """
    staff = User.objects.create_user('a_staff_member', is_staff=True)
    staff.user_permissions.set(
      Permission.objects.filter(codename__in=codenames))
    return staff


def _assert_deleted(client, user):
    """
    The delete page of the user asks to confirm, and the confirmed delete
    removes the user and its profile.
    """
    response = client.get(USER_DELETE_URL % user.pk)
    assert response.status_code == 200
    assert b'Are you sure you want to delete the user' in response.content
    assert b'name="post"' in response.content

    response = client.post(USER_DELETE_URL % user.pk, {'post': 'yes'})
    assert response.status_code == 302
    assert not User.objects.filter(pk=user.pk).exists()
    assert not Indexer.objects.filter(user_id=user.pk).exists()


def _assert_refused(client, user, reason):
    """
    The delete page of the user names the reason and has no button to
    confirm, and a delete sent to it directly removes nothing.
    """
    for response in (client.get(USER_DELETE_URL % user.pk),
                     client.post(USER_DELETE_URL % user.pk,
                                 {'post': 'yes'})):
        assert response.status_code == 200
        page = response.content.decode()
        assert 'Cannot delete user' in page
        assert '<li>%s: %s</li>' % (user.username, reason) in page
        assert 'name="post"' not in page
    assert User.objects.filter(pk=user.pk).exists()
    assert Indexer.objects.filter(user_id=user.pk).exists()


def test_user_with_only_its_own_rows_is_deleted(admin_client, editor,
                                                indexer):
    """
    #1297: an account that has only its user and indexer rows can be
    deleted: they go with it, its mentor and its group stay.
    """
    user = indexer.user
    group = editor.groups.get()
    user.groups.add(group)
    user.user_permissions.add(Permission.objects.get(codename='can_vote'))
    indexer.languages.add(Language.objects.get(code='en'))
    indexer.no_show_sequences.add(StoryType.objects.first())
    indexer.mentor = editor
    indexer.save()

    response = admin_client.get(USER_CHANGE_URL % user.pk)
    assert (USER_DELETE_URL % user.pk).encode() in response.content

    _assert_deleted(admin_client, user)
    assert User.objects.filter(pk=editor.pk).exists()
    assert Group.objects.filter(pk=group.pk).exists()


def test_user_with_my_comics_is_deleted(admin_client, issue):
    """
    #1297: the My Comics rows of an account do not keep it. They go with
    it, and those of another member stay as they are.
    """
    user = _member('a_member', issue)
    other = _member('another_member', issue)
    other_rows = _my_comics_rows(other)
    assert all(_my_comics_rows(user).values())
    assert all(other_rows.values())

    _assert_deleted(admin_client, user)

    assert not any(_my_comics_rows(user).values())
    assert _my_comics_rows(other) == other_rows
    assert Issue.objects.filter(pk=issue.pk).exists()
    item = other.collector.default_have_collection.items.get()
    assert item.location.name == 'Shelf'
    assert item.purchase_location.name == 'Shop'


@pytest.mark.parametrize('rows, reason', [
  ('changesets', 'changesets (indexer)'),
  ('approved_changeset', 'changesets (approver)'),
  ('changesets_assisting', 'changesets (along with)'),
  ('changesets_source', 'changesets (on behalf of)'),
  ('changesetcomment_set', 'changeset comments (commenter)'),
  ('ongoing_reservations', 'ongoing reservations (indexer)'),
  ('ongoing_assisting', 'ongoing reservations (along with)'),
  ('ongoing_source', 'ongoing reservations (on behalf of)'),
  ('agenda_items', 'agenda items (owner)'),
  ('topics', 'topics (author)'),
  ('seconded_topics', 'topics (second)'),
  ('receipts', 'receipts (voter)'),
  ('votes', 'votes (voter)'),
  ('voting_expectations', 'expected voters (voter)'),
  ('subscribed_agendas', 'agendas (subscribers)'),
  ('subscribed_items', 'agenda items (subscribers)'),
  ('subscribed_topics', 'topics (subscribers)'),
  ('mentees', 'indexers (mentor)'),
  ('indexer.imp_grant_set', 'imp grants (indexer)'),
  ('indexer.index_credit_set', 'index credits (indexer)'),
  ('indexer.reservation_set', 'reservations (indexer)'),
  ('download_set', 'downloads (user)'),
  ('logentry_set', 'log entries (user)'),
])
def test_user_with_history_is_kept(admin_client, indexer, row_values, rows,
                                   reason):
    """
    #1297: one row that is not a user, indexer or My Comics row of the
    account keeps it, and the delete page names the kind of row.
    """
    history = attrgetter(rows)(indexer.user)
    row = history.create(**row_values[history.model])

    _assert_refused(admin_client, indexer.user, reason)

    assert history.get() == row


def test_user_with_api_token_is_kept(admin_client, indexer):
    """
    #1297: an API token is not a user, indexer or My Comics row, so it
    keeps the account.
    """
    token = Token.objects.create(user=indexer.user)

    _assert_refused(admin_client, indexer.user, 'Tokens (User)')

    assert Token.objects.filter(pk=token.pk).exists()


def test_kind_of_row_that_is_not_listed_keeps_the_user(admin_client, issue,
                                                       monkeypatch):
    """
    #1297: a relation to a user that is added to the site later keeps the
    account. My Comics is that relation here: the list does not have it.
    """
    user = _member('a_member', issue)
    monkeypatch.setattr(indexer_admin, 'OWN_ROWS', {'indexer.Indexer.user'},
                        raising=False)
    rows = _my_comics_rows(user)

    _assert_refused(admin_client, user, 'collectors (user)')

    assert _my_comics_rows(user) == rows


def test_selected_users_with_only_their_own_rows_are_deleted(admin_client,
                                                             issue):
    """
    #1297: "Delete selected users" deletes accounts with no history, and
    the items of each one with their keywords and dates. The page that asks
    to confirm counts the rows of all of them; a member who is not selected
    keeps everything.
    """
    users = [_member(name, issue)
             for name in ('a_member', 'b_member', 'c_member')]
    for user, year in zip(users, ('2001', '2002', '2003')):
        item = user.collector.default_have_collection.items.get()
        item.keywords.add('Item Keyword')
        item.acquisition_date = Date.objects.create(year=year)
        item.save()
    selected, other = users[:2], users[2]
    kept = other.collector.default_have_collection.items.get()

    response = admin_client.get(USER_LIST_URL)
    assert b'value="delete_selected"' in response.content
    response = _select_users(admin_client, selected)
    assert response.status_code == 200
    page = response.content.decode()
    assert 'name="post"' in page
    # Per selected member: one item, the keyword of the collection and that
    # of the item, one date.
    assert '<li>Collection items: 2</li>' in page
    assert '<li>Tagged items: 4</li>' in page
    assert '<li>Dates: 2</li>' in page
    assert _select_users(admin_client, selected,
                         post='yes').status_code == 302

    pks = [user.pk for user in selected]
    assert not User.objects.filter(pk__in=pks).exists()
    assert not Indexer.objects.filter(user_id__in=pks).exists()
    assert list(CollectionItem.objects.all()) == [kept]
    assert list(TaggedItem.objects.filter(
      content_type=ContentType.objects.get_for_model(CollectionItem))
      .values_list('object_id', flat=True)) == [kept.pk]
    assert list(Date.objects.values_list('year', flat=True)) == ['2003']


def test_one_selected_user_with_history_keeps_all(admin_client, issue):
    """
    #1297: "Delete selected users" deletes nobody when one of the selected
    accounts has history, and names that account only.
    """
    users = [_member(name, issue)
             for name in ('a_member', 'b_member', 'c_member')]
    _add_changesets(users[1], 1)

    for data in ({}, {'post': 'yes'}):
        response = _select_users(admin_client, users, **data)
        assert response.status_code == 200
        page = response.content.decode()
        assert 'Cannot delete users' in page
        assert '<li>b_member: changesets (indexer)</li>' in page
        assert 'a_member: ' not in page
        assert 'c_member: ' not in page
        assert 'name="post"' not in page

    pks = [user.pk for user in users]
    assert User.objects.filter(pk__in=pks).count() == 3
    assert Indexer.objects.filter(user_id__in=pks).count() == 3
    assert all(all(_my_comics_rows(user).values()) for user in users)


def test_history_is_not_loaded(admin_client, indexer):
    """
    #1297: the delete page of an account with many changesets runs as many
    queries as with one, and none of them reads the changesets.
    """
    queries = []
    for changesets in (1, 150):
        _add_changesets(indexer.user, changesets)
        with CaptureQueriesContext(connection) as captured:
            _assert_refused(admin_client, indexer.user,
                            'changesets (indexer)')
        queries.append([query['sql'] for query in captured])

    assert len(queries[0]) == len(queries[1])
    assert not [sql for sql in queries[1]
                if 'oi_changeset' in sql and 'EXISTS' not in sql]


@pytest.mark.parametrize('selected', [False, True])
def test_items_go_with_the_account(admin_client, issue, selected):
    """
    #1297: the items of the collections of an account are deleted with it,
    with their keywords and dates, and the page that asks to confirm counts
    them. An item that is also in a collection of another member stays
    there, and so does the keyword of an issue with the id of the item.
    """
    user, other = _member('a_member', issue), _member('another_member', issue)
    item = user.collector.default_have_collection.items.get()
    item.collections.add(user.collector.default_want_collection)
    item.keywords.add('Item Keyword')
    item.acquisition_date = Date.objects.create(year='2001')
    item.sell_date = Date.objects.create(year='2002')
    item.save()
    issue_keyword = TaggedItem.objects.create(
      tag=Tag.objects.create(name='Issue Keyword'), object_id=item.pk,
      content_type=ContentType.objects.get_for_model(Issue))
    others = other.collector.default_have_collection.items
    shared = CollectionItem.objects.create(
      issue=issue, acquisition_date=Date.objects.create(year='2003'))
    shared.collections.add(user.collector.default_have_collection,
                           other.collector.default_have_collection)
    kept = set(others.values_list('pk', flat=True))

    def send(**data):
        """Send the delete page, or "Delete selected users"."""
        if selected:
            return _select_users(admin_client, [user], **data)
        return (admin_client.post if data else admin_client.get)(
          USER_DELETE_URL % user.pk, data)

    page = send().content.decode()
    assert '<li>Collection items: 1</li>' in page
    # The keyword of the collection and that of the item; the two dates.
    assert '<li>Tagged items: 2</li>' in page
    assert '<li>Dates: 2</li>' in page
    assert send(post='yes').status_code == 302

    assert not User.objects.filter(pk=user.pk).exists()
    assert set(CollectionItem.objects.values_list('pk', flat=True)) == kept
    assert not TaggedItem.objects.filter(tag__name='Item Keyword').exists()
    assert TaggedItem.objects.filter(pk=issue_keyword.pk).exists()
    assert list(Date.objects.values_list('year', flat=True)) == ['2003']


def test_queries_of_the_delete_do_not_grow_with_the_rows(admin_client, issue):
    """
    #1297: the page that asks to confirm, and the delete, run as many
    queries for an account with many items and keywords as with few. The
    other kinds stay below 100 rows: Django deletes those 100 at a time.
    """
    queries = []
    for name, count in (('a_member', 2), ('b_member', 210)):
        user = _member(name, issue)
        have = user.collector.default_have_collection
        have.keywords.add(*('Keyword %d' % i for i in range(count)))
        for _ in range(count):
            item = CollectionItem.objects.create(
              issue=issue, acquisition_date=Date.objects.create(year='2001'))
            item.collections.add(have)
            item.keywords.add('Item Keyword')
        for _ in range(min(count, 40)):
            Location.objects.create(user=user.collector, name='Shelf')
        with CaptureQueriesContext(connection) as page:
            response = admin_client.get(USER_DELETE_URL % user.pk)
        for i in range(count):
            assert 'tagged with Keyword %d<' % i in re.sub(
              r'\s*<', '<', response.content.decode())
        with CaptureQueriesContext(connection) as delete:
            _select_users(admin_client, [user], post='yes')
        assert not User.objects.filter(pk=user.pk).exists()
        queries.append((len(page), len(delete)))

    assert queries[0] == queries[1]


def _apart(call, *args):
    """
    Return what call returns, in a thread: with a connection of its own.
    """
    try:
        return call(*args)
    finally:
        connections.close_all()


@contextmanager
def _not_yet_committed(pool, work, *args):
    """
    In the block, another connection has done work in a transaction that is
    still open; it commits when the block ends.
    """
    done, release = threading.Event(), threading.Event()

    def hold():
        """Do work, then keep the transaction open until release."""
        with transaction.atomic():
            work(*args)
            done.set()
            release.wait(60)

    holder = pool.submit(_apart, hold)
    try:
        assert done.wait(30)
        yield
    finally:
        release.set()
        holder.result(60)


@pytest.mark.django_db(transaction=True)
def test_change_saved_during_the_delete_is_not_deleted(admin_client,
                                                       admin_user, indexer):
    """
    #1297: a change that another person saves while "Delete selected users"
    runs is never deleted with its user, whichever selected user it is for,
    and an imp grant, which points to the indexer, neither. The cases share
    one test, since a transactional test empties the database when it ends.
    """
    users = [indexer.user, User.objects.create_user('b_indexer')]
    Indexer.objects.create(user=users[1], country=indexer.country)
    pks = [user.pk for user in users]

    with ThreadPoolExecutor(4) as pool:
        # The change is saved first: the delete waits for it, then finds it.
        for user in users:
            with _not_yet_committed(pool, _add_changesets, user, 1):
                delete = pool.submit(_apart, lambda: _select_users(
                  admin_client, users, post='yes'))
                wait_for_lock_waits('auth_user')
            response = delete.result(60)
            assert response.status_code == 200
            assert '<li>%s: changesets (indexer)</li>' % user.username \
                in response.content.decode()
            assert User.objects.filter(pk__in=pks).count() == 2
            user.changesets.get().delete()

            with _not_yet_committed(pool, lambda: user.indexer.imp_grant_set
                                    .create(imps=1, grant_type='test')):
                delete = pool.submit(_apart, lambda: _select_users(
                  admin_client, users, post='yes'))
                wait_for_lock_waits('indexer_indexer')
            response = delete.result(60)
            assert response.status_code == 200
            assert '<li>%s: imp grants (indexer)</li>' % user.username \
                in response.content.decode()
            user.indexer.imp_grant_set.get().delete()

        # The delete looked for changes first: it is stopped before it
        # deletes, at its log entry, which needs the row of the admin. The
        # new changes wait for it and are refused, as the users are gone.
        with _not_yet_committed(pool, lambda: User.objects
                                .select_for_update().get(pk=admin_user.pk)):
            delete = pool.submit(_apart, lambda: _select_users(
              admin_client, users, post='yes'))
            wait_for_lock_waits('auth_user')
            changes = [pool.submit(_apart, _add_changesets, user, 1)
                       for user in users]
            wait_for_lock_waits('auth_user', 3)
        assert delete.result(60).status_code == 302
        for change in changes:
            assert isinstance(change.exception(60), IntegrityError)
    assert not User.objects.filter(pk__in=pks).exists()


def test_indexer_delete_is_refused(admin_client, indexer):
    """
    #991: the indexer profile is part of the account, so the admin offers
    no Delete link and no delete action for it, and refuses a delete.
    """
    response = admin_client.get(CHANGE_URL % indexer.id)
    assert response.status_code == 200
    assert (DELETE_URL % indexer.id).encode() not in response.content

    response = admin_client.get(LIST_URL)
    assert response.status_code == 200
    assert b'value="delete_selected"' not in response.content

    response = admin_client.post(DELETE_URL % indexer.id, {'post': 'yes'})
    assert response.status_code == 403

    admin_client.post(LIST_URL,
                      {'action': 'delete_selected',
                       '_selected_action': [indexer.id],
                       'post': 'yes'})
    assert Indexer.objects.filter(pk=indexer.id).exists()


def test_country_delete_keeps_its_indexers(admin_client, indexer):
    """
    #991: deleting a country in the admin would delete the profiles of its
    indexers with it, so it is refused while an indexer has the country.
    """
    response = admin_client.post(COUNTRY_DELETE_URL % indexer.country_id,
                                 {'post': 'yes'})

    assert response.status_code == 403
    assert Country.objects.filter(pk=indexer.country_id).exists()
    assert Indexer.objects.filter(pk=indexer.id).exists()


def test_user_change_page_keeps_active_box(admin_client, indexer):
    """
    The user admin stays Django's own: the change page keeps the Active
    box, the way an account is closed, and the password change link.
    """
    response = admin_client.get(USER_CHANGE_URL % indexer.user_id)

    assert response.status_code == 200
    assert b'name="is_active"' in response.content
    assert b'../password/' in response.content


def test_staff_with_delete_permission_follows_the_same_rule(client,
                                                            indexer):
    """
    #1297: a staff member with the delete permissions for users and
    indexers deletes an account with no history, and no other one.
    """
    client.force_login(_staff('view_user', 'delete_user', 'delete_indexer'))
    _add_changesets(indexer.user, 1)

    _assert_refused(client, indexer.user, 'changesets (indexer)')

    indexer.user.changesets.all().delete()
    _assert_deleted(client, indexer.user)


def test_staff_without_delete_permission_cannot_delete_a_user(client,
                                                              indexer):
    """
    #1297: the delete of a user needs the permission for it: without it
    there is no Delete link and no action, and the delete URL answers 403.
    """
    client.force_login(_staff('view_user', 'change_user', 'delete_indexer'))

    response = client.get(USER_CHANGE_URL % indexer.user_id)
    assert response.status_code == 200
    assert (USER_DELETE_URL % indexer.user_id).encode() \
        not in response.content
    response = client.get(USER_LIST_URL)
    assert response.status_code == 200
    assert b'value="delete_selected"' not in response.content
    response = client.post(USER_DELETE_URL % indexer.user_id,
                           {'post': 'yes'})
    assert response.status_code == 403

    assert User.objects.filter(pk=indexer.user_id).exists()


def test_staff_without_indexer_permission_cannot_delete_a_profile(client,
                                                                  indexer):
    """
    #1297: a user with a profile is deleted only by staff who may also
    delete indexers, because the profile goes with it.
    """
    client.force_login(_staff('view_user', 'delete_user'))

    response = client.post(USER_DELETE_URL % indexer.user_id,
                           {'post': 'yes'})

    assert response.status_code == 403
    assert User.objects.filter(pk=indexer.user_id).exists()
    assert Indexer.objects.filter(pk=indexer.pk).exists()


def test_staff_with_delete_permission_cannot_delete_an_indexer(client,
                                                               indexer):
    """
    #991: the refusal of a delete of the profile alone holds for every
    admin user, not only superusers: a staff member who holds the delete
    permission for indexers gets no Delete link, no delete action and a
    403 on the delete URL.
    """
    client.force_login(_staff('view_indexer', 'change_indexer',
                              'delete_indexer'))

    response = client.get(CHANGE_URL % indexer.id)
    assert response.status_code == 200
    assert (DELETE_URL % indexer.id).encode() not in response.content

    response = client.get(LIST_URL)
    assert response.status_code == 200
    assert b'value="delete_selected"' not in response.content

    response = client.post(DELETE_URL % indexer.id, {'post': 'yes'})
    assert response.status_code == 403
    assert Indexer.objects.filter(pk=indexer.id).exists()


def _never_confirmed(client):
    """
    The ids of the users that the filter "Never confirmed" lists. It is
    opened by its link on the user list.
    """
    page = client.get(USER_LIST_URL).content.decode()
    link = re.search('<a href="([^"]*)">Never confirmed</a>', page)
    assert link, 'the user list has no filter "Never confirmed"'
    response = client.get(USER_LIST_URL + link.group(1))
    assert response.status_code == 200
    return {int(pk) for pk in re.findall(
      'name="_selected_action" value="([0-9]+)"', response.content.decode())}


def _unconfirmed(name, country, user_values=None, **indexer_values):
    """
    A new user with the values that a registration of ten days ago wrote,
    with the given ones in their place.
    """
    user = User.objects.create_user(name, **{'is_active': False,
                                             **(user_values or {})})
    Indexer.objects.create(**{
      'user': user, 'country': country, 'registration_key': 'a1b2c3',
      'registration_expires': date.today() - timedelta(8),
      **indexer_values})
    return user


def _register(client, monkeypatch, name, country):
    """
    Send the registration form for this name and return the new user.
    """
    # The check of the captcha asks a service outside the site.
    monkeypatch.setattr(ReCaptchaField, 'validate', lambda *args: None)
    response = client.post('/accounts/register/', {
      'email': '%s@example.com' % name, 'first_name': name,
      'country': country.pk, 'password': 'test-password',
      'confirm_password': 'test-password', 'issue_detail': 1,
      'variant_threshold': 0, 'reprint_threshold': 0,
      'seen_privacy_policy': 'on', 'captcha': 'test'})
    assert response.status_code == 302, response.context['form'].errors
    return User.objects.get(email='%s@example.com' % name)


def test_filter_tells_a_registration_from_a_closed_account(
      admin_client, client, indexer, monkeypatch):
    """
    #190: of two registrations with a key that is out of date and the
    Active box off, the filter lists the one that did not open its link,
    not the one that did and that an administrator closed later.
    """
    never, closed = (
      _register(client, monkeypatch, name, indexer.country)
      for name in ('never', 'closed'))
    assert _never_confirmed(admin_client) == set()
    client.get('/accounts/confirm/%s/' % closed.indexer.registration_key)
    closed.refresh_from_db()
    assert closed.is_active
    closed.is_active = False
    closed.save()
    Indexer.objects.filter(registration_expires__isnull=False).update(
      registration_expires=date.today() - timedelta(1))

    assert _never_confirmed(admin_client) == {never.pk}


def test_filter_leaves_out_a_confirmed_account_with_a_typed_date(
      admin_client, client, indexer, monkeypatch):
    """
    #190: an account that opened its link and did not log in is not listed,
    also when an administrator closes it and types a date in its profile.
    """
    user = _register(client, monkeypatch, 'confirmed', indexer.country)
    client.get('/accounts/confirm/%s/' % user.indexer.registration_key)
    user.refresh_from_db()
    assert user.is_active and user.last_login is None
    User.objects.filter(pk=user.pk).update(is_active=False)
    Indexer.objects.filter(user=user).update(
      registration_expires=date.today() - timedelta(8))

    assert _never_confirmed(admin_client) == set()


def test_filter_lists_accounts_made_by_an_old_django(admin_client, indexer):
    """
    #190: before Django 1.8 a new user got the time of its creation as its
    last login, and in 2013 each user got My Comics collections, confirmed
    or not. Such a user is listed as one with no last login is.
    """
    now = timezone.now()
    old = _unconfirmed('old', indexer.country,
                       {'date_joined': now, 'last_login': now})
    Collector.objects.create_collector(old)
    new = _unconfirmed('new', indexer.country)

    assert _never_confirmed(admin_client) == {old.pk, new.pk}


@pytest.mark.parametrize('user_values, indexer_values', [
  ({'is_active': True}, {}),
  ({'last_login': timezone.now() + timedelta(1)}, {}),
  ({}, {'is_banned': True}),
  ({}, {'registration_expires': None}),
  ({}, {'registration_expires': date.max}),
])
def test_filter_leaves_out(admin_client, indexer, user_values,
                           indexer_values):
    """
    #190: the filter does not list an account that is active, that logged
    in, that is banned, that is confirmed or that can still be confirmed.
    """
    listed = _unconfirmed('listed', indexer.country)
    _unconfirmed('left_out', indexer.country, user_values, **indexer_values)

    assert _never_confirmed(admin_client) == {listed.pk}


def test_filter_leaves_out_a_key_that_ends_today(admin_client, indexer):
    """
    #190: the link of the mail still works on the last day of the key.
    """
    user = _unconfirmed('last_day', indexer.country,
                        registration_expires=date.today())

    assert _never_confirmed(admin_client) == set()

    admin_client.get('/accounts/confirm/a1b2c3/')
    user.refresh_from_db()
    assert user.is_active


@pytest.mark.parametrize('rows, reason', [
  ('indexer.reservation_set', 'reservations (indexer)'),
  ('indexer.index_credit_set', 'index credits (indexer)')])
def test_filter_lists_an_account_with_old_index_data(
      admin_client, indexer, row_values, rows, reason):
    """
    #190: old index data is no confirmation, so its account is listed. The
    delete keeps the account and names the data (#1297).
    """
    user = _unconfirmed('old_data', indexer.country)
    history = attrgetter(rows)(user)
    history.create(**row_values[history.model])

    assert _never_confirmed(admin_client) == {user.pk}

    page = _select_users(admin_client, [user], post='yes').content.decode()
    assert '<li>old_data: %s</li>' % reason in page
    assert history.exists()


def test_filter_leaves_out_an_account_that_used_my_comics(
      admin_client, client, issue):
    """
    #190: an account that logged in and has collections is not listed, also
    when an administrator closes it and types a date in its profile.
    """
    user = _member('a_member', issue)
    client.force_login(user)
    User.objects.filter(pk=user.pk).update(is_active=False)
    Indexer.objects.filter(user=user).update(
      registration_expires=date.today() - timedelta(8))

    assert _never_confirmed(admin_client) == set()


def test_filter_deletes_nothing_and_is_off_at_first(admin_client, indexer):
    """
    #190: the user list shows all accounts until the filter is chosen, and
    the filter only lists.
    """
    user = _unconfirmed('never', indexer.country)
    users = set(User.objects.values_list('pk', flat=True))

    page = admin_client.get(USER_LIST_URL).content.decode()

    assert {int(pk) for pk in re.findall(
      'name="_selected_action" value="([0-9]+)"', page)} == users
    assert _never_confirmed(admin_client) == {user.pk}
    assert set(User.objects.values_list('pk', flat=True)) == users


def test_filter_is_added_to_those_of_django(admin_client):
    """
    #190: the user list keeps the filters that Django gives it.
    """
    Group.objects.get_or_create(name='indexer')

    page = admin_client.get(USER_LIST_URL).content.decode()

    assert re.findall(r'<summary>\s*By (.*?)\s*</summary>', page) == [
      'staff status', 'superuser status', 'active', 'groups',
      'confirmation']
