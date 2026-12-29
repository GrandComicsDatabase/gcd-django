"""
A sequence can have linked features and a text feature together.

What Migrate finds is linked, and what has no feature yet stays as text:
the sequence form saves such a sequence, and its change can be submitted
and approved. Only a text that names a feature already linked is refused.
"""
import pytest

from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Feature, FeatureLogo, FeatureNameDetail,
                             FeatureRelation, FeatureRelationType, FeatureType)
from apps.oi import states
from apps.oi.forms.story import get_story_revision_form
from apps.oi.models import (Changeset, CTYPES, IssueRevision, RevisionLock,
                            StoryRevision)
from apps.oi.tests.test_change_state_races import _editor
from apps.oi.tests.test_group_membership_language import FormControls
from apps.oi.tests.test_trailing_semicolons import _post_data
from apps.stddata.models import Language

pytestmark = pytest.mark.django_db

LINKED = '"%s" is already linked, remove it from the text feature field.'
LINKED_AS = ('"%s" is already linked as "%s", remove it from the text '
             'feature field.')


@pytest.fixture
def story_revision(client, any_indexer, any_added_story):
    """A sequence in an open change of its issue, with its editor logged in."""
    # the promotions of an indexer on approval need the groups of the site
    for name in ('member', 'indexer', 'editor'):
        Group.objects.get_or_create(name=name)
    any_indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(any_indexer)
    changeset = Changeset.objects.create(
      state=states.OPEN, indexer=any_indexer, change_type=CTYPES['issue'])
    for record in (any_added_story.issue, any_added_story):
        RevisionLock.objects.create(locked_object=record, changeset=changeset)
    IssueRevision.clone(data_object=any_added_story.issue,
                        changeset=changeset)
    return StoryRevision.clone(data_object=any_added_story,
                               changeset=changeset)


@pytest.fixture
def add_feature(any_language):
    """Make a feature with an official name, other names and a type."""
    def add(name, *other_names, type_id=1, disambiguation='',
            language=any_language):
        """The official name of a new feature, of the series language."""
        feature_type, _ = FeatureType.objects.get_or_create(
          id=type_id, defaults={'name': 'type %d' % type_id})
        feature = Feature.objects.create(
          name=name, sort_name=name, genre='', language=language,
          feature_type=feature_type, notes='', disambiguation=disambiguation)
        for other in other_names:
            FeatureNameDetail.objects.create(feature=feature, name=other,
                                             sort_name=other)
        return FeatureNameDetail.objects.create(
          feature=feature, name=name, sort_name=name, is_official_name=True)
    return add


@pytest.fixture
def add_logo():
    """Make a feature logo that belongs to a feature name."""
    def add(feature_name):
        """A new logo of the feature with this name."""
        logo = FeatureLogo.objects.create(name='Some Logo',
                                          sort_name='Some Logo', notes='')
        logo.feature.add(feature_name.feature)
        logo.feature_name.add(feature_name)
        return logo
    return add


def _rendered(client, revision):
    """The address and the data of the form of the edit page, as shown."""
    kwargs = {'model_name': 'story', 'id': revision.id}
    url = reverse('process_revision', kwargs=kwargs)
    parser = FormControls(url)
    parser.feed(client.get(reverse('edit_revision',
                                   kwargs=kwargs)).content.decode())
    data = {}
    for control in parser.controls:
        if control['tag'] == 'select':
            values = [value for value, chosen in control['options'] if chosen]
        elif control.get('type') in ('submit', 'button'):
            continue
        elif control.get('type') in ('checkbox', 'radio'):
            values = [control['value'] or 'on'] if control['checked'] else []
        else:
            values = [control['value'].removeprefix('\n')]
        if values:
            data.setdefault(control['name'], []).extend(values)
    return url, data


def _press(client, revision, button, **values):
    """Open the edit page, change these fields and press the button."""
    url, data = _rendered(client, revision)
    data.update(values)
    data[button] = 'pressed'
    response = client.post(url, data)
    revision.refresh_from_db()
    return response


def _saved(response):
    """Whether the form was accepted: a refused one is shown again."""
    return response.status_code == 302


def _names(sequence):
    """The names of the linked features of a sequence."""
    return list(sequence.feature_name.values_list('name', flat=True))


def _form(revision, user, **values):
    """The bound sequence form with these values changed."""
    form_class = get_story_revision_form(revision=revision, user=user)
    data = _post_data(form_class(instance=revision))
    data['story_credit_revisions-TOTAL_FORMS'] = '0'
    for name, value in values.items():
        if isinstance(value, list):
            data.setlist(name, [str(one.id) for one in value])
        else:
            data[name] = value
    return form_class(data, instance=revision)


def test_found_feature_is_linked_and_the_other_stays_text(
  client, story_revision, add_feature, any_country):
    """After Migrate the change is saved, submitted and approved."""
    add_feature('Some Feature')

    response = _press(client, story_revision, 'save_migrate_feature',
                      feature='Some Feature; Unknown Feature')

    assert _saved(response), response.context['form'].errors
    assert _names(story_revision) == ['Some Feature']
    assert story_revision.feature == 'Unknown Feature'

    # twice, since each later edit saves the two parts again
    for title in ('A New Title', 'Another Title'):
        assert _saved(_press(client, story_revision, 'save', title=title))
        assert story_revision.title == title
    changeset = story_revision.changeset
    client.post(reverse('submit', kwargs={'id': changeset.id}),
                {'comments': ''})
    changeset.refresh_from_db()
    assert changeset.state == states.PENDING

    compared = client.get(reverse('compare', kwargs={'id': changeset.id}))
    assert 'Unknown Feature' in compared.content.decode()
    client.force_login(_editor('approver', any_country))
    client.post(reverse('assign', kwargs={'id': changeset.id}),
                {'comments': ''})
    client.post(reverse('approve', kwargs={'id': changeset.id}),
                {'comments': ''})
    changeset.refresh_from_db()
    assert changeset.state == states.APPROVED
    story = story_revision.story
    story.refresh_from_db()
    assert _names(story) == ['Some Feature']
    assert story.feature == 'Unknown Feature'
    issue_page = client.get(reverse('show_issue',
                                    kwargs={'issue_id': story.issue_id}))
    assert 'Some Feature</a>; Unknown Feature' in issue_page.content.decode()


def test_migrate_links_the_rest_when_its_feature_exists(
  client, story_revision, add_feature):
    """Migrate can be pressed again once the missing feature is added."""
    add_feature('Some Feature')
    _press(client, story_revision, 'save_migrate_feature',
           feature='Some Feature; Unknown Feature')
    assert story_revision.feature == 'Unknown Feature'
    add_feature('Unknown Feature')

    response = _press(client, story_revision, 'save_migrate_feature')

    assert _saved(response)
    assert sorted(_names(story_revision)) == ['Some Feature',
                                              'Unknown Feature']
    assert story_revision.feature == ''


def test_refused_save_shows_the_reason_and_saves_nothing(
  client, story_revision, add_feature):
    """The page comes back with the name to remove from the text."""
    name = add_feature('Some Feature')

    response = _press(client, story_revision, 'save',
                      feature='Unknown Feature; Some Feature',
                      feature_name=[str(name.id)])

    assert not _saved(response)
    assert response.context['form'].non_field_errors() == [
      LINKED % 'Some Feature']
    assert story_revision.feature == 'Test Feature'
    assert _names(story_revision) == []


@pytest.mark.parametrize('link', ['feature', 'logo'])
@pytest.mark.parametrize('text, messages', [
    ('Some Feature', [LINKED % 'Some Feature']),
    ('some FEATURE', [LINKED % 'Some Feature']),
    ('S\u00f3me Feature', [LINKED % 'Some Feature']),
    ('Some  Feature', [LINKED % 'Some Feature']),
    ('Some Feature [first version]', [LINKED % 'Some Feature']),
    ('Unknown Feature; Some Feature', [LINKED % 'Some Feature']),
    ('Second Name', [LINKED_AS % ('Second Name', 'Some Feature')]),
    ('Some Feature; Second Name', [
        LINKED_AS % ('Second Name', 'Some Feature'),
        LINKED % 'Some Feature']),
])
def test_text_that_names_a_linked_feature_is_refused(
  story_revision, any_indexer, add_feature, add_logo, link, text, messages):
    """Each name of a feature counts, chosen itself or through a logo."""
    name = add_feature('Some Feature', 'Second Name')
    links = {'feature_name': [name]} if link == 'feature' \
        else {'feature_logo': [add_logo(name)]}

    form = _form(story_revision, any_indexer, feature=text, **links)

    assert not form.is_valid()
    assert form.non_field_errors() == messages


@pytest.mark.parametrize('text', [
    'Unknown Feature',
    'Unknown Feature;',
    'Unknown Feature; ; Another Unknown',
    'An Untold Tale of Some Feature',
    'Some',
    'Unknown Feature [Some Feature]',
    # a feature of this name exists, but it is not linked
    'Other Feature',
    # no longer a name of the linked feature
    'Deleted Name',
])
@pytest.mark.parametrize('link', ['feature', 'logo'])
def test_text_that_names_no_linked_feature_is_accepted(
  story_revision, any_indexer, add_feature, add_logo, link, text):
    """A text without the name of a linked feature stays beside the links."""
    name = add_feature('Some Feature', 'Deleted Name')
    FeatureNameDetail.objects.filter(name='Deleted Name').update(deleted=True)
    add_feature('Other Feature')
    links = {'feature_name': [name]} if link == 'feature' \
        else {'feature_logo': [add_logo(name)]}

    form = _form(story_revision, any_indexer, feature=text, **links)

    assert form.is_valid(), form.errors
    assert form.cleaned_data['feature'] == text.rstrip(';')


def test_text_that_migrate_leaves_can_be_saved(client, story_revision,
                                               add_feature):
    """A bracket that fits no feature of the name does not block the form."""
    add_feature('Some Feature', disambiguation='First')
    add_feature('Some Feature', disambiguation='Second')

    response = _press(client, story_revision, 'save_migrate_feature',
                      feature='Some Feature [First]; Some Feature [Third]')
    assert _saved(response), response.context['form'].errors
    linked = story_revision.feature_name.get()
    assert linked.feature.disambiguation == 'First'
    assert story_revision.feature == 'Some Feature [Third]'

    assert _saved(_press(client, story_revision, 'save', title='A New Title'))
    assert story_revision.title == 'A New Title'
    assert story_revision.feature == 'Some Feature [Third]'


@pytest.mark.parametrize('link', ['feature', 'logo'])
@pytest.mark.parametrize('others, text, refused', [
    # the bracket is of another feature, or of none
    (['Second'], 'Some Feature [Second]', False),
    (['Second'], 'Some Feature [Third]', False),
    (['Second'], 'Unknown Feature; Some Feature [Third]', False),
    # the bracket is of the linked feature, whole or its first letters
    (['Second'], 'Some Feature [First]', True),
    (['Second'], 'some feature [fir]', True),
    (['Second'], 'Some  Feature [First]', True),
    # no other feature has the name, so the bracket is only a note
    ([], 'Some Feature [Third]', True),
])
def test_text_with_a_bracket_is_read_as_migrate_reads_it(
  story_revision, any_indexer, add_feature, add_logo, link, others, text,
  refused):
    """The form refuses the text when Migrate finds the linked feature."""
    name = add_feature('Some Feature', disambiguation='First')
    for other in others:
        add_feature('Some Feature', disambiguation=other)
    links = {'feature_name': [name]} if link == 'feature' \
        else {'feature_logo': [add_logo(name)]}

    form = _form(story_revision, any_indexer, feature=text, **links)

    assert form.is_valid() is not refused
    assert form.non_field_errors() == (
      [LINKED % 'Some Feature'] if refused else [])
    migrated = StoryRevision.objects.get(id=story_revision.id)
    migrated.feature = text
    migrated.migrate_feature()
    assert (name in migrated.feature_name.all()) is refused


@pytest.mark.parametrize('other', ['deleted', 'letters page', 'language',
                                   'name'])
def test_feature_that_migrate_does_not_offer_is_not_another_one(
  story_revision, any_indexer, add_feature, other):
    """A feature outside the choice of the sequence leaves no doubt."""
    name = add_feature('Some Feature', disambiguation='First')
    if other == 'letters page':
        add_feature('Some Feature', type_id=2, disambiguation='Second')
    elif other == 'language':
        add_feature('Some Feature', disambiguation='Second',
                    language=Language.objects.create(code='xx',
                                                     name='Another'))
    elif other == 'name':
        add_feature('Other Feature', disambiguation='Second')
    else:
        FeatureNameDetail.objects.filter(
          id=add_feature('Some Feature', disambiguation='Second').id
        ).update(deleted=True)

    form = _form(story_revision, any_indexer, feature='Some Feature [Third]',
                 feature_name=[name])

    assert form.non_field_errors() == [LINKED % 'Some Feature']


def test_text_in_another_language_waits_for_migrate(
  client, story_revision, add_feature):
    """The name of the translated feature is saved; Migrate takes it away."""
    name = add_feature('Some Feature')
    other = add_feature('Name Elsewhere', language=Language.objects.create(
      code='xx', name='Another'))
    FeatureRelation.objects.create(
      from_feature=other.feature, to_feature=name.feature, notes='',
      relation_type=FeatureRelationType.objects.get_or_create(
        id=1, defaults={'name': 'translation'})[0])

    assert _saved(_press(client, story_revision, 'save',
                         feature='Name Elsewhere',
                         feature_name=[str(name.id)]))
    assert story_revision.feature == 'Name Elsewhere'

    assert _saved(_press(client, story_revision, 'save_migrate_feature'))
    assert story_revision.feature == ''
    assert _names(story_revision) == ['Some Feature']


def test_wrong_type_of_feature_is_refused_beside_a_text(
  story_revision, any_indexer, add_feature):
    """A letters page feature does not fit a comic story, text or not."""
    letters = add_feature('Some Letters Page', type_id=2)

    form = _form(story_revision, any_indexer, feature='Unknown Feature',
                 feature_name=[letters])

    assert not form.is_valid()
    assert form.non_field_errors() == [
      'Incorrect feature for this sequence.']


def test_check_of_the_text_costs_one_query(story_revision, any_indexer,
                                           add_feature):
    """One query for any number of parts, none without text and links."""
    name = add_feature('Some Feature')

    def queries(text, names):
        """The number of queries that check a form with these values."""
        form = _form(story_revision, any_indexer, feature=text,
                     feature_name=names)
        with CaptureQueriesContext(connection) as captured:
            assert form.is_valid(), form.errors
        return len(captured)

    parts = ['Unknown %d' % number for number in range(5)]
    only_text = queries(parts[0], [])
    only_links = queries('', [name])

    assert queries('; '.join(parts), []) == only_text
    assert queries(parts[0], [name]) == only_links + 1
    assert queries('; '.join(parts), [name]) == only_links + 1
    brackets = ['%s [%d]' % (part, number)
                for number, part in enumerate(parts)]
    assert queries('; '.join(brackets), [name]) == only_links + 1
