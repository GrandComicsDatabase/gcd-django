import hashlib
from random import random
import os.path
from py3votecore.schulze_method import SchulzeMethod
from py3votecore.condorcet import CondorcetHelper

from django.conf import settings
from django.db.models import F, Prefetch, Q
import django.urls as urlresolvers
from django.core.mail import send_mail
from django.http import HttpResponseRedirect
from django.shortcuts import render, get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _
from django.contrib.auth.decorators import permission_required
from django.contrib.auth.models import User
from django.contrib.auth.views import redirect_to_login

from apps.indexer.views import render_error
from apps.voting.models import Agenda, Option, Receipt, Topic, Vote, \
                               TYPE_CHARTER, TYPE_PASS_FAIL
from functools import reduce

EMAIL_RESULT = """
All ballots have been received for the following topic from the %s agenda:

  %s

The results are:

%s

Please go to %s for more details.
"""

EMAIL_RECEIPT = """
This is your receipt for your vote in the secret ballot election for %s.
You voted for:
%s

If anything has gone wrong with your vote, or if the election allows you to
change your vote and you wish to change it, you will need to provide the
following two pieces of information to the voting administrator (%s)
in order to match account to your votes.  Note that changing your vote
may require you to disclose your vote choices to the voting administrator.

secret key:
'%s'
vote id:
'%s'
"""


def _classify_topics(topics, user):
    # Permissions are returned as appname.codename by get_all_permissions().
    if user.is_anonymous:
        my_topics = ()
        forbidden_topics = topics
    elif user.is_superuser:
        # Superusers have all permissions, which can be very expensive in
        # the else clause.  Non-superusers tend to have just a few permissions.
        my_topics = topics
        forbidden_topics = ()
    else:
        q_list = []
        # You can't actually get a query_set of the user's permissions, just
        # this list of strings that stuff the app label and code name together.
        # So we have to build queries that match each of the actual
        # permissions, and then OR those all together.
        for p in user.get_all_permissions():
            app_label, code_name = p.split('.', 1)
            q_list.append(
              Q(agenda__permission__codename=code_name,
                agenda__permission__content_type__app_label=app_label))

        can_vote = reduce(lambda x, y: x | y, q_list)
        my_topics = topics.filter(can_vote)
        forbidden_topics = topics.exclude(can_vote)

    voted_topics = []
    pending_topics = []
    for topic in my_topics:
        if topic.has_vote_from(user):
            voted_topics.append(topic)
        else:
            pending_topics.append(topic)
    return (pending_topics, voted_topics, forbidden_topics)


def dashboard(request):
    topics = Topic.objects.filter(deadline__gte=timezone.now(), open=True,
                                  result_calculated=False)

    # We ignore the forbidden topics on the dashboard and only show relevant
    # topics.
    pending_topics, voted_topics, forbidden_topics = _classify_topics(
      topics, request.user)
    return render(request, 'voting/dashboard.html',
                  {'voted_topics': voted_topics,
                   'pending_topics': pending_topics,
                   'agendas': Agenda.objects.all()})


def _for_and_against(topic):
    """
    The For and Against options of a Pass / Fail or Charter topic, with
    their vote counts also when they got no votes.  None for other types,
    and for a Pass / Fail topic that lacks one of them (renamed, say): it
    takes the general path.  The 2/3 majority of a Charter topic needs
    both, so there a missing one raises Option.DoesNotExist.
    """
    if topic.vote_type.name not in (TYPE_PASS_FAIL, TYPE_CHARTER):
        return None
    if topic.vote_type.name == TYPE_PASS_FAIL:
        names = set(topic.options.values_list('name', flat=True))
        if not {'For', 'Against'} <= names:
            return None
    options = topic.counted_options()
    return options.get(name='For'), options.get(name='Against')


def _calculate_results(unresolved):
    """
    Given a QuerySet of unresolved topics (with expired deadlines),
    resolve them into results, possibly indicating a tie of some sort.

    An option named Abstain never wins (issue #175): its votes count
    towards the quorum, but it does not compete for a winning place.
    A vote that leaves no option to win has no valid result, and so has a
    vote below the agenda's quorum; the result mail says so, with the
    count against the quorum in the second case.
    """

    for topic in unresolved:
        # if topic.agenda.quorum:
            # raise Exception, '%d / %d' % (topic.agenda.quorum, topic.num_voters())
        quorum = topic.agenda.quorum
        num_voters = topic.num_voters() if quorum else 0
        if quorum and num_voters < quorum:
            # Mark invalid with no results.  Somewhat counter-intuitively,
            # we consider the results to have been "calculated" in this case
            # (specifically, we calculated that there are no valid results).
            # The result mail says so; the agenda page does not count a
            # calculated topic again.
            topic.invalid = True
            topic.result_calculated = True
            topic.save()
            _send_result_email(
              topic, '\n\nThe vote did not reach its quorum: %d of the %d '
                     'voters needed voted.' % (num_voters, quorum))
            continue

        # Currently, proceed with results even if there are fewer results
        # than expected.  It is conceivable that this is a valid outcome,
        # for instance, if only three candidates receive any votes in a Board
        # election, then there should be only three winners even though there
        # are four or five positions.

        extra = ''
        # The options that compete for the winning places when the vote
        # type has max_votes; Abstain does not compete.
        options = topic.counted_options().filter(num_votes__gt=0)\
                       .exclude(name__iexact='Abstain')
        num_options = options.count()
        for_and_against = _for_and_against(topic)

        if for_and_against:
            for_option, against_option = for_and_against
            if topic.vote_type.name == TYPE_CHARTER:
                # Charter amendments require a 2/3 majority.
                total_votes = for_option.num_votes + against_option.num_votes
                passed = total_votes > 0 and \
                    for_option.num_votes >= (total_votes * (2.0 / 3.0))
                extra = ('\n\nPlease note that Charter Amendments require a '
                         '2/3 majority to pass.')
            else:
                # A Pass / Fail motion needs more votes for than against,
                # so a tie fails.
                passed = for_option.num_votes > against_option.num_votes
            winner = for_option if passed else against_option
            winner.result = True
            winner.save()

            # It's not possible for this sort of measure to tie- it either
            # passes or it fails.  Abstentions do not count.
            topic.invalid = False
            topic.result_calculated = True
            topic.save()

        elif not topic.vote_type.max_votes:
            # evaluate Schulze method. First collect votes, than use library.
            voters = User.objects.filter(votes__option__topic=topic).distinct()
            options = topic.options.all()
            abstain_ids = set(options.filter(name__iexact='Abstain')
                                     .values_list('id', flat=True))
            ballots = []
            for voter in voters:
                votes = Vote.objects.filter(option__in=options, voter=voter)\
                                    .order_by(
                                      F('rank').asc(nulls_last=True))
                ordered_votes = []
                last_rank = None
                current_rank = 0
                for vote in votes:
                    if ordered_votes and vote.rank == last_rank:
                        ordered_votes[-1].append(vote.option_id)
                    else:
                        ordered_votes.append([vote.option_id])
                        last_rank = vote.rank
                        current_rank += 1
                    vote.rank = current_rank
                    vote.save()
                # Abstain is not a candidate of the count, so it cannot
                # win; the other ranks of the voter count as ranked.  A
                # voter who ranks Abstain first and all the other options
                # together after it gives no ballot: the options left
                # blank have no rank and are together after the others.
                if len(ordered_votes) <= 2 and \
                   abstain_ids.issuperset(ordered_votes[0]):
                    continue
                ordered_votes = [
                  [option_id for option_id in group
                   if option_id not in abstain_ids]
                  for group in ordered_votes]
                ballots.append({'ballot': [group for group in ordered_votes
                                           if group]})
            if not ballots:
                # No ballot is left: nobody voted, every voter abstained,
                # or the ballot is secret and its rankings are stored
                # without their voter, so they cannot be put together
                # into ballots.  No option may win: as for a tie, there is
                # no valid result, and the result mail asks the vote
                # administrators to follow up.
                topic.invalid = True
                topic.result_calculated = True
                topic.save()
                _send_result_email(topic)
                continue
            result = SchulzeMethod(
              ballots,
              ballot_notation=CondorcetHelper.BALLOT_NOTATION_GROUPING)
            if hasattr(result, 'tied_winners'):
                # Schulze method can be tied as well, treat as other ties
                options = Option.objects.filter(id__in=result.tied_winners)
                for option in options:
                    option.result = True
                    option.save()
                topic.invalid = True
                topic.result_calculated = True
                topic.save()
            else:
                option = Option.objects.get(id=result.winner)
                option.result = True
                option.save()
                options = options.exclude(id=result.winner)
                for option in options:
                    option.result = False
                    option.save()
                topic.result_calculated = True
                topic.save()

        elif topic.vote_type.max_votes <= topic.vote_type.max_winners:
            if not num_options:
                # Every voter chose Abstain, or nobody voted: no option may
                # win, so there is no valid result, as in a ranked vote.
                topic.invalid = True

            # Flag ties that affect the validity of the results,
            # and set any tied options after the valid winning range
            # to a "winning" result as well, indicating that they are all
            # equally plausible as winners despite producing more winners
            # than are allowed.
            i = topic.vote_type.max_winners
            while (i > 0 and i < num_options and
                   options[i-1].num_votes == options[i].num_votes):
                topic.invalid = True

                # Note that setting options[i].result = True and then
                # saving options[i] does not work, probably as a side effect of
                # evaluationg the options queryset (it's not actualy an array)
                option = options[i]
                option.result = True
                option.save()
                i += 1

            # Set all non-tied winning results.
            for option in options[0:topic.vote_type.max_winners]:
                option.result = True
                option.save()

            topic.result_calculated = True
            topic.save()

        else:
            return

        _send_result_email(topic, extra)


def _send_result_email(topic, extra=''):
    for list_config in topic.agenda.agenda_mailing_lists.all():
        if list_config.on_vote_close:
            result = None
            if topic.invalid:
                result = ('This vote failed to produce a valid result, '
                          'possibly because of a tie.  '
                          'The vote administrators will follow up as needed.')
            elif topic.vote_type.name in (TYPE_PASS_FAIL, TYPE_CHARTER):
                result_name = topic.options.get(result=True).name
                if result_name == 'For':
                    result = 'The motion PASSED'
                elif result_name == 'Against':
                    result = 'The motion FAILED'

            if result is None:
                # Either it's not a pass/fail or charter, or the options
                # were renamed so we can't convert to PASS/FAIL.
                result = 'The following option(s) won:\n'
                for winner in topic.options.filter(result=True):
                    result += '  * %s\n' % winner.name

            result += extra
            email_body = EMAIL_RESULT % (topic.agenda, topic.text, result,
                                         settings.SITE_URL.rstrip('/') +
                                         topic.get_absolute_url())

            list_config.send_mail(
              subject="GCD Vote #%d Result: %s" % (topic.id, topic),
              message=email_body)


def topic(request, id):
    """
    Show a ballot. Voting members see every ballot and vote on open ones.
    Everyone can read a closed ballot; its voters' names are shown to
    voting members, and to everyone on a Board agenda, never when secret.
    """
    topic = get_object_or_404(Topic, id=id)
    is_voter = request.user.has_perm('indexer.can_vote')
    closed = topic.deadline < timezone.now() or topic.result_calculated
    # As on the agenda page, a ballot that was never opened has no result.
    has_result = closed and (topic.open or topic.result_calculated)

    if not is_voter and not has_result:
        if request.user.is_anonymous:
            return redirect_to_login(request.get_full_path())
        return render_error(
          request, 'You do not have permission to vote on this topic.')
    if has_result and not topic.result_calculated:
        # Count the votes as the agenda page does, so that a ballot short
        # of its quorum or tied shows as invalid, with no names.
        _calculate_results([topic])
    if request.user.is_authenticated:
        voted = topic.has_vote_from(request.user)
        # Note that if this was a secret ballot, this will be an empty
        # queryset.  That is OK, the UI won't look at it in that case.
        # But this is why "voted" is not just a check for at least one vote.
        # The voter's own votes of all the options, read in one query: the
        # show_rank filter takes from them the ranks of the table of the
        # current vote and of the form.
        own_votes = Prefetch('votes',
                             queryset=Vote.objects.filter(voter=request.user))
        # An option left blank in a ranking has no rank and comes last.
        votes = topic.options.filter(votes__voter=request.user) \
                             .order_by(
                               F('votes__rank').asc(nulls_last=True),
                               'ballot_position', 'name', 'id') \
                             .prefetch_related(own_votes)
        options = topic.options.prefetch_related(own_votes)
    else:
        voted, votes = False, topic.options.none()
        options = votes
    on_board = topic.agenda.permission.codename == 'on_board'
    show_voters = not topic.agenda.secret_ballot and (is_voter or on_board)

    return render(request, 'voting/topic.html',
                  {'topic': topic,
                   'voted': voted,
                   'votes': votes,
                   'options': options,
                   'closed': closed,
                   'show_voters': show_voters,
                   'settings': settings})


@permission_required('indexer.can_vote')
def vote(request):
    """
    Save the vote that the form of the ballot page sends, on one ballot
    that is open. On a ballot that is not secret it replaces the voter's
    earlier vote; on a secret one a second vote is refused.
    A vote for more options than the ballot allows is refused, and the
    earlier vote stays.
    A rank is saved as the voter typed it. An option left blank in a
    ranking is saved with no rank, and counts after all the ranked ones.
    """
    if request.method != 'POST':
        return render_error(
          request, 'Please access this page through the correct form.')

    # Two votes that one voter sends at the same moment would both find no
    # earlier vote, so the second one waits here until the first is saved.
    User.objects.select_for_update().get(pk=request.user.pk)

    first = True
    topic = None
    voter = None
    option_params = request.POST.getlist('option')
    ranks = {}
    new_votes = []
    if not option_params:
        # ranked_choice, collect all ranks
        values = list(request.POST)
        for value in values:
            if value.startswith('option'):
                if request.POST[value]:
                    try:
                        ranks[int(value[7:])] = int(request.POST[value])
                    except ValueError:
                        return render_error(
                          request,
                          'You must enter a full number for the ranking.')
                else:
                    ranks[int(value[7:])] = None
        # A ranking with every rank blank chooses no option, as a form
        # with no option checked: the check below refuses both.
        if all(rank is None for rank in ranks.values()):
            ranks = {}
        options = Option.objects.filter(id__in=list(ranks))
    else:
        options = Option.objects.filter(id__in=option_params)
        # Get all of these now because we may need to iterate twice.
        options = options.select_related('topic__agenda',
                                         'topic__vote_type').all()
    if not options:
        return render_error(request,
                            'You must choose at least one option to vote.')
    # The checks below look at the ballot of the first option only.
    if len({option.topic_id for option in options}) > 1:
        return render_error(request,
                            _('You can vote on only one ballot at a time.'))
    for option in options:
        if first is True:
            first = False
            topic = option.topic
            if not request.user.has_perm(
                '%s.%s' %
                (topic.agenda.permission.content_type.app_label,
                 topic.agenda.permission.codename)):
                return render_error(
                  request,
                  'We are sorry, but you do not have permission to vote '
                  'on this ballot.  You must have the "%s" permission.' %
                  topic.agenda.permission.name)

            # The same conditions as the open ballots of the agenda page.
            if not topic.open or topic.result_calculated or \
               topic.deadline <= timezone.now():
                return render_error(request,
                                    _('This ballot is not open for votes.'))

            if topic.token is not None and \
               request.POST['token'].strip() != topic.token:
                return render_error(
                  request,
                  'You must supply an authorization token in order '
                  'to vote on this topic.')

            # The options found, not the values sent: a request can send
            # them as ranks, or repeat one. No limit means no check.
            if topic.vote_type.max_votes and \
               len(options) > topic.vote_type.max_votes:
                plural = 's' if len(options) > 1 else ''
                return render_error(
                  request,
                  'You may not vote for more than %d option%s' %
                  (topic.vote_type.max_votes, plural))

            if topic.agenda.secret_ballot:
                receipts = Receipt.objects.filter(topic=topic,
                                                  voter=request.user)
                already_voted = receipts.count() > 0
            else:
                # While the ballot is open, a new vote replaces the old
                # one, in the transaction of the request.
                voter = request.user
                Vote.objects.filter(option__topic=topic,
                                    voter=voter).delete()
                already_voted = False

            if already_voted:
                return render_error(
                  request,
                  'You have already voted on this ballot.  If you wish to '
                  'change your vote, please contact the voting administrator '
                  'at ' + settings.EMAIL_VOTING_ADMIN)

        new_votes.append(Vote(option=option, voter=voter,
                              rank=ranks.get(option.id)))
    # One insert for all the options of the vote.
    Vote.objects.bulk_create(new_votes)

    if topic.agenda.secret_ballot:
        # We email the salt and the vote string to the voter, and store
        # the receipt key in the database.  This way they can prove that
        # they voted a particular way by sending us back those two values,
        # and repair or change a vote.
        vote_ids = ', '.join(option_params)
        salt = hashlib.sha1(str(random()).encode('ASCII')).hexdigest()[:5]
        key = hashlib.sha1((salt + vote_ids).encode('ASCII')).hexdigest()

        receipt = Receipt(voter=request.user,
                          topic=option.topic,
                          vote_key=key)
        receipt.save()

        # Log the data as a backup in case of mail sending/receiving problems.
        # Technically, this makes it not a secret ballot, but it takes some
        # work to interpret the log, and there's always been a human counting
        # the ballots before, so this allows for at least as much secrecy
        # as before.
        # Use unbuffered appends because we don't want concurrent writes to get
        # spliced due to buffering.
        path = os.path.join(settings.VOTING_DIR, 'vote_record_%d' % topic.id)
        voting_record = open(path, 'ab', 0)
        voting_record.write(('%d | %s | %s | %s\n' %
                            (request.user.id, salt, vote_ids, key)).encode('ASCII'))
        voting_record.close()

        vote_values = "\n".join([str(o) for o in options])
        send_mail(from_email=settings.EMAIL_VOTING_FROM,
                  recipient_list=[request.user.email],
                  subject="GCD secret ballot receipt",
                  message=EMAIL_RECEIPT % (topic, vote_values,
                                           settings.EMAIL_VOTING_ADMIN,
                                           salt, vote_ids),
                  fail_silently=(not settings.BETA))

    if topic.expected_voters().count() > 0 and len(topic.absent_voters()) == 0:
        _calculate_results([topic, ])

    return HttpResponseRedirect(urlresolvers.reverse('ballot',
                                kwargs={'id': option.topic.id}))


def agenda(request, id):
    agenda = get_object_or_404(Agenda, id=id)

    # The "open" field on the topic object is somewhat misleading.
    # It means that the topic has been approved for an active ballot.
    # Ballots that are complete still have open=True, and ballots that were
    # never approved (much less completed) still have open=False.  This
    # translates the conditions into what you would expect for open or closed
    # ballots.
    past_due = Q(deadline__lte=timezone.now())
    open = agenda.topics.exclude(past_due | Q(open=False))\
                        .filter(result_calculated=False)
    closed = agenda.topics.filter((past_due & Q(open=True)) |
                                  Q(result_calculated=True))

    pending_items = agenda.items.filter(state__isnull=True)
    open_items = agenda.items.filter(state=True)

    _calculate_results(closed.filter(result_calculated=False))

    pending_topics, voted_topics, forbidden_topics = _classify_topics(
      open.order_by('-deadline'), request.user)

    # result_counts = map(lambda t: (t.name, t.results().count()), closed)
    # raise Exception, result_counts
    return render(request, 'voting/agenda.html',
                  {'agenda': agenda,
                   'closed_topics': closed.order_by('-deadline'),
                   'pending_topics': pending_topics,
                   'voted_topics': voted_topics,
                   'forbidden_topics': forbidden_topics,
                   'open_items': open_items,
                   'pending_items': pending_items})
