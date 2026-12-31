"""Tests that a vote counts only on a ballot that is open."""

import pytest

from django.urls import reverse

from apps.voting.models import Vote, VoteType
from apps.voting.tests.test_change_vote import _ballot, _voter

REFUSAL = 'This ballot is not open for votes.'
ONE_BALLOT = 'You can vote on only one ballot at a time.'


def _vote_for(client, topic):
    """Vote For on `topic` as a member and return the page shown."""
    client.force_login(_voter())
    return client.post(reverse('vote'),
                       {'option': topic.options.get(name='For').id},
                       follow=True)


@pytest.mark.django_db
@pytest.mark.parametrize('days, is_open, result_calculated', [
    (-1, True, False), (1, False, False), (1, True, True)],
    ids=['past_deadline', 'not_opened', 'result_counted'])
def test_vote_on_a_ballot_that_is_not_open_is_refused(
  client, days, is_open, result_calculated):
    """
    The ballot page shows no form once the deadline has passed or the
    result is counted, nor before the ballot is opened; a vote sent
    anyway is refused and not saved.
    """
    topic = _ballot(days=days, is_open=is_open,
                    result_calculated=result_calculated)

    response = _vote_for(client, topic)

    assert REFUSAL in response.content.decode()
    assert not Vote.objects.filter(option__topic=topic).exists()


@pytest.mark.django_db
def test_vote_on_an_open_ballot_is_saved(client):
    """A vote before the deadline on an opened ballot is saved."""
    topic = _ballot()

    response = _vote_for(client, topic)

    assert REFUSAL not in response.content.decode()
    assert Vote.objects.filter(option__topic=topic,
                               option__name='For').count() == 1


@pytest.mark.django_db
def test_vote_on_two_ballots_at_once_is_refused(client):
    """
    A vote with an option of an open ballot that allows two choices and
    one of a ballot that is not open is refused, and nothing is saved.
    """
    closed = _ballot(is_open=False)
    topic = _ballot()
    topic.vote_type = VoteType.objects.create(
      name='Test Two Choices', max_votes=2, max_winners=2)
    topic.save()
    client.force_login(_voter())

    response = client.post(reverse('vote'), {'option': [
      topic.options.get(name='For').id,
      closed.options.get(name='Against').id]}, follow=True)

    assert ONE_BALLOT in response.content.decode()
    assert not Vote.objects.exists()
