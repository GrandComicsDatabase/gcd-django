from datetime import timedelta

from django.conf import settings
import django.urls as urlresolvers
from django.shortcuts import render
from django.contrib.auth.decorators import permission_required
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from apps.oi import states
from apps.oi.models import Changeset, CTYPES

SCRIPT_DEBUG = False


def issue_untouched(c, clearing_date):
    modified = issue_revision_modified(c)
    if modified > timezone.now() - timedelta(weeks=1):
        # at max three weeks extensions
        if c.created > timezone.now() - timedelta(weeks=clearing_date + 3):
            return False
    return True


def issue_revision_modified(changeset):
    # was there an edit to the issue changeset in the last week
    modified = changeset.issuerevisions.latest('modified').modified
    if changeset.storyrevisions.exists():
        modified_story = changeset.storyrevisions.latest('modified')
        if modified < modified_story.modified:
            modified = modified_story.modified
    return modified


def ongoing_reservation_line(changeset):
    """
    The line for the coordinators when this issue change comes from the
    ongoing reservation of its indexer, else None.  That reservation
    reserves a new issue right after its addition, so the issue then has
    two revisions: the addition and this change.
    """
    if changeset.change_type != CTYPES['issue']:
        return None
    issue = changeset.issuerevisions.earliest('created').issue
    reservation = issue.series.get_ongoing_reservation()
    if reservation is None or \
       reservation.indexer_id != changeset.indexer_id or \
       issue.revisions.count() > 2:
        return None
    return format_html(
      '<a href="{}{}">Change: {}</a> Indexer: {} Series: '
      '<a href="{}{}">{}</a>', settings.SITE_URL,
      urlresolvers.reverse('compare', kwargs={'id': changeset.id}),
      changeset, changeset.indexer.indexer, settings.SITE_URL,
      issue.series.get_absolute_url(), issue.series)


@permission_required('oi.change_ongoingreservation')
def clear_reservations_three_weeks(request=None):
    clearing_date = timezone.now() - \
                    timedelta(weeks=settings.RESERVE_ISSUE_WEEKS)
    final_clearing_date = timezone.now() - \
                          timedelta(weeks=settings.RESERVE_ISSUE_INITIAL_WEEKS)
    changes = Changeset.objects.filter(created__lt=clearing_date,
                                       state=states.OPEN)
    changes_issue = changes.filter(change_type__in=[CTYPES['issue'],
                                                    CTYPES['two_issues'],
                                                    CTYPES['variant_add']])
    changes_overdue = list(changes.exclude(change_type__in=
                                           [CTYPES['issue'],
                                            CTYPES['two_issues'],
                                            CTYPES['variant_add']]))
    for c in changes_issue:
        # issue edits with more than two existing revisions cannot be
        # changes due to ongoing reservations (which have more time)
        # Revision 0:  Initial add of the issue
        # Revision 1:  Potentially an automatic edit due to ongoing reservation
        # Revision 2:  Definitely not the result of an ongoing reservation.
        if c.issuerevisions.earliest('created').issue.revisions.count() > 2:
            if issue_untouched(c, settings.RESERVE_ISSUE_WEEKS):
                changes_overdue.append(c)
        elif c.created <= final_clearing_date and \
          issue_untouched(c, settings.RESERVE_ISSUE_INITIAL_WEEKS):
            changes_overdue.append(c)
    return clear_reservations(request, changes_overdue)


@permission_required('oi.change_ongoingreservation')
def clear_reservations_one_week(request=None):
    clearing_date = timezone.now() - \
                    timedelta(days=settings.RESERVE_NON_ISSUE_DAYS)
    changes = Changeset.objects.filter(created__lt=clearing_date,
      state=states.OPEN).filter(change_type__in=[CTYPES['publisher'],
                                                 CTYPES['brand'],
                                                 CTYPES['indicia_publisher'],
                                                 CTYPES['series']])
    return clear_reservations(request, changes)


@permission_required('oi.change_ongoingreservation')
def clear_reservations(request=None, changes=None):
    """
    Submit each of these old changes that changes data and discard the
    others.  When the edit form refuses the saved data of a change, its
    messages go into the automatic comment and onto this page, so that
    the approver decides on it.
    """
    # imported here, as apps.oi.views imports this module through
    # apps.oi.templatetags.editing
    from apps.oi.views import validate_changeset_revisions
    # Lock all the changes before the loop writes anything, in the order of
    # the id, as Indexer.release_reviews does: a comment or an approver that
    # the loop writes locks the row of that user, and an editor who ticks
    # the away box writes this row while holding the changes under review.
    changes = Changeset.objects.select_for_update().filter(
      id__in=[change.id for change in changes]).order_by('id')
    submitted_list = []
    discarded_list = []
    ongoing_list = []
    for changeset in changes:
        # Leave alone a change submitted or discarded in the meantime.
        if changeset.state != states.OPEN:
            continue
        ongoing_line = ongoing_reservation_line(changeset)
        if ongoing_line:
            ongoing_list.append(ongoing_line)
        changed = False
        if changeset.inline():
            revision = changeset.inline_revision()
        elif changeset.issuerevisions.count() > 0:
            revision = changeset.issuerevisions.all()[0]
        else:
            raise NotImplementedError

        # old (forgotten) cover uploads stay unchanged and get discarded
        if changeset.change_type != CTYPES['cover']:
            revision.compare_changes()
            if revision.is_changed:
                changed = True

        if not changed and changeset.storyrevisions.count():
            for story in changeset.storyrevisions.all():
                story.compare_changes()
                if story.is_changed:
                    changed = True

        info_text = 'Created: %s <a href="%s%s">Change: %s</a> Indexer: %s' % \
          (str(changeset.created), settings.SITE_URL,
           urlresolvers.reverse('compare', kwargs={'id': changeset.id}),
           str(changeset),
           str(changeset.indexer.indexer))
        if changed:
            notes = ('This is an automatic submit for an old reservation. If '
                     'the change contains useful information but needs '
                     'correction please reserve and edit after approval.')
            invalid = validate_changeset_revisions(changeset, request)
            if invalid:
                # Its indexer is not here to correct it, as the submit view
                # would ask: the approver gets the reasons instead.
                reasons = '; '.join('%s: %s' % (revision, ' '.join(messages))
                                    for revision, messages in invalid)
                notes += '\nThe saved data does not pass the edit form: ' + \
                    reasons
                info_text = format_html('{} The saved data does not pass the '
                                        'edit form: {}', mark_safe(info_text),
                                        reasons)
            if not SCRIPT_DEBUG:
                changeset.submit(notes=notes)
            submitted_list.append(mark_safe(info_text))
        else:
            if not SCRIPT_DEBUG:
                changeset.discard(changeset.indexer, notes='This is an '
                                  'automatic discard of an unchanged edit '
                                  'which was reserved for 9 weeks')
            discarded_list.append(mark_safe(info_text))
    return render(request, 'oi/edit/clear_reservations.html',
                  {'submitted_list': submitted_list,
                   'discarded_list': discarded_list,
                   'ongoing_list': ongoing_list})
