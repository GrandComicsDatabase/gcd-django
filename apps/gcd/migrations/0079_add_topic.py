"""
Adds the tables of the topic types, the topics and their names, and loads
the topic types.
"""

import django.db.models.deletion
from django.core.management import call_command
from django.db import migrations, models


def load_topic_types(apps, schema_editor):
    """
    Loads the topic types that an editor chooses from for a topic, unless
    the table already has rows.
    """
    if not apps.get_model('gcd', 'TopicType').objects.exists():
        call_command('loaddata', 'topictype')


class Migration(migrations.Migration):
    """
    Adds the tables of the topic types, the topics and their names, and
    loads the topic types.
    """

    dependencies = [
        ('gcd', '0076_story_issue_longest_index'),
        ('stddata', '0003_script'),
        ('taggit', '0006_rename_taggeditem_content_type_object_id_'
                   'taggit_tagg_content_8fc721_idx'),
    ]

    operations = [
        migrations.CreateModel(
            name='TopicType',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True,
                                        serialize=False, verbose_name='ID')),
                ('name', models.CharField(db_index=True, max_length=255)),
                ('question', models.IntegerField(
                    choices=[(1, 'What is the story about?'),
                             (2, 'Where is the story set?'),
                             (3, 'When is the story set?'),
                             (4, 'Who is the comic for?'),
                             (5, 'What kind of comic is it?')])),
            ],
            options={
                'db_table': 'gcd_topic_type',
                'ordering': ('id',),
            },
        ),
        migrations.CreateModel(
            name='Topic',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True,
                                        serialize=False, verbose_name='ID')),
                ('created', models.DateTimeField(auto_now_add=True)),
                ('modified', models.DateTimeField(auto_now=True,
                                                  db_index=True)),
                ('deleted', models.BooleanField(db_index=True,
                                                default=False)),
                ('name', models.CharField(db_index=True, max_length=255)),
                ('disambiguation', models.CharField(
                    blank=True, db_index=True, default='', max_length=255)),
                ('notes', models.TextField(blank=True)),
                ('topic_type', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.CASCADE,
                    to='gcd.topictype')),
            ],
            options={
                'verbose_name_plural': 'Topics',
                'db_table': 'gcd_topic',
                'ordering': ('name', 'disambiguation', 'id'),
            },
        ),
        migrations.CreateModel(
            name='TopicNameDetail',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True,
                                        serialize=False, verbose_name='ID')),
                ('created', models.DateTimeField(auto_now_add=True)),
                ('modified', models.DateTimeField(auto_now=True,
                                                  db_index=True)),
                ('deleted', models.BooleanField(db_index=True,
                                                default=False)),
                ('is_official_name', models.BooleanField(default=False)),
                ('keyword', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='topic_names', to='taggit.tag')),
                ('language', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.CASCADE,
                    to='stddata.language')),
                ('topic', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='topic_names', to='gcd.topic')),
            ],
            options={
                'verbose_name_plural': 'Topic Name Details',
                'db_table': 'gcd_topic_name_detail',
                'ordering': ('keyword__name', 'id'),
            },
        ),
        migrations.RunPython(load_topic_types, migrations.RunPython.noop),
    ]
