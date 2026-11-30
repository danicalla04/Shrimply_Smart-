from django.db import migrations


def set_neutral_tds_multiplier(apps, schema_editor):
    SensorCalibration = apps.get_model('api', 'SensorCalibration')
    SensorCalibration.objects.filter(parameter='tds', offset=0).update(offset=1)


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0050_preserve_sensor_reading_timestamps'),
    ]

    operations = [
        migrations.RunPython(set_neutral_tds_multiplier, migrations.RunPython.noop),
    ]
