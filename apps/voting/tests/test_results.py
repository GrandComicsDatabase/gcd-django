import datetime
import re

import pytest

from django.contrib.auth.models import Permission, User
from django.test import override_settings
from django.urls import reverse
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


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND=LOCMEM, BETA=False)
@pytest.mark.parametrize(('vote_type_name', 'places'), (
    ('Choose One', 1),
    ('Board Election: Choose Four', 4),
))
def test_vote_with_max_votes_and_only_abstentions_has_no_valid_result(
        vote_type_name, places, mailoutbox):
    """
    Issue #175: when every voter chooses Abstain, no option may win, so
    the vote has no valid result and the result mail says so instead of
    announcing the winners with an empty list.
    """
    topic = _ballot(vote_type_name, max_votes=places, max_winners=places)
    _vote(topic, Abstain=2)

    _calculate_results([topic])

    assert _result(topic) == (True, [])
    assert topic.result_calculated
    assert len(mailoutbox) == 1
    assert 'failed to produce a valid result' in mailoutbox[0].body
    assert 'The following option(s) won' not in mailoutbox[0].body


@pytest.mark.django_db
def test_vote_with_max_votes_and_no_vote_has_no_valid_result():
    """
    An agenda without a quorum counts a ballot on which nobody voted: no
    option may win, so it has no valid result either.
    """
    topic = _ballot('Choose One', max_votes=1, max_winners=1,
                    quorum=0)

    _calculate_results([topic])

    assert _result(topic) == (True, [])
    assert topic.result_calculated


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND=LOCMEM, BETA=False)
def test_vote_below_its_quorum_sends_the_no_result_mail(mailoutbox):
    """
    Policy_Procedures: "If a quorum is not reached, the Policy
    Coordinators may opt to either call for a vote to dismiss the agenda
    item unresolved, or call for a re-vote after one week."  A vote below
    its quorum has no valid result (the ballot page says so), and the
    result mail tells the list, with the count against the quorum.
    """
    topic = _ballot('Choose One', max_votes=1, max_winners=1, quorum=3)
    _vote(topic, A=1)

    _calculate_results([topic])

    assert _result(topic) == (True, [])
    assert topic.result_calculated
    assert len(mailoutbox) == 1
    assert mailoutbox[0].subject == 'GCD Vote #%d Result: Election' % \
        topic.id
    assert 'failed to produce a valid result' in mailoutbox[0].body
    assert 'quorum: 1 of the 3 voters' in mailoutbox[0].body
    assert 'The following option(s) won' not in mailoutbox[0].body


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND=LOCMEM, BETA=False)
def test_ballot_nobody_voted_on_sends_the_no_result_mail(mailoutbox):
    """
    With the default quorum of 1, a ballot on which nobody voted has no
    valid result, and the result mail says so once: the agenda page
    counts only topics whose result is not yet calculated.
    """
    topic = _ballot('Ranked Choice', max_votes=None, max_winners=1)

    _calculate_results([topic])

    assert _result(topic) == (True, [])
    assert len(mailoutbox) == 1
    assert 'failed to produce a valid result' in mailoutbox[0].body
    assert 'quorum: 0 of the 1 voters' in mailoutbox[0].body

    _calculate_results(Topic.objects.filter(id=topic.id,
                                            result_calculated=False))

    assert len(mailoutbox) == 1


@pytest.mark.django_db
def test_renamed_motion_with_only_abstentions_has_no_valid_result():
    """
    A motion without its For option is counted like "Choose One", also
    when every voter abstains.
    """
    topic = _topic(TYPE_PASS_FAIL, allows_abstentions=True)
    topic.options.filter(name='For').update(name='Yes')
    _vote(topic, Abstain=2)

    _calculate_results([topic])

    assert _result(topic) == (True, [])


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND=LOCMEM, BETA=False)
@pytest.mark.parametrize('vote_type_name', (TYPE_PASS_FAIL, TYPE_CHARTER))
def test_motion_with_only_abstentions_fails(vote_type_name, mailoutbox):
    """
    Policy_Procedures: "Abstentions do not count towards the total for
    finding a majority."  A motion with no vote for it has no majority,
    so it fails, and the result mail says so.
    """
    topic = _topic(vote_type_name, allows_abstentions=True)
    _vote(topic, Abstain=2)

    _calculate_results([topic])

    assert _result(topic) == (False, ['Against'])
    assert len(mailoutbox) == 1
    assert 'The motion FAILED' in mailoutbox[0].body


@pytest.mark.django_db
@pytest.mark.parametrize('secret', (False, True))
@pytest.mark.parametrize(('vote_type_name', 'places'), (
    ('Choose One', 1),
    ('Board Election: Choose Four', 4),
    ('Ranked Choice', None),
))
def test_pages_of_a_ballot_where_every_voter_abstains(
        vote_type_name, places, secret, client, tmp_path, settings):
    """
    Two voters choose only Abstain on the ballot page.  After the
    deadline the agenda lists the ballot as invalid with no result, and
    the ballot page says that it has no valid result.
    """
    settings.EMAIL_BACKEND = LOCMEM
    settings.VOTING_DIR = str(tmp_path)
    topic = _ballot(vote_type_name, max_votes=places,
                    max_winners=places or 1)
    can_vote = Permission.objects.get(content_type__app_label='indexer',
                                      codename='can_vote')
    Agenda.objects.filter(id=topic.agenda_id).update(
      permission=can_vote, secret_ballot=secret)
    now = timezone.now()
    Topic.objects.filter(id=topic.id).update(
      open=True, deadline=now + datetime.timedelta(days=1))
    ballot_url = reverse('ballot', kwargs={'id': topic.id})

    for name in ('first', 'second'):
        voter = User.objects.create_user(name, email=name + '@example.org')
        voter.user_permissions.add(can_vote)
        client.force_login(voter)
        page = client.get(ballot_url).content.decode()
        if places:
            abstain = re.search(r'name="option" value="(\d+)"[^>]*>Abstain',
                                page)
            data = {'option': abstain.group(1)}
        else:
            # A browser also sends the ranks that the voter leaves empty.
            ranks = dict(re.findall(r'name="(option_\d+)"[^>]*>(\w+)', page))
            data = {field: '1' if option == 'Abstain' else ''
                    for field, option in ranks.items()}
        response = client.post(reverse('vote'), data)
        # An accepted vote goes back to the ballot page.  A refused vote
        # also answers 302, but to the error page of render_error.
        assert (response.status_code, response.url) == (302, ballot_url)
        assert topic.has_vote_from(voter)
    Topic.objects.filter(id=topic.id).update(
      deadline=now - datetime.timedelta(hours=1))

    agenda_page = client.get(topic.agenda.get_absolute_url())
    ballot_page = client.get(ballot_url)

    row = agenda_page.content.decode().split('<h3> Results </h3>')[1]
    assert topic.name in row
    assert '[no result]' in row
    assert 'INVALID' in row
    assert 'This ballot did not produce a valid result' in \
        ballot_page.content.decode()


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND=LOCMEM, BETA=False)
@pytest.mark.parametrize(('ranks', 'result'), (
    ({'Abstain': '1', 'A': ''}, (True, [])),
    ({'Abstain': '1', 'A': '2'}, (True, [])),
    ({'A': '1', 'Abstain': ''}, (False, ['A'])),
    ({'A': '1', 'Abstain': '1'}, (False, ['A'])),
))
def test_abstention_on_a_ranked_ballot_with_one_option(ranks, result, client):
    """
    Issue #175: an option does not win when every voter abstains.  The
    ballot page tells the voter that a blank option is "the same as
    giving those options a rank lower than all numbered options", so
    Abstain first and A blank is the same vote as Abstain first and A
    second, and neither is a vote for A.
    """
    topic = _ballot('Ranked Choice', max_votes=None, max_winners=1)
    topic.options.get(name='B').delete()
    can_vote = Permission.objects.get(content_type__app_label='indexer',
                                      codename='can_vote')
    Agenda.objects.filter(id=topic.agenda_id).update(permission=can_vote)
    now = timezone.now()
    Topic.objects.filter(id=topic.id).update(
      open=True, deadline=now + datetime.timedelta(days=1))
    voter = User.objects.create_user('voter', email='voter@example.org')
    voter.user_permissions.add(can_vote)
    client.force_login(voter)

    response = client.post(reverse('vote'), {
      'option_%d' % topic.options.get(name=name).id: rank
      for name, rank in ranks.items()})

    # A refused vote also answers 302, but to the page of render_error.
    assert (response.status_code, response.url) == \
        (302, reverse('ballot', kwargs={'id': topic.id}))
    assert Vote.objects.filter(option__topic=topic, voter=voter).count() == 2
    Topic.objects.filter(id=topic.id).update(
      deadline=now - datetime.timedelta(hours=1))
    topic.refresh_from_db()

    _calculate_results([topic])

    assert _result(topic) == result
