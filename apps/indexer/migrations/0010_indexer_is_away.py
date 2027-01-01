from django.db import migrations, models


class Migration(migrations.Migration):
    """Add the flag of an editor who is away."""

    dependencies = [
        ('indexer', '0009_indexer_items_per_page'),
    ]

    operations = [
        migrations.AddField(
            model_name='indexer',
            name='is_away',
            field=models.BooleanField(
              default=False,
              help_text='If checked, the changes this editor reviews go to '
                        'the general queue, now and while the editor is away, '
                        'except those of indexers who are being mentored.'),
        ),
    ]
