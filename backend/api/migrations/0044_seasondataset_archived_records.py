from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0043_seasondataset_extended_sources')]

    operations = [
        migrations.AddField(model_name='seasondataset', name='archived_records', field=models.JSONField(default=list)),
    ]
