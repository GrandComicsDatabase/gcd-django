# -*- coding: utf-8 -*-


from django.db import models

from .support_tables import _display_year


class GcdBase(models.Model):
    """
    Base class for base classes.  Ensures consistent interface.
    """
    class Meta:
        app_label = 'gcd'
        abstract = True

    created = models.DateTimeField(auto_now_add=True)
    modified = models.DateTimeField(auto_now=True, db_index=True)

    def deletable(self):
        return not (self.revisions.active_set().exists() or
                    self.has_dependents())

    def has_dependents(self):
        """
        Checks for objects that depend on this object in database terms.

        This should include checks for open revisions of child objects,
        but not for revisions of this object, which can already be
        easily checked and are automatically included in the deletable()
        implementation.
        """
        return False

    def pending_deletion(self):
        return bool(self.revisions.pending_deletions().exists())

    def approved_changesets(self):
        from apps.oi.models import Changeset
        revision_ids = self.revisions.values_list('changeset__id', flat=True)
        return Changeset.objects.filter(id__in=revision_ids, state=5)\
                                .order_by('-modified')

    # Indicates if the global stats are updated for this data object.
    _update_stats = False

    def stat_counts(self):
        """
        Returns all count values relevant to this data object.

        Includes a count for the data object itself.

        Objects that are not involved in statistics need not override
        this method.

        Non-comics publications must not return series and issue
        counts as they do not contribute those types of statistics.
        All other types of statistics are tracked in all cases.

        The return format must be a dictionary with keys that correspond
        to valid CountStats.name values, and values indicating the relevant
        numerical count for that name that this object (and its children)
        represent.
        """
        return {}

    def update_cached_counts(self, deltas, negate=False):
        """
        Updates the database fields that cache child object counts.

        Expects a deltas object in the form returned by stat_counts()
        methods, and also expected by CountStats.update_all_counts().

        Classes that do not maintain cached counts of child objects
        need not override this method.
        """
        pass


class GcdData(GcdBase):
    """
    Base class for all data objects in the gcd app.

    A data object is a type of object that can be edited using the
    Changeset/Revision workflow in the 'oi' app, and persists in
    the 'gcd' app table even after deletion.
    """
    class Meta:
        app_label = 'gcd'
        abstract = True

    deleted = models.BooleanField(default=False, db_index=True)

    def has_keywords(self):
        return self.keywords.exists()

    def display_keywords(self):
        return '; '.join([keyword.name for keyword in self.keywords.all()])

    def delete(self):
        self.deleted = True
        self.save()

    def display_year_first_published(self):
        """
        The first year for the page and the name of a feature, character,
        group, universe or story arc.
        """
        return _display_year(self.year_first_published,
                             self.year_first_published_uncertain)

    def object_markdown_name(self):
        return self.object_page_name()

    def object_page_name(self):
        return str(self)


class GcdLink(GcdBase):
    """
    Base class for link objects connection two data objects.

    These are edited with Revisions, but do not persist in the
    database upon deletion, and therefore need neither a "deleted"
    column nor an override of the delete() method.
    """
    class Meta:
        app_label = 'gcd'
        abstract = True


class TranslatedMixin:
    """
    Finds the translations of data objects in another language.

    A class using it sets translation_link, the stem of the two fields of
    its relation model ('character' for from_character and to_character),
    translation_type_id, the relation type of a translation, and
    official_names, the related name of its names, if it has names. The
    copy of a sequence to another language (StoryRevision.copied_revision,
    compare_stories_copy) reads the translations of all its items at once
    with translations_of and translated_names_of.
    """
    official_names = None

    @classmethod
    def _translation_links(cls, ids):
        """
        Return the translation relations of the objects with the ids, each
        as the ids of source and target, their languages and their deleted
        flags.
        """
        source = 'from_' + cls.translation_link
        target = 'to_' + cls.translation_link
        relations = cls._meta.get_field(
          'to_related_' + cls.translation_link).related_model
        return relations.objects.filter(
          models.Q(**{source + '_id__in': ids}) |
          models.Q(**{target + '_id__in': ids}),
          relation_type_id=cls.translation_type_id).values_list(
          source + '_id', target + '_id', source + '__language_id',
          target + '__language_id', source + '__deleted',
          target + '__deleted')

    @classmethod
    def _linked_in(cls, ids, language):
        """
        Return two dicts for the objects with the ids: from an id to the
        ids of its translations in the language or, if there are none, of
        the objects in the language it is translated from; and from an id
        to the ids of the objects it is translated from. Deleted objects
        are left out of both.
        """
        translations, sources_in_language, sources = {}, {}, {}
        for (source, target, source_language, target_language,
             source_deleted, target_deleted) in cls._translation_links(ids):
            if source in ids and target_language == language.id and \
               not target_deleted:
                translations.setdefault(source, set()).add(target)
            if target in ids and not source_deleted:
                sources.setdefault(target, set()).add(source)
                if source_language == language.id:
                    sources_in_language.setdefault(target, set()).add(source)
        for id, linked in sources_in_language.items():
            translations.setdefault(id, linked)
        return translations, sources

    @classmethod
    def _translation_ids(cls, ids, language):
        """
        Return a dict from the ids to the id of the one object in the
        language that translates each, for the ids that have one.

        The translations of an object and its sources in the language come
        first, then those of the object it is translated from, if it is
        translated from one only. None, or more than one, gives no entry.
        Two queries at most, whatever the number of ids.
        """
        ids = set(ids)
        if not ids:
            return {}
        found, sources = cls._linked_in(ids, language)
        source_of = {id: min(sources[id]) for id in ids - set(found)
                     if len(sources.get(id, ())) == 1}
        if source_of:
            found_for_source, _ = cls._linked_in(set(source_of.values()),
                                                 language)
            for id, source in source_of.items():
                if source in found_for_source:
                    found[id] = found_for_source[source]
        return {id: min(linked) for id, linked in found.items()
                if len(linked) == 1}

    @classmethod
    def translations_of(cls, ids, language):
        """
        Return a dict from the ids to the one object in the language that
        translates each (see _translation_ids), read in three queries at
        most.
        """
        translation_ids = cls._translation_ids(ids, language)
        objects = cls.objects.in_bulk(set(translation_ids.values()))
        return {id: objects[translation]
                for id, translation in translation_ids.items()}

    @classmethod
    def translated_names_of(cls, ids, language):
        """
        Return a dict from the ids to the official name of the one object
        in the language that translates each (see _translation_ids), read
        in three queries at most; the copies link the names.

        As official_name(), a translation with no official name raises
        DoesNotExist and one with two raises MultipleObjectsReturned, both
        of the names model.
        """
        translation_ids = cls._translation_ids(ids, language)
        if not translation_ids:
            return {}
        names = cls._meta.get_field(cls.official_names)
        official = {}
        for name in names.related_model.objects.filter(
          is_official_name=True, deleted=False,
          **{names.field.attname + '__in': set(translation_ids.values())}):
            official.setdefault(getattr(name, names.field.attname),
                                []).append(name)
        found = {}
        for id, translation in translation_ids.items():
            translation_names = official.get(translation, [])
            if not translation_names:
                raise names.related_model.DoesNotExist(
                  '%s %d has no official name' % (cls.__name__, translation))
            if len(translation_names) > 1:
                raise names.related_model.MultipleObjectsReturned(
                  '%s %d has %d official names' % (
                    cls.__name__, translation, len(translation_names)))
            found[id] = translation_names[0]
        return found

    def translation_in(self, language):
        """
        Return the one object in the language that translates this one, or
        None (see _translation_ids).
        """
        return self.translations_of([self.id], language).get(self.id)
