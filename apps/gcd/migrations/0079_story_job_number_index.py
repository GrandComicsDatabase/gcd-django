from django.db import migrations, models


class Migration(migrations.Migration):
    """
    Index for the search by job number, which looks for a text anywhere
    in the number:

        Story.objects.filter(job_number__gt='',
                             job_number__icontains=number)
                     .order_by().values_list('id', flat=True)

    Without it, MySQL reads every row of the table. With it, MySQL reads
    only the entries of the index that hold a number.
    """

    dependencies = [
        ('gcd', '0079_api_v2_created_indexes'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='story',
            index=models.Index(
                fields=['job_number'],
                name='gcd_story_job_number_idx',
            ),
        ),
    ]
