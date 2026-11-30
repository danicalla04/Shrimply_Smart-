"""Import workbook readings without touching live sensors."""

import csv
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api.models import SimulatedSensorReading


DATA_FILE = Path(__file__).resolve().parents[2] / 'data' / 'water_quality_temperature_ph_20261001_20261130.csv'
MANILA = ZoneInfo('Asia/Manila')
SOURCE_FILE = 'water quality.xlsx'
WORKBOOK_SOURCES = ['data.xlsx', 'dataofsensor.xlsx', SOURCE_FILE]


class Command(BaseCommand):
    help = 'Import workbook temperature/pH data into its own table; live alerts are unaffected.'

    def add_arguments(self, parser):
        parser.add_argument('--delete', action='store_true', help='Remove only the imported test readings.')
        parser.add_argument('--replace', action='store_true', help='Replace the earlier workbook import with water quality.xlsx.')

    def handle(self, *args, **options):
        if options['delete']:
            count, _ = SimulatedSensorReading.objects.filter(source_file__in=WORKBOOK_SOURCES).delete()
            self.stdout.write(self.style.SUCCESS(f'Removed {count} workbook readings.'))
            return

        readings = []
        with DATA_FILE.open(newline='', encoding='utf-8') as handle:
            for row in csv.DictReader(handle):
                try:
                    timestamp = datetime.strptime(row['timestamp_pht'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=MANILA)
                    temperature = float(row['temperature_c'])
                    ph = float(row['ph'])
                except (KeyError, TypeError, ValueError) as exc:
                    raise CommandError(f'Invalid source row {len(readings) + 2}: {exc}') from exc
                if not (0 <= temperature <= 45 and 0 <= ph <= 14):
                    raise CommandError(f'Out-of-range source row {len(readings) + 2}')
                readings.append(SimulatedSensorReading(
                    timestamp=timestamp, temperature=temperature, ph=ph, source_file=SOURCE_FILE,
                ))
        if len(readings) != 4887 or len({row.timestamp for row in readings}) != len(readings):
            raise CommandError('Source row count or timestamps changed; import stopped.')
        with transaction.atomic():
            if options['replace']:
                SimulatedSensorReading.objects.filter(source_file__in=WORKBOOK_SOURCES).delete()
            SimulatedSensorReading.objects.bulk_create(readings, batch_size=500, ignore_conflicts=True)
        count = SimulatedSensorReading.objects.filter(source_file=SOURCE_FILE).count()
        self.stdout.write(self.style.SUCCESS(
            f'Workbook temperature/pH readings available: {count}. Live sensors and alerts were not changed.'
        ))
