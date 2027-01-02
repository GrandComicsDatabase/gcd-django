"""Shared settings for supported development and CI environments."""

from os import environ

from settings import *  # noqa: F401,F403


ALLOWED_HOSTS = [
    '127.0.0.1',
    'localhost',
    '[::1]',
]

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': environ.get('MYSQL_DATABASE', 'gcd_dev'),
        'USER': environ.get('MYSQL_USER', 'gcd_dev'),
        'PASSWORD': environ.get('MYSQL_PASSWORD', 'gcd_dev'),
        'HOST': environ.get('MYSQL_HOST', '127.0.0.1'),
        'PORT': environ.get('MYSQL_PORT', '3306'),
        'ATOMIC_REQUESTS': True,
        'CONN_MAX_AGE': 0,
        'OPTIONS': {
            'charset': 'utf8mb4',
        },
    },
}

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'gcd-development',
    },
}

EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'

# The development and CI sites run over plain http, also with DEBUG off.
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False

FAKE_IMAGES = True
USE_ELASTICSEARCH = environ.get('USE_ELASTICSEARCH', 'false').lower() in {
    '1', 'true', 'yes', 'on'
}

HAYSTACK_CONNECTIONS['default']['URL'] = environ.get(  # noqa: F405
    'ELASTICSEARCH_URL', 'http://127.0.0.1:9200/'
)
RQ_QUEUES['default'].update({  # noqa: F405
    'HOST': environ.get('REDIS_HOST', 'localhost'),
    'PORT': int(environ.get('REDIS_PORT', '6379')),
    'PASSWORD': None,
})

# Requests come through Cloudflare, which appends the client's address
# to X-Forwarded-For. The throttles take that last entry as the client,
# rather than the whole header, which clients could fake. 
# Throttles key on the last X-Forwarded-For entry (one proxy).
REST_FRAMEWORK.setdefault('NUM_PROXIES', 1)  # noqa: F405

if USE_ELASTICSEARCH:
    if 'django_rq' not in INSTALLED_APPS:  # noqa: F405
        INSTALLED_APPS += ('django_rq',)  # noqa: F405
    HAYSTACK_SIGNAL_PROCESSOR = 'apps.gcd.search_signals.RQueueSignalProcessor'

# The contact and registration forms use Google's reCAPTCHA test keys here.
SILENCED_SYSTEM_CHECKS = [
    'django_recaptcha.recaptcha_test_key_error',
]
