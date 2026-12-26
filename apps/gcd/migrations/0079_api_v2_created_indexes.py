# SPDX-FileCopyrightText: Grand Comics Database contributors
# SPDX-License-Identifier: GPL-3.0-only

"""Add the indexes of the ``created`` filters of the v2 API lists."""

from django.db import migrations, models


class Migration(migrations.Migration):
    """Index ``created`` on stories, issues and reprint links.

    Each browse index, and the one of the ``variant_of`` filter, is
    replaced by one that also holds ``created`` (and ``type`` for
    stories), so that a page and its count are read from the index alone.
    The new one is added first: MySQL needs an index on ``origin_issue``
    for the foreign key of the reprint links at any moment.
    """

    dependencies = [
        ('gcd', '0078_publisher_sort_name'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='story',
            index=models.Index(
                fields=[
                    'deleted',
                    'issue',
                    'sequence_number',
                    'id',
                    'created',
                    'type',
                ],
                name='gcd_story_v2_list_idx',
            ),
        ),
        migrations.AddIndex(
            model_name='story',
            index=models.Index(
                fields=[
                    'deleted',
                    'created',
                    'id',
                ],
                name='gcd_story_v2_created_idx',
            ),
        ),
        migrations.RemoveIndex(
            model_name='story',
            name='gcd_story_v2_browse_idx',
        ),
        migrations.AddIndex(
            model_name='issue',
            index=models.Index(
                fields=[
                    'deleted',
                    'series',
                    'sort_code',
                    'id',
                    'created',
                ],
                name='gcd_issue_v2_list_idx',
            ),
        ),
        migrations.AddIndex(
            model_name='issue',
            index=models.Index(
                fields=[
                    'deleted',
                    'created',
                    'id',
                ],
                name='gcd_issue_v2_created_idx',
            ),
        ),
        migrations.AddIndex(
            model_name='issue',
            index=models.Index(
                fields=[
                    'deleted',
                    'variant_of',
                    'sort_code',
                    'id',
                    'created',
                ],
                name='gcd_issue_v2_variant_list_idx',
            ),
        ),
        migrations.RemoveIndex(
            model_name='issue',
            name='gcd_issue_v2_browse_idx',
        ),
        migrations.RemoveIndex(
            model_name='issue',
            name='gcd_issue_v2_variant_idx',
        ),
        migrations.AddIndex(
            model_name='reprint',
            index=models.Index(
                fields=[
                    'origin_issue',
                    'target_issue',
                    'id',
                    'created',
                ],
                name='gcd_reprint_v2_list_idx',
            ),
        ),
        migrations.AddIndex(
            model_name='reprint',
            index=models.Index(
                fields=[
                    'created',
                    'id',
                ],
                name='gcd_reprint_v2_created_idx',
            ),
        ),
        migrations.RemoveIndex(
            model_name='reprint',
            name='gcd_reprint_v2_browse_idx',
        ),
    ]
