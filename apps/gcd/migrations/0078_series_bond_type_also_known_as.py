from django.db import migrations


ALSO_KNOWN_AS = 8


def add_also_known_as_type(apps, schema_editor):
    """
    Add the series bond type for one issue that is also known as an issue
    of another series. It is offered in the Bond type menu of the series
    bond editing and shown in the Tracking box of both series.
    """
    series_bond_type = apps.get_model('gcd', 'SeriesBondType')
    series_bond_type.objects.using(schema_editor.connection.alias)\
        .get_or_create(
            id=ALSO_KNOWN_AS,
            defaults={
                'name': 'issue_also_known_as',
                'description': 'Tracks an issue that is also known as an '
                               'issue of another series.',
                'notes': 'One issue only, the numbering does not continue '
                         'from it.',
            })


class Migration(migrations.Migration):

    dependencies = [
        ('gcd', '0076_story_issue_longest_index'),
    ]

    operations = [
        migrations.RunPython(add_also_known_as_type,
                             migrations.RunPython.noop),
    ]
