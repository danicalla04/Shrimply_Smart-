from datetime import datetime
from zoneinfo import ZoneInfo

from django.test import TestCase

from .csv_sensor_feed import CSV_SENSOR_SOURCE, import_due_csv_sensor_rows, read_csv_sensor_rows
from .models import SensorReading


class DecemberCsvSensorFeedTests(TestCase):
    def test_imports_only_due_rows_and_can_be_rerun(self):
        rows = read_csv_sensor_rows()
        self.assertEqual(len(rows), 720)
        now = datetime(2026, 12, 2, 0, 16, tzinfo=ZoneInfo('Asia/Manila'))
        added, future = import_due_csv_sensor_rows(rows, now=now)
        self.assertEqual((added, future), (3, 717))
        self.assertEqual(SensorReading.objects.filter(source_file=CSV_SENSOR_SOURCE).count(), 3)
        self.assertEqual(SensorReading.objects.first().temperature, 26.6)
        self.assertEqual(import_due_csv_sensor_rows(rows, now=now), (0, 717))

    def test_keeps_existing_physical_reading_at_same_timestamp(self):
        rows = read_csv_sensor_rows()
        SensorReading.objects.create(timestamp=rows[0][0], temperature=29.0, ph=7.0)
        now = datetime(2026, 12, 2, 0, 0, tzinfo=ZoneInfo('Asia/Manila'))
        self.assertEqual(import_due_csv_sensor_rows(rows, now=now), (0, 719))
        self.assertEqual(SensorReading.objects.count(), 1)
        self.assertIsNone(SensorReading.objects.first().source_file)

    def test_excluded_earlier_rows_are_not_reimported(self):
        rows = read_csv_sensor_rows()
        cutoff = datetime(2026, 12, 2, 16, 34, tzinfo=ZoneInfo('Asia/Manila'))
        now = datetime(2026, 12, 2, 16, 40, tzinfo=ZoneInfo('Asia/Manila'))
        added, _future = import_due_csv_sensor_rows(rows, now=now, start_after=cutoff)
        self.assertEqual(added, 1)
        self.assertEqual(SensorReading.objects.count(), 1)
        self.assertEqual(SensorReading.objects.first().timestamp, now)
        self.assertEqual(import_due_csv_sensor_rows(rows, now=now, start_after=cutoff)[0], 0)
