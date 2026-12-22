from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):
    """Adds to each collection item the time up to which its collector
    knows the variants of its issue; existing items get the time of the
    migration, so only variants added after it are named as new."""

    dependencies = [
        ('mycomics', '0012_collection_share_key'),
    ]

    operations = [
        migrations.AddField(
            model_name='collectionitem',
            name='variants_checked',
            field=models.DateTimeField(
                default=django.utils.timezone.now, editable=False,
                help_text='Time up to which the collector knows the '
                          'variants of the issue.'),
        ),
    ]
