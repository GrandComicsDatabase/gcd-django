# -*- coding: utf-8 -*-


from django.conf import settings
from django.db import models, transaction
from django.contrib.auth.models import User, Group
from django.core.mail import EmailMessage
from django.template.defaultfilters import pluralize
from django.template.loader import get_template
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from apps.stddata.models import Country, Language
from apps.gcd.models import StoryType

# TODO: Should not be importing from OI.  Reconsider app split.
from apps.oi import states

IMPS_FOR_APPROVAL = 3

# The comment on a change that an editor who is away gives up.
AWAY_NOTE = 'The editor is away. Another editor can take over.'
AWAY_MAIL = """
Hello from the %s!


  editor %s released %d change%s of yours with the comment:
"%s"

You can view the full change%s at:
%s

thanks,
-the %s team
%s
"""


class Indexer(models.Model):
    """
    Indexer table that was originally the main accounts table in the GCD DB.
    Now serves as the profile table in the Django-based implementation.
    """
    class Meta:
        ordering = ['user__last_name', 'user__first_name']
        permissions = (
            ('can_upload_cover', 'Can upload covers'),
            ('can_reserve', 'Can reserve a record for add, edit or delete'),
            ('can_approve', 'Can approve a change to a record'),
            ('can_cancel', 'Can cancel a pending change they did not open'),
            ('can_mentor', 'Can mentor new indexers'),
            ('can_vote', 'Can vote in GCD elections'),
            ('can_publish',
             'Can publish non-database content on the web site'),
            ('can_contact', 'Can see list of users who have opted-in'),
            ('on_board', 'Is on the Board of Directors'),
        )

    user = models.OneToOneField(User, on_delete=models.CASCADE)

    country = models.ForeignKey(Country, related_name='indexers',
                                on_delete=models.CASCADE)
    languages = models.ManyToManyField(Language, related_name='indexers',
                                       db_table='gcd_indexer_languages')
    interests = models.TextField(null=True, blank=True)
    opt_in_email = models.BooleanField(default=False, db_index=True)
    from_where = models.TextField(blank=True)
    seen_privacy_policy = models.BooleanField(default=False, db_index=True)

    max_reservations = models.IntegerField(default=1)
    max_ongoing = models.IntegerField(default=0)
    is_away = models.BooleanField(
      default=False,
      help_text=_('If checked, the changes under review with this editor go '
                  'to the general queue, and so do those submitted to the '
                  'editor later, except those of indexers who are being '
                  'mentored.'))

    mentor = models.ForeignKey(User, related_name='mentees', null=True,
                               on_delete=models.CASCADE, blank=True)
    is_new = models.BooleanField(default=False, db_index=True)
    is_banned = models.BooleanField(default=False, db_index=True)
    deceased = models.BooleanField(default=False, db_index=True)

    registration_key = models.CharField(max_length=40, null=True,
                                        db_index=True, editable=False)
    registration_expires = models.DateField(null=True, blank=True,
                                            db_index=True)

    imps = models.IntegerField(default=0)
    # display options
    issue_detail = models.IntegerField(default=1)
    no_show_sequences = models.ManyToManyField(
      StoryType, related_name='indexers',
      db_table='gcd_indexer_no_show_sequences')
    cover_letterer_creator_only = models.BooleanField(default=False)
    variant_threshold = models.IntegerField(default=6)
    reprint_threshold = models.IntegerField(default=5)
    # editing options
    notify_on_approve = models.BooleanField(db_index=True, default=True)
    collapse_compare_view = models.BooleanField(db_index=True, default=False)
    show_wiki_links = models.BooleanField(db_index=True, default=True)
    use_tabs = models.BooleanField(db_index=True, default=True)
    cache_size = models.IntegerField(default=3)
    items_per_page = models.IntegerField(default=-1)

    def can_reserve_another(self):
        from apps.oi.models import CTYPES

        if self.is_new:
            if (self.user.changesets.filter(state__in=states.ACTIVE)
               .exclude(change_type__in=[CTYPES['cover'],
                                         CTYPES['image']]).count() >=
               self.max_reservations):
                return False
        elif (self.user.changesets.filter(state=states.OPEN).count() >=
              self.max_reservations):
            return False
        return True

    def can_reserve_another_ongoing(self):
        return self.user.ongoing_reservations.count() < self.max_ongoing

    def calculate_imps(self):
        """
        Re-calculate indexing imps from scratch.
        Normally, we let the OI add imps as things are approved, but this
        is useful for migrations.
        As with the method on the Changeset object, does *NOT* save object.
        """
        imps = 0
        for c in self.user.changesets.filter(state=states.APPROVED):
            imps += c.total_imps()
        imps += (IMPS_FOR_APPROVAL *
                 self.user.approved_changesets.all(
                   state__in=(states.APPROVED, states.DISCARDED)).count())
        self.imps = imps

    def total_imps(self):
        """
        Add up all types of imps and return the full number.
        """
        total_imps = self.imps

        # For now just walk the grants table.  If this gets expensive, we'll
        # want to cache the grants in a column on the gcd_indexer table.
        # TODO: Look up how to do the sum in the database.
        for grant in self.imp_grant_set.all():
            total_imps += grant.imps
        return total_imps

    def assign_pending_changes(self, mentor):
        """
        Give mentor the pending changes of this indexer.  A change that
        someone else holds is theirs to finish, so it is skipped.  Each
        one is locked by its primary key: with a plan that merges two
        indexes MySQL waits in spite of SKIP LOCKED.  Returns the number
        of changes that mentor got.
        """
        changes = self.user.changesets
        assigned = 0
        for change_id in changes.filter(state=states.PENDING) \
                                .values_list('id', flat=True):
            change = changes.model.objects \
                            .select_for_update(skip_locked=True) \
                            .filter(id=change_id, state=states.PENDING) \
                            .first()
            if change:
                change.assign(approver=mentor, notes='')
                assigned += 1
        return assigned

    def is_mentored(self):
        """Whether this indexer is new and an editor is their mentor."""
        return self.is_new and self.mentor_id is not None

    def release_changes(self, changes):
        """
        Take these changes from this editor, who is away: a comment tells
        the next editor, one mail each indexer. The changes of an indexer
        who is being mentored stay, as other editors have no knowledge of
        what this editor and the indexer are working through. The mails
        leave once the changes are saved; one that fails goes to the log,
        and the others still leave.
        """
        from apps.oi.models import Changeset

        changes = [change for change in changes
                   if not change.indexer.indexer.is_mentored()]
        Changeset.release_all(changes, AWAY_NOTE)
        links = {}
        for change in changes:
            links.setdefault(change.indexer, []).append(
              settings.SITE_URL.rstrip('/') +
              reverse('compare', kwargs={'id': change.id}))
        for indexer, urls in links.items():
            count = len(urls)
            body = AWAY_MAIL % (
              settings.SITE_NAME, self, count, pluralize(count), AWAY_NOTE,
              pluralize(count), '\n'.join(urls), settings.SITE_NAME,
              settings.SITE_URL)

            def mail_indexer(indexer=indexer, body=body):
                """Tell this indexer about their changes."""
                indexer.email_user('GCD comment', body,
                                   settings.EMAIL_INDEXING)

            transaction.on_commit(mail_indexer, robust=True)

    def release_reviews(self):
        """
        Take the active changes of this editor from them, as they go away.
        To be called before the profile is written: a request that discards
        one of the changes holds it, and then adds points to this profile.
        Each change is locked by its primary key, in the order of the id,
        and then read again, as it may have been closed in the meantime.
        """
        reviews = self.user.approved_changeset
        ids = list(reviews.filter(state=states.REVIEWING)
                          .values_list('id', flat=True))
        self.release_changes([
          change for change in reviews.model.objects.select_for_update()
          .filter(id__in=ids).order_by('id')
          .prefetch_related('indexer__indexer')
          if change.approver_id == self.user_id
          and change.state == states.REVIEWING])

    def add_imps(self, value):
        old_imps = self.imps
        self.imps = models.F('imps') + value
        self.save(update_fields=['imps'])
        # Read the sum back: a later save of this instance would otherwise
        # add value again.
        self.refresh_from_db(fields=['imps'])
        if (old_imps < settings.MEMBERSHIP_IMPS and
           Indexer.objects.get(pk=self.pk).imps >= settings.MEMBERSHIP_IMPS):
            self.user.groups.add(Group.objects.get(name='member'))
            self.send_member_email()

    def send_member_email(self):
        email = EmailMessage(from_email=settings.EMAIL_CHAIRMAN,
                             to=[self.user.email],
                             subject='GCD full member',
                             body=get_template('indexer/new_member_mail.html')
                             .render({'site_name': settings.SITE_NAME,
                                      'chairman': settings.CHAIRMAN}
                                     ),
                             cc=[settings.EMAIL_CHAIRMAN])
        email.send(fail_silently=(not settings.BETA))

    def get_absolute_url(self):
        return self.user.get_absolute_url()

    def __str__(self):
        if self.user.first_name and self.user.last_name:
            full_name = '%s %s' % (self.user.first_name, self.user.last_name)
        elif self.user.first_name:
            full_name = self.user.first_name
        else:
            full_name = self.user.last_name
        if self.deceased:
            full_name = full_name + ' (R.I.P.)'

        return full_name


class ImpGrant(models.Model):
    class Meta:
        db_table = 'indexer_imp_grant'

    indexer = models.ForeignKey(Indexer, on_delete=models.CASCADE,
                                related_name='imp_grant_set')
    imps = models.IntegerField()
    grant_type = models.CharField(max_length=50)
    notes = models.TextField()


class Error(models.Model):
    """
    Store errors from gcd database.
    """
    class Admin:
        pass

    error_key = models.CharField(primary_key=True, max_length=40,
                                 editable=False)
    error_text = models.TextField(null=True, blank=True)

    is_safe = models.BooleanField(default=False)

    def __str__(self):
        return self.error_text
