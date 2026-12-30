"""What a migration of text credits leaves behind."""
import pytest

from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.gcd.models import CreatorNameDetail, CreditType, NameType
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi import states
from apps.oi.models import (Changeset, CreatorNameDetailRevision,
                            CreatorRevision, CTYPES, StoryRevision)
from apps.stddata.models import Date, Script


def _creator(name, indexer, disambiguation=''):
    """Create a creator with its official name through approved revisions."""
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    changeset = Changeset.objects.create(indexer=indexer,
                                         state=states.APPROVED,
                                         change_type=CTYPES['creator'])
    revision = CreatorRevision.objects.create(
      changeset=changeset, gcd_official_name=name,
      disambiguation=disambiguation,
      birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetailRevision.objects.create(
      changeset=changeset, creator_revision=revision, name=name,
      sort_name=name, is_official_name=True, in_script=script)
    revision.commit_to_display()
    changeset.creatornamedetailrevisions.get().commit_to_display()
    return revision.creator


@pytest.fixture
def credit_types():
    """Make sure every credit type a migration can use exists."""
    for name, pk in CREDIT_TYPES.items():
        CreditType.objects.get_or_create(
          id=pk, defaults={'name': name, 'sort_code': pk})


@pytest.fixture
def issue_revision(any_edit_story_rev):
    """Return the issue revision that goes with the sequence revision."""
    return any_edit_story_rev.changeset.issuerevisions.get()


@pytest.mark.django_db
@pytest.mark.parametrize('text', [
    'Nobody Known (painting) ?',
    'Nobody Known (painting)?',
    'Nobody Known (credited) ?',
    'Nobody Known ? (painting)',
    'Nobody Known ?',
    'Nobody One (painting) ?; Nobody Two',
])
def test_story_credit_not_migrated_stays_as_it_was(any_edit_story_rev, text):
    """A credit without a matching creator keeps its exact text."""
    any_edit_story_rev.script = text

    any_edit_story_rev.migrate_credits()

    assert any_edit_story_rev.script == text


@pytest.mark.django_db
@pytest.mark.parametrize('text', [
    'Nobody Known (consulting) ?',
    'Nobody Known (consulting)?',
    'Nobody Known ?',
])
def test_issue_editing_not_migrated_stays_as_it_was(issue_revision, text):
    """An editing credit without a matching creator keeps its exact text."""
    issue_revision.editing = text

    issue_revision.migrate_credits()

    assert issue_revision.editing == text


@pytest.mark.django_db
def test_note_of_a_migrated_story_credit_has_no_question_mark(
  any_edit_story_rev, any_indexer, credit_types):
    """The note of a migrated credit does not take the question mark."""
    _creator('Some Artist', any_indexer)
    any_edit_story_rev.script = 'Some Artist (painting) ?'

    any_edit_story_rev.migrate_credits()

    credit = any_edit_story_rev.story_credit_revisions.get()
    assert credit.credit_name == 'painting'
    assert credit.uncertain
    assert any_edit_story_rev.script == ''


@pytest.mark.django_db
@pytest.mark.parametrize('text,signed_as,credit_name,uncertain', [
    ('Some Artist (signed as S. A.)', 'S. A.', '', False),
    ('Some Artist (signed as S. A.) (painting)', 'S. A.', 'painting', False),
    ('Some Artist ? (signed as S. A.) (painting)', 'S. A.', 'painting', True),
    ('Some Artist (signed as S. A.) ?', 'S. A.', '', True),
])
def test_story_credit_written_as_signed_as_is_migrated(
  any_edit_story_rev, any_indexer, credit_types, text, signed_as,
  credit_name, uncertain):
    """A sequence credit in the form the site shows keeps its signature."""
    _creator('Some Artist', any_indexer)
    any_edit_story_rev.script = text

    any_edit_story_rev.migrate_credits()

    credit = any_edit_story_rev.story_credit_revisions.get()
    assert credit.is_signed
    assert credit.signed_as == signed_as
    assert not credit.is_credited
    assert credit.credit_name == credit_name
    assert credit.uncertain == uncertain
    assert any_edit_story_rev.script == ''


@pytest.mark.django_db
@pytest.mark.parametrize('text,name,is_signed,credit_name', [
    ('Some Artist (signed)', 'Some Artist', True, ''),
    ('Some Artist (signed) (painting)', 'Some Artist', True, 'painting'),
    ('Some Artist (signed as Some (Smiling) Artist)', 'Some Artist', False,
     'signed as Some (Smiling) Artist'),
    ('Some Artist (signed as S. A.', 'Some Artist', False,
     '(signed as S. A.'),
    ('Some Artist [as S. Artiste] (signed as S. A.)', 'S. Artiste', False,
     'signed as S. A.'),
])
def test_story_signature_note_is_migrated_as_before(
  any_edit_story_rev, any_indexer, credit_types, text, name, is_signed,
  credit_name):
    """The other signature notes of a sequence credit migrate as they did."""
    _creator('Some Artist', any_indexer)
    _creator('S. Artiste', any_indexer)
    any_edit_story_rev.script = text

    any_edit_story_rev.migrate_credits()

    credit = any_edit_story_rev.story_credit_revisions.get()
    assert credit.creator.name == name
    assert credit.is_signed == is_signed
    assert credit.signed_as == ''
    assert credit.credit_name == credit_name


@pytest.mark.django_db
def test_note_of_a_migrated_issue_credit_has_no_question_mark(
  issue_revision, any_indexer, credit_types):
    """The note of a migrated issue credit does not take the mark."""
    _creator('Some Editor', any_indexer)
    issue_revision.editing = 'Some Editor (consulting) ?'

    issue_revision.migrate_credits()

    credit = issue_revision.issue_credit_revisions.get()
    assert credit.credit_name == 'consulting'
    assert credit.uncertain
    assert issue_revision.editing == ''


@pytest.mark.django_db
@pytest.mark.parametrize('text,credited_as,credit_name,uncertain', [
    ('Some Editor (credited as Some Other Editor) '
     '(a cura di, senior art designer);',
     'Some Other Editor', 'a cura di, senior art designer', False),
    ('Some Editor (credited as Some Other Editor)',
     'Some Other Editor', 'editor', False),
    ('Some Editor (credited as Some Other Editor) (a cura di) ?',
     'Some Other Editor', 'a cura di', True),
    ('Some Editor (credited as Some Editor) (a cura di)',
     '', 'a cura di', False),
])
def test_issue_credit_written_as_credited_as_is_migrated(
  issue_revision, any_indexer, credit_types, text, credited_as, credit_name,
  uncertain):
    """An editing credit in the form the site shows keeps its parts."""
    _creator('Some Editor', any_indexer)
    issue_revision.editing = text

    issue_revision.migrate_credits()

    credit = issue_revision.issue_credit_revisions.get()
    assert credit.is_credited
    assert credit.credited_as == credited_as
    assert credit.credit_name == credit_name
    assert credit.uncertain == uncertain
    assert issue_revision.editing == ''


@pytest.mark.django_db
@pytest.mark.parametrize('text,credited_as,credit_name,uncertain', [
    ('Some Artist (credited as S. Artiste) (painting)',
     'S. Artiste', 'painting', False),
    ('Some Artist (credited as S. Artiste)', 'S. Artiste', '', False),
    ('Some Artist ? (credited as S. Artiste) (painting)',
     'S. Artiste', 'painting', True),
    ('Some Artist (credited as S. Artiste) (painting) ?',
     'S. Artiste', 'painting', True),
    ('Some Artist (credited as Some Artist)', '', '', False),
])
def test_story_credit_written_as_credited_as_is_migrated(
  any_edit_story_rev, any_indexer, credit_types, text, credited_as,
  credit_name, uncertain):
    """A sequence credit in the form the site shows keeps its parts."""
    _creator('Some Artist', any_indexer)
    any_edit_story_rev.script = text

    any_edit_story_rev.migrate_credits()

    credit = any_edit_story_rev.story_credit_revisions.get()
    assert credit.is_credited
    assert credit.credited_as == credited_as
    assert credit.credit_name == credit_name
    assert credit.uncertain == uncertain
    assert any_edit_story_rev.script == ''


@pytest.mark.django_db
@pytest.mark.parametrize('text,is_credited,credit_name', [
    ('Some Editor (credited)', True, 'editor'),
    ('Some Editor (credited) (managing editor)', True, 'managing editor'),
    ('Some Editor (credited) (managing editor, art director)', True,
     'managing editor, art director'),
    ('Some Editor (credited as Some (Smiling) Editor)', False,
     'credited as Some (Smiling) Editor'),
    ('Some Editor (credited as Some Other Editor', False,
     '(credited as Some Other Editor'),
])
def test_issue_credit_note_is_migrated_as_before(
  issue_revision, any_indexer, credit_types, text, is_credited, credit_name):
    """The other notes of an editing credit migrate as they did."""
    _creator('Some Editor', any_indexer)
    issue_revision.editing = text

    issue_revision.migrate_credits()

    credit = issue_revision.issue_credit_revisions.get()
    assert credit.is_credited == is_credited
    assert credit.credited_as == ''
    assert credit.credit_name == credit_name


@pytest.mark.django_db
@pytest.mark.parametrize('text,is_credited,credit_name', [
    ('Some Artist (credited)', True, ''),
    ('Some Artist (credited) (painting)', True, 'painting'),
    ('Some Artist (credited) (plot, script)', True, 'plot, script'),
    ('Some Artist (credited as Some (Smiling) Artist)', False,
     'credited as Some (Smiling) Artist'),
    ('Some Artist (credited as Some Other Artist', False,
     '(credited as Some Other Artist'),
])
def test_story_credit_note_is_migrated_as_before(
  any_edit_story_rev, any_indexer, credit_types, text, is_credited,
  credit_name):
    """The other notes of a sequence credit migrate as they did."""
    _creator('Some Artist', any_indexer)
    any_edit_story_rev.script = text

    any_edit_story_rev.migrate_credits()

    credit = any_edit_story_rev.story_credit_revisions.get()
    assert credit.is_credited == is_credited
    assert credit.credited_as == ''
    assert credit.credit_name == credit_name


def _press_migrate(client, revision):
    """Press the Migrate button of an issue or a sequence of a change."""
    kind = 'story' if isinstance(revision, StoryRevision) else 'issue'
    changeset = revision.changeset
    changeset.change_type = CTYPES['issue']
    changeset.save()
    changeset.indexer.user_permissions.add(Permission.objects.get(
      codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(changeset.indexer)
    page = reverse('edit', kwargs={'id': changeset.id})
    button = reverse('migrate_%s_revision' % kind,
                     kwargs={'id': revision.id})
    assert 'action="%s"' % button in client.get(page).content.decode()
    assert client.post(button).status_code == 302
    revision.refresh_from_db()
    assert getattr(revision, '%s_credit_revisions' % kind).exists()


@pytest.mark.django_db
@pytest.mark.parametrize('rest,name,description', [
    ('(director de revistas infantiles)', '',
     'director de revistas infantiles'),
    ('(ideas and layouts)', '', 'ideas and layouts'),
    ('(photograph of Some Actor as Some Role)', '',
     'photograph of Some Actor as Some Role'),
    ('(secretary [atlas maps])', '', 'secretary [atlas maps]'),
    ('[atlas maps]', '', '[atlas maps]'),
    ('[as S. Else]', 'S. Else', ''),
    ('[as Lucas Else]', 'Lucas Else', ''),
    ('[as S. Else] (consulting)', 'S. Else', 'consulting'),
    ('[as S. Else] (ideas and layouts)', 'S. Else', 'ideas and layouts'),
    ('(consulting) [as S. Else]', 'S. Else', 'consulting'),
    ('[as S. Else', '', '[as S. Else'),
    ('as S. Else', '', 'as S. Else'),
    ('(as S. Else)', '', 'as S. Else'),
    ('as S. Else]', '', 'as S. Else]'),
    ('painting [as S. Else]', 'S. Else', 'painting'),
    ('(painting [as in the original])', '',
     'painting [as in the original]'),
    ('(painting [as in the original]) [as S. Else]', 'S. Else',
     'painting [as in the original]'),
    ('[as S. Else] (consulting)\nand layouts', 'S. Else',
     '(consulting)\nand layouts'),
])
@pytest.mark.parametrize('field,note', [
    ('issue editing', 'credited'),
    ('script', 'credited'),
    ('script', 'signed'),
])
def test_migrate_button_reads_the_text_after_credited_or_signed(
  any_edit_story_rev, issue_revision, any_indexer, credit_types, client,
  field, note, rest, name, description):
    """
    The square brackets [as X] give the name, the other text stays as the
    description: Credits and Formatting_Documentation in the GCD wiki.
    """
    _creator('Some Person', any_indexer)
    text = 'Some Person (%s) %s' % (note, rest)
    if field == 'issue editing':
        revision, credits = issue_revision, 'issue_credit_revisions'
        field = 'editing'
        # an editing credit without a description gets this one
        description = description or 'editor'
    else:
        revision, credits = any_edit_story_rev, 'story_credit_revisions'
    setattr(revision, field, text)
    revision.save()

    _press_migrate(client, revision)

    credit = getattr(revision, credits).get()
    signed = note == 'signed'
    assert credit.credit_name == description
    assert credit.is_credited == (not signed)
    assert credit.credited_as == ('' if signed else name)
    if revision is any_edit_story_rev:
        assert credit.is_signed == signed
        assert credit.signed_as == (name if signed else '')
    assert getattr(revision, field) == ''


@pytest.mark.django_db
@pytest.mark.parametrize('field', ['script', 'pencils', 'inks', 'colors',
                                   'letters', 'editing'])
def test_migrate_button_keeps_the_description_in_each_sequence_field(
  any_edit_story_rev, any_indexer, credit_types, client, field):
    """Credits next to each other keep their own whole description."""
    _creator('Some Person', any_indexer)
    _creator('Some Other', any_indexer)
    setattr(any_edit_story_rev, field,
            'Some Person (credited) (ideas and layouts); '
            'Some Other (signed) (ideas and layouts)')
    any_edit_story_rev.save()

    _press_migrate(client, any_edit_story_rev)

    credits = any_edit_story_rev.story_credit_revisions.order_by('id')
    assert [(c.creator.name, c.credit_type_id, c.credited_as, c.signed_as,
             c.credit_name) for c in credits] == [
      ('Some Person', CREDIT_TYPES[field], '', '', 'ideas and layouts'),
      ('Some Other', CREDIT_TYPES[field], '', '', 'ideas and layouts')]


@pytest.mark.django_db
def test_signature_after_credited_is_not_the_credited_name(
  any_edit_story_rev, any_indexer, credit_types, client):
    """
    The site shows "(credited) (signed as X)": X is the signature, so it
    stays in the description and is not saved as the credited name.
    """
    _creator('Some Person', any_indexer)
    any_edit_story_rev.pencils = \
        'Some Person (credited) (signed as S. Else)'
    any_edit_story_rev.save()

    _press_migrate(client, any_edit_story_rev)

    credit = any_edit_story_rev.story_credit_revisions.get()
    assert credit.is_credited
    assert credit.credited_as == ''
    assert credit.credit_name == 'signed as S. Else'


@pytest.mark.django_db
def test_signature_in_brackets_keeps_a_second_bracket_text(
  any_edit_story_rev, any_indexer, credit_types, client):
    """
    "[as X]" before "(signed)" is the signature; a second "[as Y]" stays
    in the description, so that neither is lost.
    """
    _creator('Some Person', any_indexer)
    any_edit_story_rev.pencils = \
        'Some Person [as P. Alias] (signed) [as S. Else]'
    any_edit_story_rev.save()

    _press_migrate(client, any_edit_story_rev)

    credit = any_edit_story_rev.story_credit_revisions.get()
    assert credit.creator.name == 'Some Person'
    assert credit.is_signed
    assert credit.signed_as == 'P. Alias'
    assert credit.credit_name == '[as S. Else]'


@pytest.fixture
def same_name_creators(any_indexer):
    """
    Create five creators named 'Some Editor', with the disambiguations
    'comics editor', 'colorist', twice 'letterer' and none, and one
    creator named 'S. Editeur'.
    """
    for disambiguation in ['comics editor', 'colorist', 'letterer',
                           'letterer', '']:
        _creator('Some Editor', any_indexer, disambiguation)
    _creator('S. Editeur', any_indexer)


@pytest.mark.django_db
@pytest.mark.parametrize(
  'text,disambiguation,credited_as,credit_name,uncertain', [
    ('Some Editor [comics editor]', 'comics editor', '', 'editor', False),
    ('Some Editor [Comics Editor]', 'comics editor', '', 'editor', False),
    ('Some Editor [ comics editor ] (managing editor) ?', 'comics editor',
     '', 'managing editor', True),
    ('Some Editor [colorist] (credited as S. E.)', 'colorist', 'S. E.',
     'editor', False),
  ])
def test_issue_credit_with_a_disambiguation_is_migrated(
  issue_revision, same_name_creators, credit_types, text, disambiguation,
  credited_as, credit_name, uncertain):
    """The bracket picks the creator of the name with that disambiguation."""
    issue_revision.editing = text

    issue_revision.migrate_credits()

    assert issue_revision.editing == ''
    credit = issue_revision.issue_credit_revisions.get()
    assert credit.creator.name == 'Some Editor'
    assert credit.creator.creator.disambiguation == disambiguation
    assert credit.credited_as == credited_as
    assert credit.credit_name == credit_name
    assert credit.uncertain == uncertain


@pytest.mark.django_db
@pytest.mark.parametrize(
  'text,disambiguation,is_signed,credit_name,uncertain', [
    ('Some Editor [comics editor]', 'comics editor', False, '', False),
    ('Some Editor [colorist] (signed)', 'colorist', True, '', False),
    ('Some Editor [Colorist] (painting) ?', 'colorist', False, 'painting',
     True),
  ])
def test_story_credit_with_a_disambiguation_is_migrated(
  any_edit_story_rev, same_name_creators, credit_types, text,
  disambiguation, is_signed, credit_name, uncertain):
    """The bracket picks the creator of the name with that disambiguation."""
    any_edit_story_rev.script = text

    any_edit_story_rev.migrate_credits()

    assert any_edit_story_rev.script == ''
    credit = any_edit_story_rev.story_credit_revisions.get()
    assert credit.creator.name == 'Some Editor'
    assert credit.creator.creator.disambiguation == disambiguation
    assert credit.is_signed == is_signed
    assert credit.signed_as == ''
    assert credit.credit_name == credit_name
    assert credit.uncertain == uncertain


@pytest.mark.django_db
@pytest.mark.parametrize('text,credit_name,uncertain', [
    ('Some Editor [colorist] (signed) [as S. Else]', '', False),
    ('Some Editor [colorist] (signed) [as S. Else] (painting)', 'painting',
     False),
    ('Some Editor [colorist] (signed as S. Else)', '', False),
    ('Some Editor [colorist] ? (signed as S. Else) (painting)', 'painting',
     True),
    ('Some Editor [colorist] [as S. Else] (signed)', '', False),
])
def test_signature_after_a_disambiguation_is_read(
  any_edit_story_rev, same_name_creators, credit_types, text, credit_name,
  uncertain):
    """
    A disambiguation does not take the place of the signature:
    "Who's Who form" [as "Credited or signed form"] (signed), Credits in
    the GCD wiki, and "(signed as X)", as the site shows a signature.
    """
    any_edit_story_rev.script = text

    any_edit_story_rev.migrate_credits()

    assert any_edit_story_rev.script == ''
    credit = any_edit_story_rev.story_credit_revisions.get()
    assert credit.creator.name == 'Some Editor'
    assert credit.creator.creator.disambiguation == 'colorist'
    assert credit.is_signed
    assert credit.signed_as == 'S. Else'
    assert credit.credit_name == credit_name
    assert credit.uncertain == uncertain


@pytest.mark.django_db
def test_disambiguation_with_a_parenthesis_is_read(
  any_edit_story_rev, issue_revision, any_indexer, same_name_creators,
  credit_types):
    """The parenthesis of a disambiguation is not the note of a credit."""
    _creator('Some Editor', any_indexer, 'editor (DC)')
    any_edit_story_rev.script = 'Some Editor [editor (DC)]'
    issue_revision.editing = 'Some Editor [editor (DC)]'

    any_edit_story_rev.migrate_credits()
    issue_revision.migrate_credits()

    assert any_edit_story_rev.script == ''
    assert issue_revision.editing == ''
    story_credit = any_edit_story_rev.story_credit_revisions.get()
    issue_credit = issue_revision.issue_credit_revisions.get()
    assert story_credit.creator.creator.disambiguation == 'editor (DC)'
    assert story_credit.credit_name == ''
    assert issue_credit.creator.creator.disambiguation == 'editor (DC)'
    assert issue_credit.credit_name == 'editor'


@pytest.mark.django_db
def test_only_the_whole_name_and_disambiguation_count(
  any_edit_story_rev, issue_revision, any_indexer, same_name_creators,
  credit_types):
    """
    A deleted or ghost name, a longer name and a longer disambiguation do
    not count.
    """
    _creator('Some Editor Jr.', any_indexer, 'colorist')
    _creator('Some Editor', any_indexer, 'lead colorist')
    deleted = _creator('Some Editor', any_indexer, 'colorist')
    CreatorNameDetail.objects.filter(creator=deleted).update(deleted=True)
    ghost = _creator('Some Editor', any_indexer, 'colorist')
    ghost_type, _ = NameType.objects.get_or_create(
      id=12, defaults={'type': 'Ghost Name'})
    CreatorNameDetail.objects.filter(creator=ghost).update(type=ghost_type)
    any_edit_story_rev.script = 'Some Editor [colorist]'
    issue_revision.editing = 'Some Editor [colorist]'

    any_edit_story_rev.migrate_credits()
    issue_revision.migrate_credits()

    assert any_edit_story_rev.script == ''
    assert issue_revision.editing == ''
    for credit in (any_edit_story_rev.story_credit_revisions.get(),
                   issue_revision.issue_credit_revisions.get()):
        assert credit.creator.creator.disambiguation == 'colorist'
        assert credit.creator.creator not in (deleted, ghost)


@pytest.mark.django_db
@pytest.mark.parametrize('text', [
    'Some Editor',
    'Some Editor [letterer]',
    'Some Editor [inker]',
    'Some Editor []',
    'Other Editor [colorist]',
    'Some Editor [colorist',
    'Some Editor [colorist] foo',
    'Some Editor [colorist] [as S. Editeur]',
])
def test_credit_without_one_disambiguated_name_stays_as_text(
  any_edit_story_rev, issue_revision, same_name_creators, credit_types,
  text):
    """A bracket that picks no creator, or two, leaves the text."""
    any_edit_story_rev.script = text
    issue_revision.editing = text

    any_edit_story_rev.migrate_credits()
    issue_revision.migrate_credits()

    assert any_edit_story_rev.script == text
    assert not any_edit_story_rev.story_credit_revisions.exists()
    assert issue_revision.editing == text
    assert not issue_revision.issue_credit_revisions.exists()


@pytest.mark.django_db
def test_disambiguation_of_two_creators_before_as_stays_as_text(
  any_edit_story_rev, issue_revision, any_indexer, same_name_creators,
  credit_types):
    """The name in [as ...] does not choose between two creators."""
    _creator('S. Letterer', any_indexer, 'letterer')
    text = 'Some Editor [letterer] [as S. Letterer]'
    any_edit_story_rev.script = text
    issue_revision.editing = text

    any_edit_story_rev.migrate_credits()
    issue_revision.migrate_credits()

    assert any_edit_story_rev.script == text
    assert issue_revision.editing == text


@pytest.mark.django_db
@pytest.mark.parametrize('field', ['editing', 'script'])
def test_as_name_of_another_creator_with_the_disambiguation_stays_as_text(
  any_edit_story_rev, issue_revision, any_indexer, same_name_creators,
  credit_types, field):
    """The creator in the bracket and the one in [as ...] must be the same."""
    _creator('S. Colorist', any_indexer, 'colorist')
    text = 'Some Editor [colorist] [as S. Colorist]'
    if field == 'editing':
        revision, credits = issue_revision, 'issue_credit_revisions'
    else:
        revision, credits = any_edit_story_rev, 'story_credit_revisions'
    setattr(revision, field, text)

    revision.migrate_credits()

    assert getattr(revision, field) == text
    assert not getattr(revision, credits).exists()


@pytest.mark.django_db
@pytest.mark.parametrize('field', ['editing', 'script'])
def test_as_name_of_the_creator_with_the_disambiguation_is_migrated(
  any_edit_story_rev, issue_revision, any_indexer, same_name_creators,
  credit_types, field):
    """A disambiguation leaves [as ...] to be read as without it."""
    inker = _creator('Some Editor', any_indexer, 'inker')
    CreatorNameDetail.objects.create(creator=inker, name='S. Inker',
                                     sort_name='Inker, S.')
    if field == 'editing':
        revision, credits = issue_revision, 'issue_credit_revisions'
    else:
        revision, credits = any_edit_story_rev, 'story_credit_revisions'
    setattr(revision, field, 'Some Editor [inker] [as S. Inker]')

    revision.migrate_credits()

    assert getattr(revision, field) == ''
    credit = getattr(revision, credits).get()
    assert credit.creator.name == 'S. Inker'
    assert credit.creator.creator == inker


@pytest.mark.django_db
def test_credit_with_as_in_brackets_is_migrated_as_before(
  any_edit_story_rev, issue_revision, same_name_creators, credit_types):
    """A name in [as ...] is still the one credited."""
    any_edit_story_rev.script = 'Some Editor [as S. Editeur]'
    issue_revision.editing = 'Some Editor [as S. Editeur]'

    any_edit_story_rev.migrate_credits()
    issue_revision.migrate_credits()

    story_credit = any_edit_story_rev.story_credit_revisions.get()
    issue_credit = issue_revision.issue_credit_revisions.get()
    assert story_credit.creator.name == 'S. Editeur'
    assert issue_credit.creator.name == 'S. Editeur'
