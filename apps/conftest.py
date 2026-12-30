"""The fixtures of the tests of every app."""

import pytest

from apps.gcd.models.support import genre_lists


@pytest.fixture(scope='session')
def django_db_setup(django_db_setup, django_db_blocker):
    """
    Read the genres once the test database is made. The site reads them
    once per process; here a test that counts queries would find two more
    if it ran first, and a transactional test empties the tables.
    """
    with django_db_blocker.unblock():
        genre_lists()
