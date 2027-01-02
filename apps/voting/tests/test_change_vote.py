"""Tests that a member can change the vote of an open ballot."""

import datetime
import re

import polib
import pytest

from django.contrib.auth.models import Permission, User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.indexer.models import Indexer
from apps.stddata.models import Country
from apps.voting.models import Agenda, Receipt, Topic, Vote, VoteType, \
                               TYPE_PASS_FAIL

ALREADY = 'You have already voted on this ballot.'
NOT_OPEN = 'This ballot is not open for votes.'
ONE_BALLOT = 'You can vote on only one ballot at a time.'
NO_OPTION = 'You must choose at least one option to vote.'
TOO_MANY = 'You may not vote for more than 2 options'
CHANGE = 'value="Change My Vote"'
CONTACT = 'contact an administrator'
CHECKED = re.compile(r'value="(\d+)"\s+checked>')
RANK_FIELD = re.compile(r'name="option_\d+"\s+value="([^"]*)"\s*>([^<]*?)\s*<')
RANK_ROW = re.compile(r'<td> ([^<]*) </td>\s*<td> ([^<]*) </td>')


def _voter(username='voter'):
    """Return a user with an indexer record who may vote."""
    user = User.objects.create_user(username)
    country = Country.objects.get_or_create(code='XZZ',
                                            name='Test Country')[0]
    Indexer.objects.create(user=user, country=country)
    user.user_permissions.add(Permission.objects.get(
      content_type__app_label='indexer', codename='can_vote'))
    return user


def _ballot(secret=False, ranked=False, days=1, is_open=True,
            result_calculated=False):
    """
    Return a topic with the options For and Against, on a secret agenda or
    not, with one choice or ranked. Its deadline is `days` from now; it is
    opened for votes or not, with or without its result counted.
    """
    agenda = Agenda.objects.create(
      name='Test Agenda', secret_ballot=secret,
      permission=Permission.objects.get(content_type__app_label='indexer',
                                        codename='can_vote'))
    if ranked:
        vote_type = VoteType.objects.get_or_create(
          name='Ranked Choice',
          defaults={'max_votes': None, 'max_winners': 1})[0]
    else:
        vote_type = VoteType.objects.get_or_create(
          name=TYPE_PASS_FAIL, defaults={'max_votes': 1, 'max_winners': 1})[0]
    topic = Topic.objects.create(
      name='Test Motion', text='A motion.', agenda=agenda,
      vote_type=vote_type, open=is_open,
      result_calculated=result_calculated,
      author=User.objects.get_or_create(username='author')[0],
      deadline=timezone.now() + datetime.timedelta(days=days))
    if ranked:
        topic.options.create(name='For', ballot_position=0)
        topic.options.create(name='Against', ballot_position=1)
    return topic


def _vote(client, topic, name):
    """Vote for the option `name` of `topic` and return the page shown."""
    return client.post(reverse('vote'),
                       {'option': topic.options.get(name=name).id},
                       follow=True)


def _rank(client, topic, ranks):
    """Rank the options of `topic`, given by name, and return the page."""
    data = {'option_%d' % topic.options.get(name=name).id: rank
            for name, rank in ranks.items()}
    return client.post(reverse('vote'), data, follow=True)


def _ranks_in_form(client, topic):
    """Return the ranks that the form of `topic` shows, by option name."""
    page = client.get(topic.get_absolute_url()).content.decode()
    return {name: rank for rank, name in RANK_FIELD.findall(page)}


def _rows_of_the_current_vote(client, topic):
    """Return the option and the rank of each row of the current vote."""
    return RANK_ROW.findall(
      client.get(topic.get_absolute_url()).content.decode())


def _winners(client, topic):
    """
    Close the ballot of `topic`, open its page, which counts the votes, and
    return the names of the options that won, and whether it is invalid.
    """
    topic.deadline = timezone.now() - datetime.timedelta(days=1)
    topic.save()
    client.get(topic.get_absolute_url())
    topic.refresh_from_db()
    assert topic.result_calculated
    return [option.name for option in topic.options.filter(result=True)], \
        topic.invalid


def _names(votes):
    """Return the option names of `votes`, in order."""
    return [vote.option.name for vote in votes.order_by('option__name')]


@pytest.mark.django_db
def test_second_vote_replaces_the_first(client):
    """
    On an open ballot that is not secret, a second vote of a member
    replaces the first one; the vote of another member stays.
    """
    topic = _ballot()
    other = _voter('other')
    Vote.objects.create(option=topic.options.get(name='For'), voter=other)
    client.force_login(_voter())
    _vote(client, topic, 'For')

    response = _vote(client, topic, 'Against')

    assert ALREADY not in response.content.decode()
    assert _names(Vote.objects.filter(voter__username='voter')) == \
        ['Against']
    assert _names(Vote.objects.filter(voter=other)) == ['For']
    assert set(Vote.objects.values_list('rank', flat=True)) == {None}


@pytest.mark.django_db
def test_changed_ranks_replace_the_old_ones(client):
    """A changed vote on a ranked ballot keeps only the new ranks."""
    topic = _ballot(ranked=True)
    client.force_login(_voter())
    _rank(client, topic, {'For': 1, 'Against': 2})

    _rank(client, topic, {'For': 2, 'Against': 1})

    assert {vote.option.name: vote.rank for vote in Vote.objects.all()} == \
        {'For': 2, 'Against': 1}
    assert Vote.objects.count() == 2


@pytest.mark.django_db
def test_second_vote_on_a_secret_ballot_is_refused(client):
    """On a secret ballot a second vote is refused, as before."""
    topic = _ballot(secret=True)
    voter = _voter()
    Vote.objects.create(option=topic.options.get(name='For'), voter=None)
    Receipt.objects.create(topic=topic, voter=voter, vote_key='key')
    client.force_login(voter)

    response = _vote(client, topic, 'Against')

    assert ALREADY in response.content.decode()
    assert _names(Vote.objects.all()) == ['For']


@pytest.mark.django_db
def test_change_on_a_counted_ballot_is_refused(client):
    """Once the result of a ballot is counted, a vote stays as it is."""
    topic = _ballot()
    client.force_login(_voter())
    _vote(client, topic, 'For')
    topic.result_calculated = True
    topic.save()

    response = _vote(client, topic, 'Against')

    assert NOT_OPEN in response.content.decode()
    assert _names(Vote.objects.all()) == ['For']


@pytest.mark.django_db
def test_ballot_page_offers_to_change_the_vote(client):
    """
    A member who voted on an open ballot that is not secret sees the
    form with the current choice checked and the button to change it.
    """
    topic = _ballot()
    client.force_login(_voter())
    _vote(client, topic, 'Against')

    page = client.get(topic.get_absolute_url()).content.decode()

    assert CHANGE in page
    assert CONTACT not in page
    assert re.findall(CHECKED, page) == \
        [str(topic.options.get(name='Against').id)]


@pytest.mark.django_db
def test_ballot_page_shows_the_current_ranks(client):
    """On a ranked ballot the form shows the current rank of each option."""
    topic = _ballot(ranked=True)
    client.force_login(_voter())
    _rank(client, topic, {'For': 2, 'Against': 1})

    page = client.get(topic.get_absolute_url()).content.decode()

    assert CHANGE in page
    for name, rank in (('For', 2), ('Against', 1)):
        field = r'name="option_%d"\s+value="%d"' % (
          topic.options.get(name=name).id, rank)
        assert re.search(field, page)


@pytest.mark.django_db
def test_ballot_page_shows_only_the_own_vote(client):
    """
    The form of a member shows the member's own choice and ranks, not
    those of another member who voted on the same ballot.
    """
    topic = _ballot()
    ranked = _ballot(ranked=True)
    other = _voter('other')
    Vote.objects.create(option=topic.options.get(name='For'), voter=other)
    for name, rank in (('For', 1), ('Against', 2)):
        Vote.objects.create(option=ranked.options.get(name=name),
                            voter=other, rank=rank)
    client.force_login(_voter())
    _vote(client, topic, 'Against')
    _rank(client, ranked, {'For': 2, 'Against': 1})

    page = client.get(topic.get_absolute_url()).content.decode()
    ranked_page = client.get(ranked.get_absolute_url()).content.decode()

    assert re.findall(CHECKED, page) == \
        [str(topic.options.get(name='Against').id)]
    for name, rank in (('For', 2), ('Against', 1)):
        field = r'name="option_%d"\s+value="(\d+)"' % (
          ranked.options.get(name=name).id)
        assert re.findall(field, ranked_page) == [str(rank)]


@pytest.mark.django_db
def test_ballot_page_checks_all_the_choices_of_the_vote(client):
    """
    On a ballot where a voter may choose several options, the form shows
    exactly the options of the current vote checked, and after a changed
    vote exactly the new ones.
    """
    topic = _ballot()
    topic.vote_type = VoteType.objects.create(
      name='Test Two Choices', max_votes=2, max_winners=2)
    topic.save()
    topic.options.create(name='Neither', ballot_position=2)
    client.force_login(_voter())

    for names in (['For', 'Neither'], ['Against', 'Neither']):
        ids = [topic.options.get(name=name).id for name in names]
        client.post(reverse('vote'), {'option': ids})

        page = client.get(topic.get_absolute_url()).content.decode()

        assert page.count('type="checkbox" name="option"') == 3
        assert sorted(re.findall(CHECKED, page)) == sorted(map(str, ids))


def _two_choice_ballot():
    """
    Return an open ballot with the options For, Against and Neither, where
    a voter may choose up to two of them.
    """
    topic = _ballot()
    topic.vote_type = VoteType.objects.create(
      name='Test Two Choices', max_votes=2, max_winners=2)
    topic.save()
    topic.options.create(name='Neither', ballot_position=2)
    return topic


def _three_options(topic, fields):
    """
    Return the data of a request that chooses the three options of `topic`:
    as checked boxes, or as numbered fields with all or one of them filled.
    """
    ids = list(topic.options.order_by('id').values_list('id', flat=True))
    if fields == 'boxes':
        return {'option': ids}
    return {'option_%d' % id: '' if fields == 'one_filled' and index else 1
            for index, id in enumerate(ids)}


@pytest.mark.django_db
@pytest.mark.parametrize('fields', ['boxes', 'all_filled', 'one_filled'])
def test_change_to_more_options_than_allowed_is_refused(client, fields):
    """
    "Please vote for up to 2 of the following options": a changed vote for
    three options is refused, in whatever fields the request sends them,
    and the old vote stays.
    """
    topic = _two_choice_ballot()
    client.force_login(_voter())
    _vote(client, topic, 'For')
    old = list(Vote.objects.values())

    response = client.post(reverse('vote'), _three_options(topic, fields),
                           follow=True)

    assert TOO_MANY in response.content.decode()
    assert list(Vote.objects.values()) == old
    assert _names(Vote.objects.all()) == ['For']


@pytest.mark.django_db
@pytest.mark.parametrize('fields', ['boxes', 'all_filled', 'one_filled'])
def test_first_vote_for_more_options_than_allowed_is_refused(client, fields):
    """A first vote for three options of two is refused and not saved."""
    topic = _two_choice_ballot()
    client.force_login(_voter())

    response = client.post(reverse('vote'), _three_options(topic, fields),
                           follow=True)

    assert TOO_MANY in response.content.decode()
    assert not Vote.objects.exists()


@pytest.mark.django_db
def test_option_sent_more_than_once_is_one_choice(client):
    """
    An option that a request repeats is one choice: with one other option
    it is within the two that the ballot allows, and it is saved once.
    """
    topic = _two_choice_ballot()
    client.force_login(_voter())
    _vote(client, topic, 'For')
    against, neither = [topic.options.get(name=name).id
                        for name in ('Against', 'Neither')]

    response = client.post(reverse('vote'),
                           {'option': [against, against, neither]},
                           follow=True)

    assert TOO_MANY not in response.content.decode()
    assert _names(Vote.objects.all()) == ['Against', 'Neither']


@pytest.mark.django_db
@pytest.mark.parametrize('max_votes', [None, 0])
def test_ranking_without_a_limit_takes_all_the_options(client, max_votes):
    """
    A ballot with no number of votes set, blank or 0, shows the fields for
    the ranks of all its options, and a changed ranking of all is saved.
    """
    topic = _two_choice_ballot()
    topic.vote_type.max_votes = max_votes
    topic.vote_type.save()
    client.force_login(_voter())
    _rank(client, topic, {'For': 1, 'Against': 2, 'Neither': 3})

    _rank(client, topic, {'For': 3, 'Against': 2, 'Neither': 1})

    assert _ranks_in_form(client, topic) == \
        {'For': '3', 'Against': '2', 'Neither': '1'}


@pytest.mark.django_db
def test_ballot_page_before_a_vote_and_on_a_secret_ballot(client):
    """
    Before a vote the form has the Vote button and nothing checked;
    after a vote on a secret ballot there is no form, as before.
    """
    topic = _ballot()
    secret = _ballot(secret=True)
    voter = _voter()
    Receipt.objects.create(topic=secret, voter=voter, vote_key='key')
    client.force_login(voter)

    page = client.get(topic.get_absolute_url()).content.decode()
    secret_page = client.get(secret.get_absolute_url()).content.decode()

    assert 'value="Vote"' in page
    assert not re.findall(CHECKED, page)
    assert CONTACT in secret_page
    assert 'name="option"' not in secret_page


@pytest.mark.django_db
def test_ballot_page_of_a_ballot_that_is_not_open_has_no_form(client):
    """
    A ballot past its deadline, a counted ballot and a ballot not yet
    opened show no voting form and no button to change a vote.
    """
    voter = _voter()
    past = _ballot()
    counted = _ballot()
    pending = _ballot()
    for topic in (past, counted):
        Vote.objects.create(option=topic.options.get(name='For'),
                            voter=voter)
    past.deadline = timezone.now() - datetime.timedelta(days=1)
    past.save()
    counted.result_calculated = True
    counted.save()
    pending.open = False
    pending.save()
    client.force_login(voter)

    for topic in (past, counted, pending):
        page = client.get(topic.get_absolute_url()).content.decode()
        assert 'name="option"' not in page
        assert CHANGE not in page
        assert 'value="Vote"' not in page


def _queries_to_change_ranks(client, voter, count):
    """
    Return the number of queries of the ballot page and of the submit of
    a changed vote, on a ranked ballot with `count` options that `voter`
    ranked already. Used to check that both stay the same for any number
    of options.
    """
    topic = _ballot(ranked=True)
    for position in range(2, count):
        topic.options.create(name='Option %d' % position,
                             ballot_position=position)
    options = list(topic.options.all())
    for rank, option in enumerate(options, 1):
        Vote.objects.create(option=option, voter=voter, rank=rank)
    new_ranks = {option.id: count - index
                 for index, option in enumerate(options)}

    with CaptureQueriesContext(connection) as page:
        response = client.get(topic.get_absolute_url())
    with CaptureQueriesContext(connection) as submit:
        client.post(reverse('vote'),
                    {'option_%d' % id: rank
                     for id, rank in new_ranks.items()})

    assert CHANGE in response.content.decode()
    assert {vote.option_id: vote.rank for vote in
            Vote.objects.filter(option__topic=topic, voter=voter)} == \
        new_ranks
    return len(page), len(submit)


@pytest.mark.django_db
def test_queries_of_a_changed_vote_do_not_grow_with_the_options(client):
    """
    The ballot page of a ranked ballot and the submit of a changed vote
    run as many queries for 10 ranked options as for 2.
    """
    voter = _voter()
    client.force_login(voter)

    assert _queries_to_change_ranks(client, voter, 10) == \
        _queries_to_change_ranks(client, voter, 2)


@pytest.mark.django_db
def test_ranking_with_all_ranks_blank_is_refused(client):
    """
    A voter who clears every rank of the form and submits gets the
    message of a vote with no option, and keeps the old ranks.
    """
    topic = _ballot(ranked=True)
    client.force_login(_voter())
    _rank(client, topic, {'For': 1, 'Against': 2})
    client.raise_request_exception = False

    response = _rank(client, topic, {'For': '', 'Against': ''})

    assert response.status_code == 200
    assert NO_OPTION in response.content.decode()
    assert {vote.option.name: vote.rank for vote in Vote.objects.all()} == \
        {'For': 1, 'Against': 2}


@pytest.mark.django_db
def test_ranking_with_one_rank_blank_ranks_it_last(client):
    """
    A changed ranking that leaves an option blank replaces the old one:
    the blank option is last in the current vote and in the count.
    """
    topic = _ballot(ranked=True)
    client.force_login(_voter())
    _rank(client, topic, {'For': 1, 'Against': 2})

    _rank(client, topic, {'For': '', 'Against': 3})

    assert _rows_of_the_current_vote(client, topic) == \
        [('Against', '3'), ('For', '&mdash;')]
    assert _winners(client, topic) == (['Against'], False)


@pytest.mark.django_db
def test_rank_0_comes_before_rank_1(client):
    """
    "Your preferred option gets the lowest number": an option ranked 0 is
    before one ranked 1, also when another member ranked them otherwise.
    """
    topic = _ballot(ranked=True)
    client.force_login(_voter('other'))
    _rank(client, topic, {'For': 5, 'Against': 4})
    client.force_login(_voter())

    _rank(client, topic, {'For': 0, 'Against': 1})

    assert _ranks_in_form(client, topic) == {'For': '0', 'Against': '1'}
    assert _rows_of_the_current_vote(client, topic) == \
        [('For', '0'), ('Against', '1')]
    _rank(client, topic, {'For': 0, 'Against': ''})

    assert _ranks_in_form(client, topic) == {'For': '0', 'Against': ''}


@pytest.mark.django_db
def test_rank_left_blank_stays_blank_in_the_form(client):
    """
    An option left blank comes back blank in the form, so that an option
    ranked in a later change is before the options still left blank. The
    current vote lists the blank options in the order of the ballot.
    """
    topic = _ballot(ranked=True)
    topic.options.create(name='Neither', ballot_position=-1)
    client.force_login(_voter())
    _rank(client, topic, {'For': 1, 'Against': '', 'Neither': ''})

    ranks = _ranks_in_form(client, topic)
    assert ranks == {'For': '1', 'Against': '', 'Neither': ''}
    assert _rows_of_the_current_vote(client, topic) == \
        [('For', '1'), ('Neither', '&mdash;'), ('Against', '&mdash;')]
    _rank(client, topic, {**ranks, 'For': '', 'Against': 2})

    assert _winners(client, topic) == (['Against'], False)


@pytest.mark.django_db
def test_count_when_only_options_left_blank_remain(client):
    """
    When the only option that a voter ranked is removed from the ballot,
    the options left blank are equal, so the count ends in a tie.
    """
    topic = _ballot(ranked=True)
    topic.options.create(name='Neither', ballot_position=2)
    client.force_login(_voter())
    _rank(client, topic, {'For': 1, 'Against': '', 'Neither': ''})
    topic.options.get(name='For').delete()

    assert _winners(client, topic) == (['Against', 'Neither'], True)


@pytest.fixture
def italian(settings, tmp_path):
    """
    The Italian message file holds only the texts of this page, each
    translated as itself after "[it] "; a page asked with ?lang=it uses it.
    """
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
    for text in ('Vote', 'Change My Vote', ONE_BALLOT, NOT_OPEN):
        catalog.append(polib.POEntry(msgid=text, msgstr='[it] ' + text))
    folder = tmp_path / 'it' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


@pytest.mark.django_db
def test_button_in_the_language_of_the_page(client, italian):
    """The button is translated, before the first vote and after it."""
    topic = _ballot()
    client.force_login(_voter())
    url = topic.get_absolute_url()

    before = client.get(url, {'lang': 'it'}).content.decode()
    _vote(client, topic, 'For')
    after = client.get(url, {'lang': 'it'}).content.decode()

    assert 'value="[it] Vote"' in before
    assert 'value="[it] Change My Vote"' in after


@pytest.mark.django_db
def test_refusals_in_the_language_of_the_page(client, italian):
    """
    The refusal of a vote on two ballots and the one of a vote on a
    ballot that is not open are translated.
    """
    first, second = _ballot(is_open=False), _ballot()
    ids = [topic.options.get(name='For').id for topic in (first, second)]
    client.force_login(_voter())
    url = reverse('vote') + '?lang=it'

    two_ballots = client.post(url, {'option': ids}, follow=True)
    not_open = client.post(url, {'option': ids[0]}, follow=True)

    assert '[it] ' + ONE_BALLOT in two_ballots.content.decode()
    assert '[it] ' + NOT_OPEN in not_open.content.decode()
