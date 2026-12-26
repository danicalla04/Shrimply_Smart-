import gzip
import json
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from api.models import (
    ActivityLog, Alert, Feeder, FeederTelemetry, FeedingLog, Report,
    Season, SeasonDataset, SeasonHistory, SensorReading,
    SimulatedSensorReading, WeatherCache,
)


SOURCE = Path(__file__).resolve().parent / 'data' / 'season_records.json'
MANILA = ZoneInfo('Asia/Manila')


class CloseBatch16Tests(TestCase):
    def setUp(self):
        source = json.loads(SOURCE.read_text(encoding='utf-8'))['16']
        self.season = Season.objects.create(
            name='Batch 16', start_date=date(2026, 9, 18), is_active=True,
            total_harvest_kg=7586,
        )
        self.dataset = SeasonDataset.objects.create(
            season=self.season, batch_number=16, cost_rows=source['cost_rows'],
            feeding_days=[
                {'date': '2026-12-04', 'total_feed_kg': 1},
                {'date': '2026-12-05', 'total_feed_kg': 2},
            ],
            all_records=[{'date': '2026-12-05', 'record_type': 'Daily'}] + source['cost_rows'],
        )
        self.before = datetime(2026, 12, 4, 23, 59, tzinfo=MANILA)
        self.after = datetime(2026, 12, 5, 0, 0, tzinfo=MANILA)
        SensorReading.objects.create(timestamp=self.before, temperature=29)
        SensorReading.objects.create(timestamp=self.after, temperature=30)
        SimulatedSensorReading.objects.create(timestamp=self.after, temperature=30, ph=8)
        self.feeder = Feeder.objects.create(auto_enabled=True, next_feed_at=self.after)
        FeedingLog.objects.create(
            feeder=self.feeder, timestamp=self.after, portion_grams=100,
            capacity_before=1000, capacity_after=900,
        )
        FeederTelemetry.objects.create(timestamp=self.after, motor_state='OFF')
        Alert.objects.create(parameter='temperature', severity='warning',
                             message='Preserved alert')

    def test_backup_and_cleanup_preserve_pre_cutoff_and_other_modules(self):
        with TemporaryDirectory() as folder:
            call_command('close_batch16_dec4', dry_run=True, backup_dir=folder, verbosity=0)
            self.assertEqual(SensorReading.objects.count(), 2)
            self.assertFalse(list(Path(folder).glob('*.gz')))
            call_command('close_batch16_dec4', backup_dir=folder, verbosity=0)
            backups = list(Path(folder).glob('*.json.gz'))
            self.assertEqual(len(backups), 1)
            with gzip.open(backups[0], 'rt', encoding='utf-8') as handle:
                backup = json.load(handle)
            self.assertTrue(any(row['model'] == 'api.sensorreading' and
                                row['fields']['temperature'] == 30 for row in backup))

            self.season.refresh_from_db()
            self.dataset.refresh_from_db()
            self.feeder.refresh_from_db()
            self.assertEqual(self.season.end_date, date(2026, 12, 4))
            self.assertFalse(self.season.is_active)
            self.assertEqual(self.season.total_harvest_kg, 7586)
            self.assertEqual(len(self.dataset.feeding_days), 1)
            self.assertEqual(self.dataset.feeding_days[0]['date'], '2026-12-04')
            self.assertEqual(len(self.dataset.cost_rows), 28)
            self.assertEqual(SensorReading.objects.count(), 1)
            self.assertEqual(SimulatedSensorReading.objects.count(), 0)
            self.assertEqual(FeedingLog.objects.count(), 0)
            self.assertEqual(FeederTelemetry.objects.count(), 0)
            self.assertFalse(self.feeder.auto_enabled)
            self.assertIsNone(self.feeder.next_feed_at)
            self.assertEqual(Alert.objects.count(), 1)
            self.assertEqual(SeasonHistory.objects.get(season_name='Batch 16').end_date,
                             date(2026, 12, 4))

            call_command('close_batch16_dec4', backup_dir=folder, verbosity=0)
            self.assertEqual(len(list(Path(folder).glob('*.json.gz'))), 1)

    def test_newer_batch_prevents_shared_sensor_cleanup(self):
        Season.objects.create(name='Batch 17', start_date=date(2026, 12, 5), is_active=True)
        with TemporaryDirectory() as folder, self.assertRaises(CommandError):
            call_command('close_batch16_dec4', backup_dir=folder, verbosity=0)
        self.assertEqual(SensorReading.objects.count(), 2)
        self.season.refresh_from_db()
        self.assertTrue(self.season.is_active)

    def test_unstopped_feeder_run_prevents_telemetry_deletion(self):
        FeederTelemetry.objects.create(
            motor_state='ON', run_started_at=self.after, run_seconds=60,
        )
        with TemporaryDirectory() as folder, self.assertRaises(CommandError):
            call_command('close_batch16_dec4', backup_dir=folder, verbosity=0)
        self.assertEqual(FeederTelemetry.objects.count(), 2)

    def test_later_off_command_supersedes_old_manual_on(self):
        FeederTelemetry.objects.create(
            device_id='web-control', motor_state='ON', run_started_at=self.after,
        )
        FeederTelemetry.objects.create(
            device_id='web-control', motor_state='OFF', run_stopped_at=self.after,
        )
        with TemporaryDirectory() as folder:
            call_command('close_batch16_dec4', backup_dir=folder, verbosity=0)
        self.assertEqual(FeederTelemetry.objects.count(), 0)

    def test_force_clears_stale_on_command_when_newer_state_is_off(self):
        FeederTelemetry.objects.create(
            device_id='web-control', motor_state='ON', run_started_at=self.after,
        )
        FeederTelemetry.objects.create(
            device_id='wemos-hardware', motor_state='OFF', run_stopped_at=self.after,
        )
        with TemporaryDirectory() as folder:
            with self.assertRaises(CommandError):
                call_command('close_batch16_dec4', backup_dir=folder, verbosity=0)
            call_command('close_batch16_dec4', force_feeder_state=True,
                         backup_dir=folder, verbosity=0)
        self.assertEqual(FeederTelemetry.objects.count(), 0)

    def test_force_still_rejects_latest_on_state(self):
        FeederTelemetry.objects.create(device_id='wemos-hardware', motor_state='ON')
        with TemporaryDirectory() as folder, self.assertRaises(CommandError):
            call_command('close_batch16_dec4', force_feeder_state=True,
                         backup_dir=folder, verbosity=0)
        self.assertEqual(FeederTelemetry.objects.count(), 2)

    def test_all_app_records_option_removes_later_alerts_reports_weather_and_audit(self):
        WeatherCache.objects.create(city='Calapan', data={'weather': 'rain'})
        Report.objects.create(title='Later report', start_date=self.after, end_date=self.after)
        ActivityLog.objects.create(username='admin', action='visit', resource='dashboard')
        with TemporaryDirectory() as folder:
            call_command('close_batch16_dec4', all_app_records=True,
                         backup_dir=folder, verbosity=0)
            with gzip.open(next(Path(folder).glob('*.json.gz')), 'rt', encoding='utf-8') as handle:
                backed_up_models = {row['model'] for row in json.load(handle)}
            self.assertIn('api.report', backed_up_models)
            self.assertIn('api.activitylog', backed_up_models)
        self.assertEqual(Alert.objects.count(), 0)
        self.assertEqual(WeatherCache.objects.count(), 0)
        self.assertEqual(Report.objects.count(), 0)
        self.assertEqual(ActivityLog.objects.count(), 0)
