from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('gcd', '0078_publisher_sort_name'),
    ]

    operations = [
        migrations.AddField(
            model_name='creatornamedetail',
            name='is_script_official_name',
            field=models.BooleanField(
                default=False, verbose_name='Official Name for Script'),
        ),
    ]
