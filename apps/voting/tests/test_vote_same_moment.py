"""
Votes sent at the same moment: each request runs in a thread with its own
database connection, and they are lined up behind a row that the test
holds, never by timed waits.
"""
import datetime
from collections import Counter

import pytest

from django.contrib.auth.models import Permission, User
from django.urls import reverse
from django.utils import timezone

from apps.indexer.models import Indexer
from apps.oi.tests.test_change_state_races import _behind_held_row, _client
from apps.stddata.models import Country
from apps.voting.models import Agenda, Option, Topic, VoteType


def _voter(username):
    """Return a user with an indexer record who may vote."""
    user = User.objects.create_user(username, email=username + '@example.org')
    country = Country.objects.get_or_create(code='XZZ',
                                            name='Test Country')[0]
    Indexer.objects.create(user=user, country=country)
    user.user_permissions.add(Permission.objects.get(
      content_type__app_label='indexer', codename='can_vote'))
    return user


def _ballot(author, max_votes, max_winners, secret=False):
    """Return an open ballot with the options A, B and C."""
    agenda = Agenda.objects.create(
      name='Test Agenda', secret_ballot=secret,
      permission=Permission.objects.get(content_type__app_label='indexer',
                                        codename='can_vote'))
    vote_type = VoteType.objects.create(
      name='Test Type', max_votes=max_votes, max_winners=max_winners)
    topic = Topic.objects.create(
      name='Test Topic', agenda=agenda, vote_type=vote_type, author=author,
      open=True, deadline=timezone.now() + datetime.timedelta(days=7))
    for position, name in enumerate('ABC'):
        topic.options.create(name=name, ballot_position=position)
    return topic


def _vote_for(topic, *names):
    """Return the data that the ballot page sends for a vote for names."""
    return {'option': [topic.options.get(name=name).id for name in names]}


def _ranking(topic, **ranks):
    """
    Return the data that the ballot page sends for these ranks, with an
    empty rank for each other option.
    """
    return {'option_%d' % option.id: ranks.get(option.name, '')
            for option in topic.options.all()}


def _counts(topic):
    """Return the number of votes of each option that has votes."""
    return dict(Counter(topic.options.filter(votes__isnull=False)
                        .values_list('name', flat=True)))


@pytest.mark.django_db(transaction=True)
def test_votes_at_the_same_moment(mailoutbox, settings, tmp_path):
    """
    A ballot sent twice at the same moment by one voter counts once, on
    every kind of ballot, with one receipt for a secret ballot (issue
    #70). Two voters who vote at the same moment do not wait for each
    other, and both votes count. The cases share one test, since a
    transactional test empties the database when it ends.
    """
    settings.VOTING_DIR = str(tmp_path)
    voter, other = _voter('voter'), _voter('other')
    url = reverse('vote')

    one = _ballot(voter, max_votes=1, max_winners=1)
    several = _ballot(voter, max_votes=3, max_winners=3)
    ranked = _ballot(voter, max_votes=None, max_winners=1)
    secret = _ballot(voter, max_votes=1, max_winners=1, secret=True)
    sent = {'one': (one, _vote_for(one, 'A')),
            'several': (several, _vote_for(several, 'A', 'B')),
            'ranked': (ranked, _ranking(ranked, A='1', B='2')),
            'secret': (secret, _vote_for(secret, 'A'))}
    counted = {}
    for kind, (topic, data) in sent.items():
        first, second = _client(voter), _client(voter)
        responses = _behind_held_row(voter,
                                     lambda: first.post(url, data),
                                     lambda: second.post(url, data))
        assert [response.status_code for response in responses
                if response.status_code >= 500] == []
        counted[kind] = _counts(topic)
    counted['receipts'] = list(secret.receipts.values_list('voter',
                                                           flat=True))
    counted['mails'] = [mail.to for mail in mailoutbox]

    assert counted == {'one': {'A': 1},
                       'several': {'A': 1, 'B': 1},
                       'ranked': {'A': 1, 'B': 1, 'C': 1},
                       'secret': {'A': 1},
                       'receipts': [voter.id],
                       'mails': [[voter.email]]}

    # Both requests hold the row of their voter when they wait for the
    # option: neither waits for the other voter.
    shared = _ballot(voter, max_votes=1, max_winners=1)
    first, second = _client(voter), _client(other)
    data = _vote_for(shared, 'A')
    responses = _behind_held_row(Option.objects.get(id=data['option'][0]),
                                 lambda: first.post(url, data),
                                 lambda: second.post(url, data))

    assert [response.status_code for response in responses] == [302, 302]
    assert _counts(shared) == {'A': 2}
    assert set(shared.options.get(name='A').votes.values_list(
      'voter', flat=True)) == {voter.id, other.id}
