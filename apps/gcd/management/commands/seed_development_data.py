"""Create the small, deterministic dataset used for local development."""

import base64

from django.contrib.auth.models import Group as AuthGroup, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.core.management import BaseCommand, CommandError, call_command
from django.db import transaction
from django.db.models import Q

from apps.gcd.models import (
    CREDIT_TYPES,
    Character,
    CharacterNameDetail,
    CharacterRole,
    Cover,
    Creator,
    CreatorNameDetail,
    CreditType,
    Feature,
    FeatureNameDetail,
    FeatureType,
    Group,
    GroupNameDetail,
    Image,
    ImageType,
    Issue,
    Publisher,
    Reprint,
    Series,
    Story,
    StoryCharacter,
    StoryCredit,
    StoryGroup,
    StoryType,
    Universe,
)
from apps.indexer.models import Indexer
from apps.mycomics.models import Collection, Collector
from apps.oi import states
from apps.oi.models import (
    CTYPES,
    Changeset,
    ChangesetComment,
    CharacterNameDetailRevision,
    CharacterRevision,
    CreatorNameDetailRevision,
    CreatorRevision,
    FeatureNameDetailRevision,
    FeatureRevision,
    GroupNameDetailRevision,
    GroupRevision,
    IssueRevision,
    PublisherRevision,
    ReprintRevision,
    SeriesRevision,
    StoryCharacterRevision,
    StoryCreditRevision,
    StoryGroupRevision,
    StoryRevision,
    UniverseRevision,
)
from apps.stddata.models import Country, Date, Language, Script
from apps.stats.models import CountStats


SAMPLE_PREFIX = '[GCD DEV]'
SAMPLE_USERS = {1: 'admin', 2: 'editor', 3: 'dexter_1234', 4: 'anon'}
SAMPLE_GROUPS = {
    1: 'editor', 2: 'indexer', 3: 'admin', 4: 'member', 5: 'board',
}
SAMPLE_MEMBERSHIPS = {
    1: (1, 3), 2: (2, 2), 3: (2, 1),
    4: (2, 4), 5: (3, 2), 6: (4, 2),
}
SAMPLE_GROUP_PERMISSIONS = {
    1: (2, ('can_reserve', 'indexer', 'indexer')),
    2: (2, ('can_upload_cover', 'indexer', 'indexer')),
    3: (2, ('can_upload_cover', 'gcd', 'cover')),
    4: (1, ('can_approve', 'indexer', 'indexer')),
    5: (1, ('can_mentor', 'indexer', 'indexer')),
    6: (4, ('can_vote', 'indexer', 'indexer')),
    7: (5, ('on_board', 'indexer', 'indexer')),
    8: (3, ('change_user', 'auth', 'user')),
    9: (3, ('change_indexer', 'indexer', 'indexer')),
}
SAMPLE_PROFILE_OWNERS = {user_id: user_id for user_id in SAMPLE_USERS}
SAMPLE_COLLECTION_OWNERS = {
    collection_id: user_id
    for user_id in SAMPLE_USERS
    for collection_id in (user_id, user_id + 100)
}
SAMPLE_RELATED_ROWS = (
    (Indexer, 'user', SAMPLE_PROFILE_OWNERS),
    (Collector, 'user', SAMPLE_PROFILE_OWNERS),
    (Collection, 'collector', SAMPLE_COLLECTION_OWNERS),
)
SAMPLE_COMMENT = (
    '[GCD DEV] Seeded sample change history for local development. ✅'
)
SAMPLE_PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk'
    'YAAAAAYAAjCB0C8AAAAASUVORK5CYII='
)


class Command(BaseCommand):
    """Load local accounts, sample catalog data, and edit-workflow state."""

    help = (
        'Load deterministic development accounts, sample catalog data, and '
        'global catalog statistics.'
    )

    def handle(self, *args, **options):
        """Seed data safely on a new database or refresh it on an existing one."""
        with transaction.atomic():
            self._validate_sample_accounts()
            self._validate_sample_related_rows()
            self._validate_sample_groups()
            call_command('loaddata', 'users', verbosity=options['verbosity'])
            self._seed_catalog()
            self._seed_change_history()
            CountStats.objects.init_stats()

        self.stdout.write(
            self.style.SUCCESS(
                'Development accounts, sample catalog data, and statistics are ready.'
            )
        )

    def _validate_sample_accounts(self):
        """Refuse conflicting fixture identities before changing accounts."""
        accounts = User.objects.select_for_update().filter(
            Q(pk__in=SAMPLE_USERS) | Q(username__in=SAMPLE_USERS.values()),
        )
        for account in accounts:
            if SAMPLE_USERS.get(account.pk) != account.username:
                raise CommandError(
                    'Refusing to overwrite existing accounts: sample user IDs '
                    'or usernames conflict. Use a separate empty development '
                    'database; no fixture data was changed.'
                )

    def _validate_sample_related_rows(self):
        """Preserve related rows that do not match the fixture's ownership."""
        for model, owner_field, expected in SAMPLE_RELATED_ROWS:
            owner_id = f'{owner_field}_id'
            candidates = Q(pk__in=expected)
            # One-to-one owners must also be free at the fixture's target ID.
            # Collections are many-to-one: extra collections must stay valid.
            if model._meta.get_field(owner_field).unique:
                candidates |= Q(**{f'{owner_id}__in': expected.values()})
            rows = model.objects.select_for_update().filter(candidates)
            for pk, actual_owner in rows.values_list('pk', owner_id):
                if expected.get(pk) != actual_owner:
                    raise CommandError(
                        'Refusing to overwrite existing account data: '
                        'reserved sample relationships conflict in '
                        f'{model._meta.label}. '
                        'Use a separate empty development database; '
                        'no fixture data was changed.'
                    )

    def _validate_sample_groups(self):
        """Check group identities and both fixed-ID association tables."""
        groups = AuthGroup.objects.select_for_update().filter(
            Q(pk__in=SAMPLE_GROUPS) | Q(name__in=SAMPLE_GROUPS.values()),
        )
        for group in groups:
            if SAMPLE_GROUPS.get(group.pk) != group.name:
                raise CommandError(
                    'Refusing to overwrite existing groups: sample group IDs '
                    'or names conflict. Use a separate empty development '
                    'database; no fixture data was changed.'
                )

        self._validate_sample_associations(
            User.groups.through, ('user_id', 'group_id'), SAMPLE_MEMBERSHIPS,
        )
        # Permission IDs vary between databases; resolve fixture natural keys.
        permissions = {
            pk: (group_id,
                 Permission.objects.get_by_natural_key(*permission_key).pk)
            for pk, (group_id, permission_key)
            in SAMPLE_GROUP_PERMISSIONS.items()
        }
        self._validate_sample_associations(
            AuthGroup.permissions.through, ('group_id', 'permission_id'),
            permissions,
        )

    def _validate_sample_associations(self, model, fields, expected):
        """Reject reassigned rows and conflicting pairs before loading."""
        candidates = Q(pk__in=expected)
        for values in expected.values():
            candidates |= Q(**dict(zip(fields, values)))
        rows = model.objects.select_for_update().filter(candidates)
        for pk, *values in rows.values_list('pk', *fields):
            if expected.get(pk) != tuple(values):
                raise CommandError(
                    'Refusing to overwrite existing group associations: '
                    'reserved sample relationships conflict in '
                    f'{model._meta.label}. '
                    'Use a separate empty development database; '
                    'no fixture data was changed.'
                )

    def _seed_catalog(self):
        """Create a compact, relationship-rich catalog sample idempotently."""
        country = Country.objects.filter(code='us').first() or Country.objects.first()
        language = (Language.objects.filter(code='en').first()
                    or Language.objects.first())
        if country is None or language is None:
            raise RuntimeError('Country and language reference data are required.')

        publisher, _ = Publisher.objects.get_or_create(
            name=f'{SAMPLE_PREFIX} Example Comics',
            defaults={'notes': 'Deterministic publisher for local development.',
                      'sort_name': f'{SAMPLE_PREFIX} Example Comics',
                      'country': country},
        )
        series, _ = Series.objects.get_or_create(
            publisher=publisher,
            name=f'{SAMPLE_PREFIX} Adventures',
            defaults={
                'sort_name': f'{SAMPLE_PREFIX} Adventures',
                'notes': 'Deterministic series for local development.',
                'year_began': 2024,
                'publication_dates': '2024-present',
                'tracking_notes': '',
                'country': country,
                'language': language,
                'is_comics_publication': True,
                'is_current': True,
            },
        )
        issue, _ = Issue.objects.get_or_create(
            series=series,
            sort_code=1,
            defaults={
                'number': '1',
                'title': f'{SAMPLE_PREFIX} First Flight',
                'volume': '1',
                'isbn': '',
                'valid_isbn': '',
                'variant_name': '',
                'barcode': '',
                'publication_date': '2024',
                'key_date': '2024-01-01',
                'on_sale_date': '2024-01-01',
                'indicia_frequency': 'monthly',
                'price': '$3.99',
                'editing': '',
                'notes': 'Deterministic issue for local development.',
                'indicia_printer_sourced_by': '',
                'is_indexed': 10,
            },
        )
        variant, _ = Issue.objects.get_or_create(
            series=series,
            sort_code=2,
            defaults={
                'number': '1',
                'title': f'{SAMPLE_PREFIX} First Flight',
                'volume': '1',
                'isbn': '',
                'valid_isbn': '',
                'variant_name': 'Direct Market Variant',
                'barcode': '',
                'publication_date': '2024',
                'key_date': '2024-01-01',
                'on_sale_date': '2024-01-01',
                'indicia_frequency': 'monthly',
                'price': '$3.99',
                'editing': '',
                'notes': 'Deterministic variant for local development.',
                'indicia_printer_sourced_by': '',
                'is_indexed': 10,
                'variant_of': issue,
                'variant_cover_status': 3,
            },
        )

        feature_type, _ = FeatureType.objects.get_or_create(name='story')
        feature, _ = Feature.objects.get_or_create(
            name=f'{SAMPLE_PREFIX} Feature',
            language=language,
            defaults={
                'sort_name': f'{SAMPLE_PREFIX} Feature',
                'genre': 'superhero',
                'feature_type': feature_type,
                'description': 'Deterministic feature for local development.',
                'notes': '',
            },
        )
        feature_name, _ = FeatureNameDetail.objects.get_or_create(
            feature=feature,
            name=f'{SAMPLE_PREFIX} Feature',
            defaults={'is_official_name': True},
        )
        story_type, _ = StoryType.objects.get_or_create(
            name='cartoon', defaults={'sort_code': 7}
        )
        story, story_created = Story.objects.get_or_create(
            issue=issue,
            sequence_number=0,
            defaults={
                'title': f'{SAMPLE_PREFIX} First Flight Story',
                'feature': feature.name,
                'type': story_type,
                'script': '',
                'pencils': '',
                'inks': '',
                'colors': '',
                'letters': '',
                'editing': '',
                'job_number': '',
                'genre': '',
                'characters': '',
                'synopsis': 'Deterministic story for local development.',
                'reprint_notes': '',
                'notes': '',
            },
        )
        if not story_created and (story.type_id != story_type.id or
                                  story.title != f'{SAMPLE_PREFIX} First Flight Story'):
            story.type = story_type
            story.title = f'{SAMPLE_PREFIX} First Flight Story'
            story.save(update_fields=['type', 'title'])
        story.feature_object.add(feature)
        story.feature_name.add(feature_name)

        creator, _ = Creator.objects.get_or_create(
            gcd_official_name=f'{SAMPLE_PREFIX} Alex Example',
            defaults={
                'bio': 'Deterministic creator for local development.',
                'notes': '',
                'sort_name': f'{SAMPLE_PREFIX} Alex Example',
                'birth_province': '',
                'birth_city': '',
                'death_province': '',
                'death_city': '',
                'whos_who': '',
            },
        )
        # A creator saved through the site always has birth and death dates,
        # even empty ones, and the code reads them without a check.
        if creator.birth_date is None or creator.death_date is None:
            creator.birth_date = creator.birth_date or Date.objects.create()
            creator.death_date = creator.death_date or Date.objects.create()
            creator.save(update_fields=['birth_date', 'death_date'])
        # As on the site its whos_who is empty: a revision cannot store NULL.
        if creator.whos_who is None:
            creator.whos_who = ''
            creator.save(update_fields=['whos_who'])
        script = Script.objects.filter(number=37).first()
        if script is None:
            script = Script.objects.filter(code='latn').first()
        if script is None:
            # Creator names default to Latin by its id on the site.
            script = Script.objects.create(pk=Script.LATIN_PK, number=37,
                                           code='latn', name='Latin')
        creator_name, _ = CreatorNameDetail.objects.get_or_create(
            creator=creator,
            name=f'{SAMPLE_PREFIX} Alex Example',
            defaults={'is_official_name': True, 'in_script': script},
        )
        # By its id: the pages find script by CREDIT_TYPES, and migration
        # 0079 already put a type into the empty table.
        credit_type, _ = CreditType.objects.get_or_create(
            name='script',
            defaults={'id': CREDIT_TYPES['script'], 'sort_code': 1},
        )
        StoryCredit.objects.get_or_create(
            story=story,
            creator=creator_name,
            credit_type=credit_type,
            defaults={
                'signed_as': '',
                'credited_as': creator_name.name,
                'sourced_by': '',
                'credit_name': '',
                'is_credited': True,
            },
        )

        universe, _ = Universe.objects.get_or_create(
            multiverse=f'{SAMPLE_PREFIX} Multiverse',
            name=f'{SAMPLE_PREFIX} Main Universe',
            designation='Earth-DEV',
            defaults={
                'description': 'Deterministic universe for local development.',
                'notes': '',
                'year_first_published': 2024,
            },
        )
        character, _ = Character.objects.get_or_create(
            name=f'{SAMPLE_PREFIX} Captain Example',
            defaults={
                'sort_name': f'{SAMPLE_PREFIX} Captain Example',
                'disambiguation': 'development sample',
                'universe': universe,
                'language': language,
                'description': 'Deterministic character for local development.',
                'notes': '',
            },
        )
        character_name, _ = CharacterNameDetail.objects.get_or_create(
            character=character,
            name=f'{SAMPLE_PREFIX} Captain Example',
            defaults={'is_official_name': True},
        )
        group, _ = Group.objects.get_or_create(
            name=f'{SAMPLE_PREFIX} Example League',
            defaults={
                'sort_name': f'{SAMPLE_PREFIX} Example League',
                'disambiguation': 'development sample',
                'universe': universe,
                'language': language,
                'description': 'Deterministic group for local development.',
                'notes': '',
            },
        )
        group_name, _ = GroupNameDetail.objects.get_or_create(
            group=group,
            name=f'{SAMPLE_PREFIX} Example League',
            defaults={'is_official_name': True},
        )
        role, _ = CharacterRole.objects.get_or_create(
            name='featured', defaults={'sort_code': 3}
        )
        appearance, _ = StoryCharacter.objects.get_or_create(
            story=story,
            character=character_name,
            defaults={
                'universe': universe,
                'group_universe': universe,
                'role': role,
                'notes': '',
            },
        )
        if appearance.group_universe_id != universe.id:
            appearance.group_universe = universe
            appearance.save(update_fields=['group_universe'])
        appearance.group.add(group)
        appearance.group_name.add(group_name)
        StoryGroup.objects.get_or_create(
            story=story,
            group_name=group_name,
            universe=universe,
            defaults={'notes': ''},
        )
        story.universe.add(universe)
        Reprint.objects.get_or_create(
            origin=story,
            target=None,
            origin_issue=issue,
            target_issue=variant,
            defaults={'notes': 'Deterministic issue reprint for local development.'},
        )

        image_type, _ = ImageType.objects.get_or_create(
            name=f'{SAMPLE_PREFIX} Cover Image',
            defaults={
                'description': 'Deterministic cover image for local development.'
            },
        )
        issue_content_type = ContentType.objects.get_for_model(Issue)
        for covered_issue in (issue, variant):
            Cover.objects.get_or_create(issue=covered_issue)
            image, _ = Image.objects.get_or_create(
                content_type=issue_content_type,
                object_id=covered_issue.id,
                type=image_type,
            )
            if not image.image_file:
                image.image_file.save(
                    f'gcd-dev-cover-{covered_issue.sort_code}.png',
                    ContentFile(SAMPLE_PNG),
                    save=True,
                )

        series.set_first_last_issues()
        series.issue_count = series.active_issues().count()
        series.save(update_fields=['issue_count'])
        publisher.issue_count = Issue.objects.filter(series__publisher=publisher,
                                                      deleted=False).count()
        publisher.series_count = publisher.active_series().count()
        publisher.save(update_fields=['issue_count', 'series_count'])

    def _seed_change_history(self):
        """Create the approved changes of the sample objects."""
        admin = User.objects.get(username='admin')
        comment = ChangesetComment.objects.filter(
            text=SAMPLE_COMMENT
        ).select_related('changeset').first()
        if comment:
            changeset = comment.changeset
            if changeset.approver_id is None:
                changeset.approver = admin
                changeset.save(update_fields=['approver'])
        else:
            changeset = Changeset.objects.create(
                state=states.APPROVED,
                indexer=admin,
                approver=admin,
                change_type=CTYPES['series'],
            )
            ChangesetComment.objects.create(
                commenter=admin,
                changeset=changeset,
                text=SAMPLE_COMMENT,
                old_state=states.PENDING,
                new_state=states.APPROVED,
            )

        series = Series.objects.get(name=f'{SAMPLE_PREFIX} Adventures')
        if not changeset.seriesrevisions.filter(series=series).exists():
            self._approved_revision(SeriesRevision, series, changeset)
        for issue in series.active_issues():
            self._seed_issue_history(issue, admin)
        self._seed_object_history(series, admin)

    def _seed_issue_history(self, issue, admin):
        """Give an issue the approved revisions of an issue saved on the site.

        Editing an issue starts from the latest approved revision of the
        issue and of each of its sequences, credits, characters and groups.
        """
        changeset = self._approved_changeset(issue, admin)
        if changeset is None:
            return
        self._approved_revision(IssueRevision, issue, changeset)
        for story in issue.active_stories():
            story_revision = self._approved_revision(StoryRevision, story,
                                                     changeset)
            for revision_class, links in (
                    (StoryCreditRevision, story.active_credits),
                    (StoryCharacterRevision, story.active_characters),
                    (StoryGroupRevision, story.active_groups)):
                for link in links:
                    self._approved_revision(revision_class, link, changeset,
                                            story_revision=story_revision)

    def _seed_object_history(self, series, admin):
        """Give the other sample objects the approved revisions of objects
        saved on the site, with those of the names that editing reserves.
        """
        sample = Q(name__startswith=SAMPLE_PREFIX)
        for revision_class, name_class, data_objects in (
                (PublisherRevision, None, [series.publisher]),
                (CreatorRevision, CreatorNameDetailRevision,
                 Creator.objects.filter(
                     gcd_official_name__startswith=SAMPLE_PREFIX)),
                (FeatureRevision, FeatureNameDetailRevision,
                 Feature.objects.filter(sample)),
                (UniverseRevision, None, Universe.objects.filter(sample)),
                (CharacterRevision, CharacterNameDetailRevision,
                 Character.objects.filter(sample)),
                (GroupRevision, GroupNameDetailRevision,
                 Group.objects.filter(sample))):
            for data_object in data_objects:
                changeset = self._approved_changeset(data_object, admin)
                if changeset is None:
                    continue
                revision = self._approved_revision(revision_class,
                                                   data_object, changeset)
                if name_class is None:
                    continue
                link = {f'{revision.source_name}_revision': revision}
                for name in data_object.active_names():
                    name_revision = self._approved_revision(
                        name_class, name, changeset)
                    name_revision.save_added_revision(changeset, **link)
        for reprint in Reprint.objects.filter(
                origin_issue__in=series.active_issues()):
            if reprint.revisions.filter(
                    changeset__state=states.APPROVED).exists():
                continue
            # The site saves a reprint link in the change of an issue.
            issue_revision = reprint.origin_issue.revisions.filter(
                changeset__state=states.APPROVED).first()
            self._approved_revision(ReprintRevision, reprint,
                                    issue_revision.changeset)

    def _approved_changeset(self, data_object, admin):
        """Return a new approved changeset of the type of data_object.

        Return None if data_object already has an approved revision.
        """
        if data_object.revisions.filter(
                changeset__state=states.APPROVED).exists():
            return None
        return Changeset.objects.create(
            state=states.APPROVED,
            indexer=admin,
            approver=admin,
            change_type=CTYPES[data_object._meta.model_name],
        )

    def _approved_revision(self, revision_class, data_object, changeset,
                           **kwargs):
        """Save a committed revision of a seeded object in changeset."""
        revision = revision_class.clone(data_object, changeset, fork=True,
                                        **kwargs)
        revision.source = data_object
        revision.committed = True
        revision.created = data_object.modified
        revision.save()
        return revision
