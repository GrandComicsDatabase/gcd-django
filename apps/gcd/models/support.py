# -*- coding: utf-8 -*-
from collections import namedtuple

from django.db import models

from apps.stddata.models import Language

GenreLists = namedtuple('GenreLists', ['codes', 'names'])

# what genre_lists returns, once it has read the tables
_genre_lists = None


class Genre(models.Model):
    """
    A genre that sequences and features can have. Their records keep the
    code as text, not a link to this table.
    """
    class Meta:
        app_label = 'gcd'
        db_table = 'gcd_genre'
        ordering = ['sort_code']

    # the text in the genre field of sequences and features, not to be
    # changed
    code = models.CharField(max_length=50, unique=True)
    sort_code = models.IntegerField(unique=True)
    description = models.TextField(blank=True)
    # the broad genre, which has no parent itself
    parent = models.ForeignKey('self', on_delete=models.PROTECT, null=True,
                               blank=True, related_name='children')

    def __str__(self):
        """Return the code."""
        return self.code


class GenreName(models.Model):
    """
    The name of a genre in a language, English included. A genre without
    a name in a language has no row.
    """
    class Meta:
        app_label = 'gcd'
        db_table = 'gcd_genre_name'
        unique_together = [('genre', 'language')]

    genre = models.ForeignKey(Genre, on_delete=models.CASCADE,
                              related_name='names')
    language = models.ForeignKey(Language, on_delete=models.PROTECT)
    name = models.CharField(max_length=255)

    def __str__(self):
        """Return the name."""
        return self.name


def genre_lists():
    """
    Return the codes of the genres in their order, and their names as
    {language code: {genre code: name}}; a language without names is
    absent.

    The tables are read once per process: after a change in them the site
    needs a restart to show it. Empty tables are read again.
    """
    global _genre_lists
    if _genre_lists is not None:
        return _genre_lists

    codes = list(Genre.objects.values_list('code', flat=True))
    names = {}
    for language, code, name in GenreName.objects.values_list(
      'language__code', 'genre__code', 'name'):
        names.setdefault(language, {})[code] = name
    lists = GenreLists(codes, names)
    if codes and names:
        _genre_lists = lists
    return lists
