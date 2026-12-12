"""Tests for the command that runs the regular clean-ups."""

from io import StringIO

from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from taggit.models import Tag, TaggedItem


def test_unused_keywords_are_removed(db, django_user_model):
    """A keyword no record uses is deleted, one still in use stays."""
    user = django_user_model.objects.create(username='some_editor')
    used = Tag.objects.create(name='Used Keyword')
    Tag.objects.create(name='Unused Keyword')
    TaggedItem.objects.create(
        tag=used, object_id=user.pk,
        content_type=ContentType.objects.get_for_model(user))
    out = StringIO()

    call_command('regular_tasks', stdout=out)

    assert Tag.objects.filter(name='Used Keyword').exists()
    assert not Tag.objects.filter(name='Unused Keyword').exists()
    assert out.getvalue().splitlines() == [
        "Successfully removed (1, {'taggit.Tag': 1}) orphaned tags"]
