"""
Adds the revisions of the topics and of their names, so that a topic is
added, changed and deleted with the changes in the queue.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """
    Adds the tables of the topic revisions and of the topic name revisions,
    and the proxy of the topic shown in a preview.
    """

    dependencies = [
        ('gcd', '0079_add_topic'),
        ('oi', '0068_publisherrevision_leading_article'),
        ('stddata', '0003_script'),
        ('taggit', '0006_rename_taggeditem_content_type_object_id_'
                   'taggit_tagg_content_8fc721_idx'),
    ]

    operations = [
        migrations.CreateModel(
            name='PreviewTopic',
            fields=[
            ],
            options={
                'proxy': True,
                'indexes': [],
                'constraints': [],
            },
            bases=('gcd.topic',),
        ),
        migrations.CreateModel(
            name='TopicRevision',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True,
                                        serialize=False, verbose_name='ID')),
                ('deleted', models.BooleanField(db_index=True,
                                                default=False)),
                ('committed', models.BooleanField(db_index=True,
                                                  default=None, null=True)),
                ('created', models.DateTimeField(auto_now_add=True,
                                                 db_index=True)),
                ('modified', models.DateTimeField(auto_now=True,
                                                  db_index=True)),
                ('name', models.CharField(db_index=True, max_length=255)),
                ('disambiguation', models.CharField(
                    blank=True, db_index=True, default='', max_length=255)),
                ('notes', models.TextField(blank=True)),
                ('changeset', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='%(class)ss', to='oi.changeset')),
                ('previous_revision', models.OneToOneField(
                    null=True, on_delete=django.db.models.deletion.CASCADE,
                    related_name='next_revision', to='oi.topicrevision')),
                ('topic', models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.CASCADE,
                    related_name='revisions', to='gcd.topic')),
                ('topic_type', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    to='gcd.topictype')),
            ],
            options={
                'db_table': 'oi_topic_revision',
                'ordering': ['created', '-id'],
            },
        ),
        migrations.CreateModel(
            name='TopicNameDetailRevision',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True,
                                        serialize=False, verbose_name='ID')),
                ('deleted', models.BooleanField(db_index=True,
                                                default=False)),
                ('committed', models.BooleanField(db_index=True,
                                                  default=None, null=True)),
                ('created', models.DateTimeField(auto_now_add=True,
                                                 db_index=True)),
                ('modified', models.DateTimeField(auto_now=True,
                                                  db_index=True)),
                ('is_official_name', models.BooleanField(default=False)),
                ('changeset', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='%(class)ss', to='oi.changeset')),
                ('keyword', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='topic_name_revisions', to='taggit.tag')),
                ('language', models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    to='stddata.language')),
                ('previous_revision', models.OneToOneField(
                    null=True, on_delete=django.db.models.deletion.CASCADE,
                    related_name='next_revision',
                    to='oi.topicnamedetailrevision')),
                ('topic', models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.CASCADE,
                    related_name='name_revisions', to='gcd.topic')),
                ('topic_name_detail', models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.CASCADE,
                    related_name='revisions', to='gcd.topicnamedetail')),
                ('topic_revision', models.ForeignKey(
                    null=True, on_delete=django.db.models.deletion.CASCADE,
                    related_name='topic_name_revisions',
                    to='oi.topicrevision')),
            ],
            options={
                'verbose_name_plural': 'Topic Name Detail Revisions',
                'db_table': 'oi_topic_name_detail_revision',
                'ordering': ['keyword__name', 'id'],
            },
        ),
    ]
