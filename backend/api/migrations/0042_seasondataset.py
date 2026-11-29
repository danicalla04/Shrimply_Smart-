from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('api', '0041_feedinglog_is_manual_entry')]

    operations = [
        migrations.CreateModel(
            name='SeasonDataset',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('batch_number', models.PositiveSmallIntegerField()),
                ('feeding_days', models.JSONField(default=list)),
                ('sampling_rows', models.JSONField(default=list)),
                ('feeding_source', models.CharField(blank=True, max_length=160)),
                ('sampling_source', models.CharField(blank=True, max_length=160)),
                ('imported_at', models.DateTimeField(auto_now=True)),
                ('season', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='source_dataset', to='api.season')),
            ],
        ),
    ]
