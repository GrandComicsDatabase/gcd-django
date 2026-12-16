import datetime

import pytest

from django.contrib.auth.models import Permission, User
from django.test import override_settings
from django.utils import timezone

from apps.voting.models import Agenda, AgendaMailingList, MailingList, \
                               Option, Topic, Vote, VoteType, \
                               TYPE_CHARTER, TYPE_PASS_FAIL
from apps.voting.views import _calculate_results

LOCMEM = 'django.core.mail.backends.locmem.EmailBackend'
CHARTER_NOTE = 'Charter Amendments require a 2/3 majority'


def _topic(vote_type_name, allows_abstentions=False, name='Motion'):
    """
    A topic past its deadline, on an agenda that mails its results to a
    mailing list.
    """
    vote_type, created = VoteType.objects.get_or_create(
      name=vote_type_name, defaults={'max_votes': 1, 'max_winners': 1})
    agenda = Agenda.objects.create(name='Board',
                                   permission=Permission.objects.first(),
                                   allows_abstentions=allows_abstentions)
    AgendaMailingList.objects.create(
      agenda=agenda, on_vote_close=True,
      mailing_list=MailingList.objects.create(address='list@example.org'))
    author = User.objects.get_or_create(username='author')[0]
    # Saving the topic adds its For and Against (and Abstain) options.
    return Topic.objects.create(
      name=name, agenda=agenda, vote_type=vote_type, author=author,
      deadline=timezone.now() - datetime.timedelta(days=1))


def _vote(topic, **votes):
    for option_name, count in votes.items():
        option = topic.options.get(name=option_name)
        for i in range(count):
            voter = User.objects.create_user(
              '%s %s %d' % (topic.name, option_name, i))
            Vote.objects.create(option=option, voter=voter)


def _result(topic):
    topic.refresh_from_db()
    return topic.invalid, \
        [option.name for option in topic.options.filter(result=True)]


@pytest.mark.django_db
@pytest.mark.parametrize(('votes', 'winner'), (
    ({'For': 1, 'Against': 1}, 'Against'),
    ({'For': 2, 'Against': 1}, 'For'),
    ({'For': 1, 'Against': 2}, 'Against'),
    ({'For': 2}, 'For'),
    ({'Against': 2}, 'Against'),
))
def test_pass_fail_result(votes, winner):
    topic = _topic(TYPE_PASS_FAIL)
    _vote(topic, **votes)

    _calculate_results([topic])

    assert _result(topic) == (False, [winner])


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND=LOCMEM, BETA=False)
def test_tied_pass_fail_mails_that_the_motion_failed(mailoutbox):
    topic = _topic(TYPE_PASS_FAIL)
    _vote(topic, For=1, Against=1)

    _calculate_results([topic])

    assert len(mailoutbox) == 1
    assert 'The motion FAILED' in mailoutbox[0].body
    assert 'failed to produce a valid result' not in mailoutbox[0].body


@pytest.mark.django_db
def test_pass_fail_abstentions_do_not_decide():
    topic = _topic(TYPE_PASS_FAIL, allows_abstentions=True)
    _vote(topic, For=1, Abstain=2)

    _calculate_results([topic])

    assert _result(topic) == (False, ['For'])


@pytest.mark.django_db
def test_pass_fail_with_a_renamed_option_takes_the_general_path():
    """Without its For option a motion is counted like other topics."""
    topic = _topic(TYPE_PASS_FAIL)
    topic.options.filter(name='For').update(name='Yes')
    _vote(topic, Yes=1, Against=1)

    _calculate_results([topic])

    assert _result(topic) == (True, ['Yes', 'Against'])


@pytest.mark.django_db
@pytest.mark.parametrize(('votes', 'winner'), (
    ({'For': 2, 'Against': 1}, 'For'),
    ({'For': 1, 'Against': 1}, 'Against'),
    ({'For': 3}, 'For'),
    ({'Against': 3}, 'Against'),
))
def test_charter_needs_two_thirds(votes, winner):
    topic = _topic(TYPE_CHARTER)
    _vote(topic, **votes)

    _calculate_results([topic])

    assert _result(topic) == (False, [winner])


@pytest.mark.django_db
def test_charter_with_a_renamed_option_raises():
    """The 2/3 majority needs both options: no result by plain majority."""
    topic = _topic(TYPE_CHARTER)
    topic.options.filter(name='Against').update(name='No')
    _vote(topic, For=3, No=2)

    with pytest.raises(Option.DoesNotExist):
        _calculate_results([topic])

    assert _result(topic) == (False, [])


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND=LOCMEM, BETA=False)
def test_charter_note_only_in_the_mail_of_the_charter(mailoutbox):
    charter = _topic(TYPE_CHARTER, name='Charter')
    _vote(charter, For=3, Against=1)
    motion = _topic(TYPE_PASS_FAIL, name='Motion')
    _vote(motion, For=2, Against=1)

    _calculate_results([charter, motion])

    bodies = {mail.subject: mail.body for mail in mailoutbox}
    subject = 'GCD Vote #%d Result: %s'
    assert CHARTER_NOTE in bodies[subject % (charter.id, 'Charter')]
    assert CHARTER_NOTE not in bodies[subject % (motion.id, 'Motion')]


def _ballot(vote_type_name, max_votes, max_winners, quorum=1):
    """
    A topic past its deadline with the options A and B, on an agenda that
    allows abstentions, so the topic also gets its Abstain option.
    """
    vote_type, created = VoteType.objects.get_or_create(
      name=vote_type_name,
      defaults={'max_votes': max_votes, 'max_winners': max_winners})
    agenda = Agenda.objects.create(name='Board',
                                   permission=Permission.objects.first(),
                                   allows_abstentions=True, quorum=quorum)
    AgendaMailingList.objects.create(
      agenda=agenda, on_vote_close=True,
      mailing_list=MailingList.objects.create(address='list@example.org'))
    author = User.objects.get_or_create(username='author')[0]
    topic = Topic.objects.create(
      name='Election', agenda=agenda, vote_type=vote_type, author=author,
      deadline=timezone.now() - datetime.timedelta(days=1))
    topic.options.create(name='A', ballot_position=0)
    topic.options.create(name='B', ballot_position=1)
    return topic


def _rank(topic, count, *option_names):
    """`count` voters who each rank the options in the given order."""
    for i in range(count):
        voter = User.objects.create_user(
          '%s %s %d' % (topic.name, ' '.join(option_names), i))
        for rank, option_name in enumerate(option_names, start=1):
            Vote.objects.create(option=topic.options.get(name=option_name),
                                voter=voter, rank=rank)


@pytest.mark.django_db
@pytest.mark.parametrize(('votes', 'winner'), (
    ({'Abstain': 3, 'A': 2, 'B': 1}, 'A'),
    ({'Abstain': 2, 'A': 2, 'B': 1}, 'A'),
    ({'Abstain': 2, 'B': 1}, 'B'),
))
def test_abstain_does_not_win_a_vote_with_max_votes(votes, winner):
    """
    Issue #175: an option named Abstain is not allowed to win, also when
    it has the most votes or ties with the winner.
    """
    topic = _ballot('Choose One', max_votes=1, max_winners=1)
    _vote(topic, **votes)

    _calculate_results([topic])

    assert _result(topic) == (False, [winner])


@pytest.mark.django_db
def test_abstentions_count_towards_the_quorum():
    """
    Issue #175: abstentions count towards the quorum, yet Abstain does
    not win.
    """
    topic = _ballot('Choose One', max_votes=1, max_winners=1, quorum=3)
    _vote(topic, Abstain=2, A=1)

    _calculate_results([topic])

    assert _result(topic) == (False, ['A'])


@pytest.mark.django_db
def test_abstain_does_not_win_a_ranked_vote():
    """
    Issue #175: Abstain, ranked first by most voters, does not win the
    Schulze count; the winner comes from the other options.
    """
    topic = _ballot('Ranked Choice', max_votes=None, max_winners=1)
    _rank(topic, 3, 'Abstain', 'A', 'B')
    _rank(topic, 2, 'B', 'A', 'Abstain')

    _calculate_results([topic])

    assert _result(topic) == (False, ['A'])


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND=LOCMEM, BETA=False)
def test_ranked_vote_with_only_abstentions_has_no_valid_result(mailoutbox):
    """
    Issue #175: when every voter ranks only Abstain, no option may win, so
    the vote has no valid result and the result mail says so.
    """
    topic = _ballot('Ranked Choice', max_votes=None, max_winners=1)
    _rank(topic, 2, 'Abstain')

    _calculate_results([topic])

    assert _result(topic) == (True, [])
    assert topic.result_calculated
    assert len(mailoutbox) == 1
    assert 'failed to produce a valid result' in mailoutbox[0].body


@pytest.mark.django_db
@pytest.mark.parametrize('vote_type_name', ('Choose One', 'Ranked Choice'))
def test_abstain_in_other_letter_case_does_not_win(vote_type_name):
    """
    A topic takes an option named abstain in any letter case as its
    Abstain option (topic_post_save adds no other), so that one does not
    win either.
    """
    max_votes = 1 if vote_type_name == 'Choose One' else None
    topic = _ballot(vote_type_name, max_votes=max_votes, max_winners=1)
    topic.options.filter(name='Abstain').update(name='abstain')
    _rank(topic, 2, 'abstain')
    _rank(topic, 1, 'A')

    _calculate_results([topic])

    assert _result(topic) == (False, ['A'])
