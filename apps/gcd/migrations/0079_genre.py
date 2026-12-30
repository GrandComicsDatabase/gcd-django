from django.core.management import call_command
from django.db import migrations, models
import django.db.models.deletion


def load_genres(apps, schema_editor):
    """Fill the two tables with the genres and their names."""
    for model in ('Genre', 'GenreName'):
        if not apps.get_model('gcd', model).objects.exists():
            call_command('loaddata', model.lower())


class Migration(migrations.Migration):

    dependencies = [
        ('gcd', '0078_publisher_sort_name'),
        ('stddata', '0003_script'),
    ]

    operations = [
        migrations.CreateModel(
            name='Genre',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(max_length=50, unique=True)),
                ('sort_code', models.IntegerField(unique=True)),
                ('description', models.TextField(blank=True)),
                ('parent', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='children', to='gcd.genre')),
            ],
            options={
                'db_table': 'gcd_genre',
                'ordering': ['sort_code'],
            },
        ),
        migrations.CreateModel(
            name='GenreName',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=255)),
                ('genre', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='names', to='gcd.genre')),
                ('language', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='stddata.language')),
            ],
            options={
                'db_table': 'gcd_genre_name',
                'unique_together': {('genre', 'language')},
            },
        ),
        migrations.RunPython(load_genres, migrations.RunPython.noop),
    ]
