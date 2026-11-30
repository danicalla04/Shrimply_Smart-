"""Import verified historical sensor readings into the normal sensor table."""

import csv
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from api.models import SensorReading, SimulatedSensorReading


DATA_FILE = Path(__file__).resolve().parents[2] / 'data' / 'water_quality_all_20261001_20261130.csv'
CORRECTIONS_FILE = DATA_FILE.with_name('water_quality_ph_corrections.csv')
OLD_SOURCE_FILE = 'water quality.xlsx'
SOURCE_FILE = 'water_quality_all.xlsx'
OLD_WORKBOOK_SOURCES = ['data.xlsx', 'dataofsensor.xlsx', OLD_SOURCE_FILE, SOURCE_FILE]
MANILA = ZoneInfo('Asia/Manila')


def read_source_rows():
    rows = []
    with DATA_FILE.open(newline='', encoding='utf-8') as handle:
        for line_number, row in enumerate(csv.DictReader(handle), start=2):
            try:
                timestamp = datetime.strptime(row['timestamp_pht'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=MANILA)
                temperature = float(row['temperature_c'])
                ph = float(row['ph'])
                turbidity = float(row['turbidity_ntu'])
                tds = int(row['tds_ppm'])
            except (KeyError, TypeError, ValueError) as exc:
                raise CommandError(f'Invalid source row {line_number}: {exc}') from exc
            if not (0 <= temperature <= 45 and 0 <= ph <= 14 and 0 <= turbidity <= 1000 and 0 <= tds <= 100000):
                raise CommandError(f'Out-of-range source row {line_number}')
            rows.append((timestamp, temperature, ph, turbidity, tds))
    if len(rows) != 4887 or len({row[0] for row in rows}) != len(rows):
        raise CommandError('Source row count or timestamps changed; import stopped.')
    return rows


def read_ph_corrections(rows):
    current_ph = {timestamp: ph for timestamp, _, ph, _, _ in rows}
    corrections = {}
    with CORRECTIONS_FILE.open(newline='', encoding='utf-8') as handle:
        for line_number, row in enumerate(csv.DictReader(handle), start=2):
            try:
                timestamp = datetime.strptime(row['timestamp_pht'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=MANILA)
                previous_ph = float(row['previous_ph'])
                corrected_ph = float(row['corrected_ph'])
            except (KeyError, TypeError, ValueError) as exc:
                raise CommandError(f'Invalid correction row {line_number}: {exc}') from exc
            if timestamp in corrections or current_ph.get(timestamp) != corrected_ph:
                raise CommandError(f'Correction row {line_number} does not match the source; import stopped.')
            corrections[timestamp] = previous_ph
    if len(corrections) != 35:
        raise CommandError('Correction row count changed; import stopped.')
    return corrections


class Command(BaseCommand):
    help = 'Import all four water_quality_all.xlsx measurements into sensor history; no historical alerts are generated.'

    def handle(self, *args, **options):
        rows = read_source_rows()
        previous_ph_by_time = read_ph_corrections(rows)
        now = timezone.now()
        due_rows = [row for row in rows if row[0] <= now]
        future_count = len(rows) - len(due_rows)
        timestamps = [row[0] for row in due_rows]

        with transaction.atomic():
            existing = {}
            for reading in SensorReading.objects.filter(timestamp__in=timestamps).order_by('id'):
                existing.setdefault(reading.timestamp, reading)

            to_create = []
            to_update = []
            corrected = 0
            for timestamp, temperature, ph, turbidity, tds in due_rows:
                reading = existing.get(timestamp)
                if reading is None:
                    to_create.append(SensorReading(
                        timestamp=timestamp, temperature=temperature, ph=ph,
                        turbidity=turbidity, tds=tds, source_file=SOURCE_FILE,
                    ))
                else:
                    # Preserve existing device values; fill only missing fields.
                    new_temperature = temperature if reading.temperature is None else reading.temperature
                    new_ph = ph if reading.ph is None else reading.ph
                    new_turbidity = turbidity if reading.turbidity is None else reading.turbidity
                    new_tds = tds if reading.tds is None else reading.tds
                    if (reading.source_file == OLD_SOURCE_FILE and timestamp in previous_ph_by_time
                            and reading.ph == previous_ph_by_time[timestamp]):
                        new_ph = ph
                        corrected += 1
                    if (new_temperature != reading.temperature or new_ph != reading.ph
                            or new_turbidity != reading.turbidity or new_tds != reading.tds):
                        reading.temperature = new_temperature
                        reading.ph = new_ph
                        reading.turbidity = new_turbidity
                        reading.tds = new_tds
                        reading.source_file = SOURCE_FILE
                        to_update.append(reading)

            SensorReading.objects.bulk_create(to_create, batch_size=500)
            SensorReading.objects.bulk_update(to_update, ['temperature', 'ph', 'turbidity', 'tds', 'source_file'], batch_size=500)
            removed, _ = SimulatedSensorReading.objects.filter(source_file__in=OLD_WORKBOOK_SOURCES).delete()

        self.stdout.write(self.style.SUCCESS(
            f'Live sensor history: {len(to_create)} added, {len(to_update)} updated; '
            f'{corrected} earlier pH values corrected; '
            f'{removed} separate workbook rows removed. '
            f'{future_count} future-dated rows skipped (rerun this command later). '
            'Historical alerts were not generated.'
        ))
