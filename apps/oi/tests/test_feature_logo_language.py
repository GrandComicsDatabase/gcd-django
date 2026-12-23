"""Feature name of the feature logo form and the language box above it.

A logo added from a feature page takes the names of that feature only:
Feature name offers them, and the only name of a feature is chosen
already. Without a feature, as when a logo is edited, Feature name lists
the feature names that hold the typed text, in all languages. The
language box above it narrows the list to the names of the features of
one language; left empty, the list stays as it was.
"""
import json

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.gcd.models import Feature, FeatureNameDetail, FeatureType
from apps.oi.forms.feature import get_feature_logo_revision_form
from apps.oi.models import FeatureLogoRevision
from apps.stddata.models import Language

NAME = 'Test Feature'

pytestmark = pytest.mark.django_db


@pytest.fixture
def names(db):
    """Feature names of the same text: two English, two German, one Italian.

    Each belongs to a feature of its language.
    """
    languages = {code: Language.objects.get_or_create(
                   code=code, defaults={'name': name})[0]
                 for code, name in [('en', 'English'), ('de', 'German'),
                                    ('it', 'Italian'), ('fi', 'Finnish')]}
    feature_type, _ = FeatureType.objects.get_or_create(
      id=1, defaults={'name': 'feature'})
    found = []
    for number, code in enumerate(['en', 'de', 'en', 'de', 'it']):
        feature = Feature.objects.create(
          name=NAME, sort_name=NAME, genre='', notes='',
          disambiguation=str(number), language=languages[code],
          feature_type=feature_type)
        found.append(FeatureNameDetail.objects.create(
          feature=feature, name=NAME, sort_name=NAME, is_official_name=True))
    return found


def _list(client, forwarded):
    """Return the ids that Feature name lists for the text, in all pages."""
    found, page, more = [], 1, True
    while more:
        data = client.get(reverse('feature_name_autocomplete'),
                          {'q': NAME, 'page': page,
                           'forward': json.dumps(forwarded)}).json()
        found += [int(result['id']) for result in data['results']]
        more = data['pagination']['more']
        page += 1
    return found


def test_chosen_language_lists_only_its_names(client, any_indexer, names):
    """With German chosen, the names of the German features are listed."""
    client.force_login(any_indexer)
    german = [name.id for name in names
              if name.feature.language.code == 'de']

    assert sorted(_list(client, {'language': 'de'})) == german


def test_no_language_lists_all_languages(client, any_indexer, names):
    """With no language chosen, the names of all languages are listed."""
    client.force_login(any_indexer)

    assert sorted(_list(client, {'language': ''})) == \
        [name.id for name in names]


def test_language_box_offers_the_languages_of_features(names):
    """The box offers all languages first, then those that have features.

    It sits right above Feature name and is passed to its list; the image
    box stays below Feature name. The form has no feature here, as when a
    logo is edited.
    """
    form = get_feature_logo_revision_form()()
    field = form.fields['feature_name_language']
    forwarded = [(item.src, item.dst)
                 for item in form.fields['feature_name'].widget.forward]
    order = list(form.fields)

    assert [(str(value), label) for value, label in field.choices] == [
      ('', 'All languages'), ('en', 'English'), ('de', 'German'),
      ('it', 'Italian')]
    assert not field.required
    assert order[2:5] == ['feature_name_language', 'feature_name',
                          'feature_logo_image']
    assert forwarded == [('feature_name_language', 'language')]


@pytest.fixture
def add_url(client, any_indexer):
    """Log in an indexer who may add; return the form URL for a feature."""
    any_indexer.user_permissions.add(Permission.objects.get(
      content_type__app_label='indexer', codename='can_reserve'))
    client.force_login(any_indexer)

    def url(feature):
        """Return the URL of the form that adds a logo to the feature."""
        return reverse('add_feature_logo', kwargs={'feature_id': feature.id})
    return url


def test_adding_to_a_feature_offers_only_its_names(client, add_url, names):
    """Feature name offers only the names of the feature of the logo.

    With two names none is chosen in advance. The language box is not
    there: the names are all of the language of that feature.
    """
    feature = names[0].feature
    other = FeatureNameDetail.objects.create(
      feature=feature, name='Other ' + NAME, sort_name='Other ' + NAME)
    its_names = [names[0].id, other.id]
    form = client.get(add_url(feature)).context['form']
    field = form.fields['feature_name']

    assert sorted(field.queryset.values_list('id', flat=True)) == its_names
    assert sorted(_list(client, {item.dst: item.val
                                 for item in field.widget.forward})) == \
        its_names
    assert form['feature_name'].value() is None
    assert 'feature_name_language' not in form.fields


def test_only_name_of_the_feature_is_chosen(client, add_url, names):
    """The only name of the feature is chosen in Feature name already."""
    response = client.get(add_url(names[1].feature))

    assert response.context['form']['feature_name'].value() == [names[1].id]
    assert '<option value="%d" selected>' % names[1].id in \
        response.content.decode()


def test_name_of_another_feature_is_refused(client, add_url, names):
    """A name of another feature of the same language is not taken."""
    response = client.post(add_url(names[0].feature),
                           {'name': 'Test Logo', 'generic': 'on',
                            'feature_name': [names[2].id], 'comments': ''})

    assert not FeatureLogoRevision.objects.exists()
    assert 'feature_name' in response.context['form'].errors
