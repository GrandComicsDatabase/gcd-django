# -*- coding: utf-8 -*-
# Django settings for gcd project.
import datetime
from os.path import abspath, dirname, join
from os import environ # helps determine MEDIA_URL.

"""
This is the main settings file.  It should not be changed unless the change
is meant to apply to all installations, development and production, of the project.
In order to make local changes for your particular environment, create
a file called "settings_local.py" in the same directory.  You can override
the contents of any variable.  Go through the comments in this file to see
which variables you can or must override.
"""

#################################################################################
# Standard Django settings
#################################################################################

# disable on production!
DEBUG          = True

ALLOWED_HOSTS = [
    '.comics.org',
    '.comics.org.',  # Allow FQDN and subdomains.  Can be dropped in 1.7
]

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [
            # insert your TEMPLATE_DIRS here
            abspath(join(dirname(__file__), 'templates')),
            abspath(join(dirname(__file__), 'apps', 'indexer', 'templates')),
            abspath(join(dirname(__file__), 'apps', 'select', 'templates')),
            abspath(join(dirname(__file__), 'apps', 'stats', 'templates')),
            abspath(join(dirname(__file__), 'apps', 'voting', 'templates')),
        ],
        'OPTIONS': {
            'context_processors': [
                # Insert your TEMPLATE_CONTEXT_PROCESSORS here
                'django.contrib.auth.context_processors.auth',
                'django.template.context_processors.debug',
                'django.template.context_processors.i18n',
                'django.template.context_processors.media',
                'django.template.context_processors.request',
                'django.template.context_processors.static',
                'django.contrib.messages.context_processors.messages',
                'apps.gcd.context_processors.gcd',
            ],
            'loaders': [
                # The templates edited with templatesadmin are read from
                # disk on each use, so that an edit shows at once.
                'apps.gcd.template_loaders.ManagedContentLoader',
                # The others are compiled once and kept between requests.
                ('django.template.loaders.cached.Loader', [
                    # insert your TEMPLATE_LOADERS here
                    'django.template.loaders.filesystem.Loader',
                    'django.template.loaders.app_directories.Loader',
                ]),
            ],
            # No 'debug' here: Django takes it from DEBUG as it is after
            # settings_local.
        },
    },
]

# We have old SHA1 passwords stored, but last logins are from 2018.
# If a user with such a password logs in after all these years, not sure if
# PBKDF2SHA1PasswordHasher can validate that correctly, or if it fails.
PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.PBKDF2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher',
    'django.contrib.auth.hashers.Argon2PasswordHasher',
    'django.contrib.auth.hashers.BCryptSHA256PasswordHasher',
    'django.contrib.auth.hashers.BCryptPasswordHasher',
]

# absolute path to the directory that holds media.
# URL that handles the media served from MEDIA_ROOT.
MEDIA_ROOT = abspath(join(dirname(__file__), 'media'))
# needs trailing slash, otherwise the path is not correct when joining.
MEDIA_ROOT = join(MEDIA_ROOT, '')
MEDIA_URL = '/media/'

# URL and absolute path to static file tree.
STATIC_URL = '/static/'
STATIC_ROOT = abspath(join(dirname(__file__), 'static_root'))

# Additional dirs from which to collect static files.
# Must not contain STATIC_ROOT, which is the destination.
STATICFILES_DIRS = (abspath(join(dirname(__file__), 'static')),)

# THe first two are the defaults, which need to be listed because
# we also need the django-compressor finder to be specified.
STATICFILES_FINDERS = (
    'django.contrib.staticfiles.finders.FileSystemFinder',
    'django.contrib.staticfiles.finders.AppDirectoriesFinder',
    'compressor.finders.CompressorFinder',
)

# Set up for translations.
# locale_django holds the texts of Django that a language of the site
# has no file for in Django itself; it comes second, so that an entry
# of locale wins.
LOCALE_PATHS = [abspath(join(dirname(__file__), 'locale')),
                abspath(join(dirname(__file__), 'locale_django'))]
# Django has its date and number formats of Norwegian under 'nb' and
# of traditional Chinese under 'zh_Hant'; the site's codes are 'no'
# and 'zh'.
FORMAT_MODULE_PATH = 'locale_formats'

# Database settings. Override yours in a settings_local.py
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME':  'gcdonline',
        'USER': 'gcdonline',
        'PASSWORD': '',
        'HOST': '',
        'PORT': '',
        'ATOMIC_REQUESTS': True,
    },
}

# accent-sensitive, case-insensitive collation for utf8mb4,
# for MySQL use
COLLATE_SEARCH = 'utf8mb4_0900_as_ci'
# on MariaDB use
# COLLATE_SEARCH = 'utf8mb4_uca1400_as_ci'

# middleware settings, LocalMiddleware is for internationalisation
# SecurityMiddleware adds the nosniff, Referrer-Policy and
# Cross-Origin-Opener-Policy headers; its https redirect and HSTS stay
# off unless settings_local turns them on.
MIDDLEWARE = (
   'django.middleware.security.SecurityMiddleware',
   'django.middleware.csrf.CsrfViewMiddleware',
   'django.middleware.clickjacking.XFrameOptionsMiddleware',
   'django.contrib.sessions.middleware.SessionMiddleware',
   'django.contrib.messages.middleware.MessageMiddleware',
   'django.contrib.auth.middleware.AuthenticationMiddleware',
   'django.middleware.common.CommonMiddleware',
   'apps.gcd.locale_query.LocaleQueryMiddleware',
   'apps.middleware.errorhandling.ErrorHandlingMiddleware',
)

# Not Django's 'same-origin': the PayPal buttons of the donate page open
# the payment in a window that has to reach back to the page.
SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin-allow-popups'

LANGUAGES = (
  ('de', 'German'),
  ('en', 'English'),
  ('nl', 'Dutch'),
  ('pt', 'Portuguese'),
  ('it', 'Italian'),
  ('sv', 'Swedish'),
  ('es', 'Spanish'),
  ('fr', 'French'),
  ('no', 'Norwegian'),
  ('da', 'Danish'),
  ('fi', 'Finnish'),
  ('tl', 'Tagalog'),
  ('ja', 'Japanese'),
  ('sr', 'Serbian'),
  ('el', 'Greek'),
  ('ru', 'Russian'),
  ('zh', 'Chinese'),
)

# The router where all our site URLs is defined.
ROOT_URLCONF = 'urls'

# Email these if there's a site exception and debug isn't on.
ADMINS = (
    ('GCD Admins', 'sysadmin@comics.org'),
)
MANAGERS = ADMINS

# All enabled apps for this install.
INSTALLED_APPS = (
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'dal',
    'dal_select2',
    'django.contrib.admin',
    'django.contrib.humanize',
    'django.contrib.sites',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django_mysql',
    'django_tables2',
    'apps.indexer',
    'apps.gcd',
    'apps.stats',
    'apps.legacy',
    'apps.oi',
    'apps.voting',
    'apps.stddata',
    'apps.mycomics',
    'apps.api_v2',
    'compressor',
    'templatesadmin',
    'taggit',
    'imagekit',
    'haystack',
    'bootstrap3',
    'rest_framework',
    'rest_framework.authtoken',
    'django_contact_form',
    'django_recaptcha',
    'crispy_forms',
    'crispy_bootstrap3',
    'markdownx',
    'rosetta',
    'django_filters',
    'drf_spectacular'
)

# Used to provide a seed in secret-key hashing algorithms.
# Overridden in production via settings_local.py.
SECRET_KEY = 'th0lnu%wjs_8=r4u_km3shvogzd%1n)t-5eosi964g0ek+a4p+'

AUTHENTICATION_BACKENDS = (
    'apps.indexer.backends.EmailBackend',
    'django.contrib.auth.backends.ModelBackend',
)

ABSOLUTE_URL_OVERRIDES = {
    'auth.user': lambda o: "/accounts/profile/%d/" % o.id,
}

# for local installations, who don't have memcached, put this:
#CACHES = {
#    'default': {
#        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
#        'LOCATION': 'unique-snowflake'
#    }
#}
# in your settings_local.py as an override.
# TODO check on python library for memcached, this is the former binding
# using python-memcached, which was removed in 4.2. But that one falls
# silently more often, where silent fails are fine for our cache uses
# There also seems an issue with thread-safety for PyMemcacheCache, might
# need to use for that one
#        'OPTIONS': {
#            'use_pooling': True,
#        }
CACHES = {
    'default': {
#        'BACKEND': 'django.core.cache.backends.memcached.PyMemcacheCache',
        'BACKEND': 'apps.middleware.memcached_backend.MemcachedCache',
        'LOCATION': '127.0.0.1:11211',
    }
}

# We have two choices for caches, this one has persistent, cached session data.
# Do NOT switch to cookie-based session, unless also switching away from the
# PickleSerializer, but even the JSONSerializer has (smaller) security issues.
SESSION_ENGINE = 'django.contrib.sessions.backends.cached_db'

# The default is JSONSerializer, but we like to store python objects in the
# session. Since we are using chached-db sessions, and not cookie-based, the
# potential secutiry risk for cookie-based session with PickleSerializer does
# not arise.
SESSION_SERIALIZER = 'django.contrib.sessions.serializers.JSONSerializer'

# The session and CSRF cookies are sent only over https. None is settled
# at the end of this file, after settings_local: on unless DEBUG is on,
# so that a development site over plain http keeps its logins. A site
# that runs over plain http with DEBUG off sets both to False there.
SESSION_COOKIE_SECURE = None
CSRF_COOKIE_SECURE = None

# Corresponds to the django_site database table. As far
# as I know, we won't be using this for the GCD.
SITE_ID = 1

# Local time zone for this installation. Choices can be found here:
# http://www.postgresql.org/docs/8.1/static/datetime-keywords.html#DATETIME-TIMEZONE-SET-TABLE
TIME_ZONE = 'UTC'

# International DateTime string format
DATETIME_FORMAT = 'Y-m-d H:i:s'

# TODO:
# A boolean that specifies if localized formatting of data will be enabled by
# default or not.
# This setting is deprecated. Starting with Django 5.0, localized formatting of
# data will always be enabled. For example Django will display numbers and
# dates using the format of the current locale.
# USE_L10N = False

# for series reorders with many issues or many characters
DATA_UPLOAD_MAX_NUMBER_FIELDS = 6120

# type of implicitly generated primary key
DEFAULT_AUTO_FIELD = 'django.db.models.AutoField'

# The default scheme for forms.URLField will be changed from 'http' to
# 'https' in Django 6.0.
# We set the FORMS_URLFIELD_ASSUME_HTTPS transitional setting to True to
# opt into using 'https' as the new default scheme.

FORMS_URLFIELD_ASSUME_HTTPS = True

#################################################################################
# 3rd-party app settings
#################################################################################

TAGGIT_STRIP_UNICODE_WHEN_SLUGIFYING = True

# COMPRESS_FILTERS = {'css': ['compressor.filters.css_default.CssAbsoluteFilter',
#                             'compressor.filters.cssmin.rCSSMinFilter'],
#                     'js': ['compressor.filters.jsmin.rJSMinFilter']}

# for front page editing and policy and other messages to indexers/editors
TEMPLATESADMIN_TEMPLATE_DIRS = [abspath(join(dirname(__file__),
                                       'templates/managed_content/')),]
TEMPLATESADMIN_GROUP = 'templateadmin'

CRISPY_TEMPLATE_PACK = 'bootstrap3'

# decides if compression should be done outside of the request/response loop
# set to True for production
COMPRESS_OFFLINE = False

SPECTACULAR_SETTINGS = {
    'TITLE': 'GCD API',
    'DESCRIPTION': 'Grand Comics Database',
    'VERSION': '0.1.0',
    'SERVE_INCLUDE_SCHEMA': False,
}

MARKDOWNX_MARKDOWN_EXTENSIONS = [
    'markdown.extensions.nl2br',
    'markdown.extensions.md_in_html',
    'apps.gcd.markdown_extension:TailwindExtension',
    'apps.gcd.markdown_extension:GCDFieldLinkNameExtension',
    'apps.gcd.markdown_extension:GCDFieldExtension',
    'apps.gcd.markdown_extension:URLExtension',
    'apps.gcd.markdown_extension:SafeHTMLExtension',
]
MARKDOWNX_EDITOR_RESIZABLE = False
MARKDOWNX_UPLOAD_CONTENT_TYPES = []

#################################################################################
# Haystack and search
#################################################################################
# We use our own ElasticsearchBackend, which supports more boosting on queries.
HAYSTACK_CONNECTIONS = {
    'default': {
        'ENGINE': 'apps.gcd.elastic_backend_boosting.Elasticsearch7BoostingSearchEngine',
        'URL': 'http://127.0.0.1:9200/',
        'INDEX_NAME': 'haystack',
        'INCLUDE_SPELLING': True,
    },
}

# This processes the updates inline, and shouldn't be used in production.
# Comment out on a dev-setup with running ElasticSearch / Haystack
# HAYSTACK_SIGNAL_PROCESSOR = 'haystack.signals.RealtimeSignalProcessor'
# Production queues the index updates with RQ:
# HAYSTACK_SIGNAL_PROCESSOR = 'apps.gcd.search_signals.RQueueSignalProcessor'

# assumingly this needs elasticstack
ELASTICSEARCH_INDEX_SETTINGS = {
    # index settings
    'settings': {
        "analysis": {
            "analyzer": {
                "default": {
                    "type": "custom",
                    "tokenizer": "standard",
                    "filter": ["standard", "lowercase", "stop", "asciifolding"]
                }
            }
        }
    }
}

ELASTICSEARCH_DEFAULT_ANALYZER = 'default'

USE_ELASTICSEARCH = False

# override on production
RQ_QUEUES = {
    'default': {
        'HOST': 'localhost',
        'PORT': 6379,
        'DB': 0,
        'PASSWORD': 'some-password',
        'DEFAULT_TIMEOUT': 360,
    },
}

#################################################################################
# REST-API
#################################################################################
REST_FRAMEWORK = {

    # 'DEFAULT_PARSER_CLASSES': (
    #     'rest_framework_yaml.parsers.YAMLParser',
    # ),

    'DEFAULT_RENDERER_CLASSES': (
        'rest_framework.renderers.BrowsableAPIRenderer',
        'rest_framework.renderers.JSONRenderer',
        # 'rest_framework_yaml.renderers.YAMLRenderer',
        'drf_yaml.renderers.YAMLRenderer'
    ),
    # Use Django's standard `django.contrib.auth` permissions, 
    # or allow read-only access for unauthenticated users.
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticatedOrReadOnly',
    ],
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.BasicAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 50,
    "URL_FIELD_NAME": "api_url",
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle'
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '30/hour',
        'user': '4000/day'
    },
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
}

# API v2 list pagination, see apps/api_v2/pagination.py: page numbers reach
# this many results, beyond that clients walk with ?cursor=. Counts of at
# least API_V2_COUNT_CACHE_MINIMUM results are cached.
API_V2_MAX_PAGE_OFFSET = 10000
API_V2_COUNT_CACHE_SECONDS = 300
API_V2_COUNT_CACHE_MINIMUM = 10000

#################################################################################
# GCD site settings
#################################################################################

###
# Debugging and development environment settings
BETA = False

# Requires the gcd-managed-content repo to be checked out under
# templates/managed_content
USE_TEMPLATESADMIN = False

ADVERTISING = False
CALENDAR = True

# Set to True to avoid hitting comics.org for every cover image.
# If True, the same cover image will be used for every issue.
FAKE_IMAGES = False

# site management defaults- change these in settings_local.py as needed.
SITE_DOWN = False
SITE_DOWN_MESSAGE = ''
SITE_BACK_UP_AT = ''
READ_ONLY = False
NO_OI = False

###
# General GCD site settings

FRONT_PAGE_LANGUAGES = ('en', 'de', 'it', 'nl', 'pt', 'sv')

DEFAULT_FROM_EMAIL = 'GCD Contact <contact@comics.org>'
EMAIL_NEW_ACCOUNTS_FROM = 'GCD New Accounts <new.accounts@comics.org>'
EMAIL_EDITORS = 'gcd-editor@googlegroups.com'
EMAIL_PRTEAM = 'pr-team@comics.org'
EMAIL_CONTACT = 'contact@comics.org'
EMAIL_INDEXING = 'GCD Online Indexing <no-reply@comics.org>'
CHAIRMAN = 'Donald Dale Milne'
EMAIL_CHAIRMAN = '%s <chair@comics.org>' % CHAIRMAN

# Number of days for which a registraton confirmation token is valid.
REGISTRATION_EXPIRATION_DELTA = 2

# These will do for new users only until the Board finishes setting the policy.
# Pre-Vieux Bois users have very high numbers set via migration script.
RESERVE_MAX_INITIAL = 1
RESERVE_MAX_PROBATION = 6 # half-year monthly miniseries
RESERVE_MAX_DEFAULT = 12 # full year of a monthly
RESERVE_MAX_ONGOING_INITIAL = 0
RESERVE_MAX_ONGOING_PROBATION = 2
RESERVE_MAX_ONGOING_DEFAULT = 4
RESERVE_NON_ISSUE_DAYS = 7
RESERVE_ISSUE_WEEKS = 3
RESERVE_ISSUE_INITIAL_WEEKS = 6

MEMBERSHIP_IMPS = 4000

LIMIT_SYNOPSIS_LENGTH = 600

RECENTS_COUNT = 5

SITE_URL = 'https://www.comics.org/'
SITE_NAME = 'Grand Comics Database'

# image directories
IMAGE_SERVER_URL = 'http://images.comics.org/'
COVERS_DIR = 'img/gcd/covers_by_id/'
NEW_COVERS_DIR = 'img/gcd/new_covers/'
GENERIC_IMAGE_DIR = 'img/gcd/generic_images/'
NEW_GENERIC_IMAGE_DIR = 'img/gcd/new_generic_images/'

# Name of the directory in the gcd/icons tree under the media root
# to use for icons within the app.
ICON_SET = "gnome"
ICON_SET_SYMBOLIC = "adwaita"

# Disposable email addresses, see apps/indexer/forms.py. Domains on
# the list of the disposable-email-domains package are blocked anyway, add
# others to BLOCKED_DOMAINS, and false positives to ALLOWED_EMAIL_DOMAINS.
# Subdomains of a blocked domain are blocked as well.
BLOCKED_DOMAINS = ('mailinator.com', 'mintemail.com', 'trash-mail.com')
ALLOWED_EMAIL_DOMAINS = ()
# Also ask UserCheck (https://www.usercheck.com) about domains not on the
# lists, set the API key in settings_local.py. Only the domain is sent.
USERCHECK_API_KEY = ''
USERCHECK_TIMEOUT = 3                         # seconds
USERCHECK_CACHE_SECONDS = 30 * 24 * 3600      # per domain

ANON_USER_NAME = 'anon'

# Date taken from Ray's press release.
# These were primarily used for migrating change history and filling in blanks.
OLD_SITE_CREATION_DATE = datetime.date(2002, 11, 13)
NEW_SITE_CREATION_DATE = datetime.date(2009, 12, 1)
NEW_SITE_COVER_CREATION_DATE = datetime.datetime(2009,10,2,14,0,0).astimezone()

###
# Voting app settings

EMAIL_VOTING_FROM = 'GCD Voting <voting@comics.org>'
EMAIL_VOTING_ADMIN = EMAIL_CONTACT

###
# My.comics.org settings

MYCOMICS = False

# Twitter Bootstrap
BOOTSTRAP3 = {
    'jquery_url': STATIC_URL + 'jquery/js/jquery.min.js',
    'base_url': STATIC_URL + 'bootstrap/',
    }

# absolute path to the directory that holds election files.
VOTING_DIR = abspath(join(dirname(__file__), 'voting'))

###
# Data dump settings

# data dump directories, relative to MEDIA_ROOT
DUMP_DIR = 'dumps'
MYSQL_DUMP = 'current.zip'
POSTGRES_DUMP = 'pg-current.zip'
NAME_VALUE_DUMP = 'current_name_value.zip'
SQLITE_DUMP = 'current_sqlite.zip'

# Amount of time that must pass before a user can download the same
# dump (or similar) file again, in minutes.
DOWNLOAD_DELTA = 5

#################################################################################
# settings_local usage
#################################################################################

# get local settings, will override settings from here
try:
    from settings_local import *
except ImportError as exp:
    pass
try:
    import settings_local
    if hasattr(settings_local, '_modify'):
        settings_local._modify(globals())
except ImportError:
    pass

#################################################################################
# Code dependent on debug or maintenance flag states.
#################################################################################

#GCD Official name field name in NameType model
GCD_OFFICIAL_NAME_FIELDNAME = 'GCD Official'

if READ_ONLY or NO_OI:
    MIDDLEWARE += \
      ('apps.middleware.read_only.ReadOnlyMiddleware',)

if SESSION_COOKIE_SECURE is None:
    SESSION_COOKIE_SECURE = not DEBUG
if CSRF_COOKIE_SECURE is None:
    CSRF_COOKIE_SECURE = not DEBUG
