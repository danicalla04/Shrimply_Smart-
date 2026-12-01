from django.db import migrations


def remove_stale_feeder_alerts(apps, schema_editor):
    Alert = apps.get_model('api', 'Alert')
    # A later, genuinely low (15% or less) ultrasonic sample can create a new
    # feeder_level alert. Old connection and saved-capacity alerts are obsolete.
    Alert.objects.filter(parameter__in=(
        'feeder_connection', 'feeder_capacity', 'feeder_level',
    )).delete()


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0051_tds_multiplicative_offset'),
    ]

    operations = [
        migrations.RunPython(remove_stale_feeder_alerts, migrations.RunPython.noop),
    ]
