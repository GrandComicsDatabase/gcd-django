from asgiref.local import Local
from django.db import models
from django.utils.translation.trans_real import parse_accept_lang_header

# the scripts the browser languages of the visitor of the request use,
# set by apps.gcd.locale_query.LocaleQueryMiddleware (Script.activate_reader)
_reader = Local()


class CountryManager(models.Manager):
    def get_by_natural_key(self, code):
        return self.get(code=code)


class Country(models.Model):
    class Meta:
        ordering = ('name',)
        verbose_name_plural = 'Countries'

    objects = CountryManager()

    code = models.CharField(max_length=10, unique=True)
    name = models.CharField(max_length=255, db_index=True)

    def natural_key(self):
        """
        Note that this natural key is not technically guaranteed to be unique.
        However, it probably is and our use of the natural key concept is
        sufficiently limited that this is acceptable.
        """
        return (self.code,)

    def __str__(self):
        return self.name


class CurrencyManager(models.Manager):
    def get_by_natural_key(self, code):
        return self.get(code=code)


class Currency(models.Model):
    """Class representing currency for prices."""
    class Meta:
        ordering = ('name',)
        verbose_name_plural = 'Currencies'

    objects = CurrencyManager()

    code = models.CharField(blank=False, null=False, max_length=3,
                            unique=True)
    name = models.CharField(blank=False, null=False, max_length=100,
                            db_index=True)
    is_decimal = models.BooleanField(default=True)

    def natural_key(self):
        return (self.code,)

    def __str__(self):
        return str(self.code) + " - " + str(self.name)


class Date(models.Model):
    """Class representing dates for gcd with the ability to store partial
    information. Blank field means that it's not important. Question marks mean
    that this part of a date is not known.
    Objects of this class should be deleted together with objects pointing to
    them."""
    class Meta:
        ordering = ('year', 'month', 'day',)
        verbose_name_plural = 'Dates'

    year = models.CharField(blank=True, null=False,  max_length=4,
                            db_index=True)
    month = models.CharField(blank=True, null=False, max_length=2,
                             db_index=True)
    day = models.CharField(blank=True, null=False, max_length=2,
                           db_index=True)
    year_uncertain = models.BooleanField(default=False)
    month_uncertain = models.BooleanField(default=False)
    day_uncertain = models.BooleanField(default=False)

    def set(self, year=None, month=None, day=None, year_uncertain=False,
            month_uncertain=False, day_uncertain=False, empty=False):
        self.year = year
        self.month = month
        self.day = day
        self.year_uncertain = year_uncertain or (not year and not empty) \
                                             or (year is not None
                                                 and '?' in year)
        self.month_uncertain = month_uncertain or (not month and not empty) \
                                               or (month is not None and
                                                   '?' in month)
        self.day_uncertain = day_uncertain or (not day and not empty) \
                                           or (day is not None and '?' in day)

    def __str__(self):
        year = self.year or ''
        if self.year_uncertain and '?' not in year:
            year += '?'
        month = self.month or ''
        if self.month_uncertain and '?' not in month:
            month += '?'
        day = self.day or ''
        if self.day_uncertain and '?' not in day:
            day += '?'
        if day:
            return year+'-'+month+'-'+day
        elif month:
            return year+'-'+month
        elif year:
            return year
        else:
            return ''


class LanguageManager(models.Manager):
    def get_by_natural_key(self, code):
        return self.get(code=code)


class Language(models.Model):
    class Meta:
        ordering = ('name',)

    objects = LanguageManager()

    code = models.CharField(max_length=10, unique=True)
    name = models.CharField(max_length=255, db_index=True)
    native_name = models.CharField(max_length=255, blank=True)

    def natural_key(self):
        """
        Note that this natural key is not technically guaranteed to be unique.
        However, it probably is and our use of the natural key concept is
        sufficiently limited that this is acceptable.
        """
        return (self.code,)

    def get_native_name(self):
        if self.native_name:
            return self.native_name
        else:
            return self.name

    def __str__(self):
        return self.name


class Script(models.Model):
    """
    A writing system, by its ISO 15924 code. The class also knows the
    scripts the visitor of the request reads, from the languages of the
    browser (the Accept-Language header): credits on the pages show a
    creator's name in one of them beside a name in another script (the
    maintainer on PR #1293, issue #1240).
    """
    LATIN_PK = 37
    # the ids of the scripts of stddata/fixtures/script.yaml that browser
    # languages use, by ISO 15924 code
    PKS = {'Latn': 37, 'Cyrl': 14, 'Jpan': 31, 'Hang': 22, 'Hani': 23,
           'Hans': 25, 'Hant': 26, 'Grek': 18, 'Arab': 2, 'Hebr': 27,
           'Thai': 79}
    # the scripts a reader of a language reads, by language tag in lower
    # case; any other language is read in Latin script
    LANGUAGE_SCRIPTS = dict(
      [(language, ('Cyrl',)) for language in (
        'ba', 'be', 'bg', 'cv', 'kk', 'ky', 'mk', 'mn', 'ru', 'tg', 'tt',
        'uk')] +
      [(language, ('Hant', 'Hans', 'Hani')) for language in (
        'zh-tw', 'zh-hk', 'zh-mo', 'yue')] +
      [(language, ('Arab',)) for language in ('ar', 'fa', 'ps', 'ur')] +
      [(language, ('Hebr',)) for language in ('he', 'iw', 'yi')] +
      [('sr', ('Cyrl', 'Latn')),
       ('ja', ('Jpan', 'Hani')),
       ('ko', ('Hang', 'Hani')),
       ('zh', ('Hans', 'Hant', 'Hani')),
       ('el', ('Grek',)),
       ('th', ('Thai',))])

    class Meta:
        ordering = ('name',)

    code = models.CharField(max_length=4, unique=True)
    number = models.PositiveSmallIntegerField(unique=True)
    name = models.CharField(max_length=64)

    def __str__(self):
        return self.name

    @classmethod
    def _language_script_codes(cls, language):
        """
        Return the codes of the scripts a reader of the language tag (in
        lower case) reads. The table gives them, by language and region
        ('zh-tw') or by language alone ('zh-cn' as 'zh'). A script subtag
        after the language gives that script alone ('sr-latn'), or before
        the others of the language when this uses Han ('zh-hant-tw' as
        'zh-tw'); a script subtag the site does not know changes nothing.
        """
        codes = {code.lower(): code for code in cls.PKS}
        parts = language.split('-')
        table = cls.LANGUAGE_SCRIPTS.get(
          '-'.join(parts[:2]), cls.LANGUAGE_SCRIPTS.get(parts[0], ('Latn',)))
        script = codes.get(parts[1]) if len(parts) > 1 else None
        if script is None:
            return table
        if script in table and 'Hani' in table:
            return (script, *(code for code in table if code != script))
        return (script,)

    @classmethod
    def activate_reader(cls, accept_language):
        """
        Set the scripts the visitor of the request reads from the value of
        the Accept-Language header (None or '' when not sent): the scripts
        of its languages in their q order, without repeats, '*' and q=0
        left out; Latin when none is left. They are not marked as read.
        """
        script_pks = []
        for language, quality in parse_accept_lang_header(
                accept_language or ''):
            if language == '*' or quality <= 0:
                continue
            for code in cls._language_script_codes(language):
                if cls.PKS[code] not in script_pks:
                    script_pks.append(cls.PKS[code])
        _reader.script_pks = script_pks or [cls.LATIN_PK]
        _reader.read = False

    @classmethod
    def reader_script_pks(cls):
        """
        Return the ids of the scripts the visitor reads, first the script
        of the first language, and mark them as read: the response then
        depends on Accept-Language. Latin alone when none was set.
        """
        _reader.read = True
        return getattr(_reader, 'script_pks', [cls.LATIN_PK])

    @classmethod
    def reader_scripts_read(cls):
        """Return whether the scripts of the visitor were read."""
        return getattr(_reader, 'read', False)

    @classmethod
    def deactivate_reader(cls):
        """Clear the scripts of the visitor and their read mark."""
        for attribute in ('script_pks', 'read'):
            if hasattr(_reader, attribute):
                delattr(_reader, attribute)
