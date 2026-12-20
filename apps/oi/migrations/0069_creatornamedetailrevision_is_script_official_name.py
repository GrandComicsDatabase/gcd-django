from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('oi', '0068_publisherrevision_leading_article'),
    ]

    operations = [
        migrations.AddField(
            model_name='creatornamedetailrevision',
            name='is_script_official_name',
            field=models.BooleanField(
                default=False, verbose_name='Official Name for Script'),
        ),
    ]
