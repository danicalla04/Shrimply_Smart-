from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('api', '0042_seasondataset')]

    operations = [
        migrations.AddField(model_name='seasondataset', name='all_records', field=models.JSONField(default=list)),
        migrations.AddField(model_name='seasondataset', name='water_days', field=models.JSONField(default=list)),
        migrations.AddField(model_name='seasondataset', name='cost_rows', field=models.JSONField(default=list)),
        migrations.AddField(model_name='seasondataset', name='water_source', field=models.CharField(blank=True, max_length=160)),
        migrations.AddField(model_name='seasondataset', name='cost_source', field=models.CharField(blank=True, max_length=320)),
    ]
