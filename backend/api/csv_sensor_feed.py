"""Dated CSV readings; distinct from packets received from physical sensors."""

import csv
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import SensorReading


CSV_SENSOR_SOURCE = 'water_quality_weather_adjusted_dec02-05_2026.csv'
CSV_SENSOR_PATH = Path(__file__).resolve().parent / 'data' / CSV_SENSOR_SOURCE
MANILA = ZoneInfo('Asia/Manila')
ROW_INTERVAL = timedelta(minutes=8)


def is_csv_sensor_reading(reading):
    return getattr(reading, 'source_file', None) == CSV_SENSOR_SOURCE


def read_csv_sensor_rows(path=CSV_SENSOR_PATH):
    """Validate the complete file before any row is written to the database."""
    rows = []
    with Path(path).open(newline='', encoding='utf-8-sig') as handle:
        reader = csv.DictReader(handle)
        expected = ['timestamp_pht', 'temperature_c', 'ph', 'turbidity_ntu', 'tds_ppm']
        if reader.fieldnames != expected:
            raise ValidationError(f'Unexpected CSV columns: {reader.fieldnames}')
        previous = None
        for line, row in enumerate(reader, start=2):
            try:
                stamp = datetime.strptime(row['timestamp_pht'], '%d/%m/%Y %H:%M').replace(tzinfo=MANILA)
                temperature = float(row['temperature_c'])
                ph = float(row['ph'])
                turbidity = float(row['turbidity_ntu'])
                tds = int(row['tds_ppm'])
            except (TypeError, ValueError, KeyError) as exc:
                raise ValidationError(f'Invalid CSV row {line}: {exc}') from exc
            if previous is not None and stamp - previous != ROW_INTERVAL:
                raise ValidationError(f'Unexpected timestamp interval at CSV row {line}')
            if not (0 <= temperature <= 45 and 0 <= ph <= 14 and 0 <= turbidity <= 1000 and 0 <= tds <= 100000):
                raise ValidationError(f'Out-of-range value at CSV row {line}')
            rows.append((stamp, temperature, ph, turbidity, tds))
            previous = stamp
    if len(rows) != 720:
        raise ValidationError(f'Expected 720 CSV rows, found {len(rows)}')
    return rows


def import_due_csv_sensor_rows(rows, now=None, start_after=None):
    """Insert due readings once, optionally skipping an excluded earlier period."""
    now = now or timezone.now()
    due = [row for row in rows if row[0] <= now and (start_after is None or row[0] > start_after)]
    if not due:
        return 0, sum(row[0] > now for row in rows)
    existing = set(SensorReading.objects.filter(
        timestamp__gte=due[0][0], timestamp__lte=due[-1][0],
    ).values_list('timestamp', flat=True))
    pending = [SensorReading(
        timestamp=stamp, temperature=temperature, ph=ph,
        turbidity=turbidity, tds=tds, source_file=CSV_SENSOR_SOURCE,
    ) for stamp, temperature, ph, turbidity, tds in due if stamp not in existing]
    SensorReading.objects.bulk_create(pending, batch_size=200)
    return len(pending), len(rows) - len(due)
