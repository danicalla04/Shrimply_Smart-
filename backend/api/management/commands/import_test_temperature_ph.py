"""Import the clearly identified test workbook without touching live sensors."""

import csv
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api.models import SimulatedSensorReading


DATA_FILE = Path(__file__).resolve().parents[2] / 'data' / 'dataofsensor_temperature_ph_20261001_20261130.csv'
MANILA = ZoneInfo('Asia/Manila')


class Command(BaseCommand):
    help = 'Import test temperature/pH data into its own table; live alerts are unaffected.'

    def add_arguments(self, parser):
        parser.add_argument('--delete', action='store_true', help='Remove only the imported test readings.')

    def handle(self, *args, **options):
        if options['delete']:
            count, _ = SimulatedSensorReading.objects.filter(source_file__in=['data.xlsx', 'dataofsensor.xlsx']).delete()
            self.stdout.write(self.style.SUCCESS(f'Removed {count} test readings.'))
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
                    timestamp=timestamp, temperature=temperature, ph=ph, source_file='dataofsensor.xlsx',
                ))
        if len(readings) != 10049 or len({row.timestamp for row in readings}) != len(readings):
            raise CommandError('Source row count or timestamps changed; import stopped.')
        with transaction.atomic():
            SimulatedSensorReading.objects.bulk_create(readings, batch_size=500, ignore_conflicts=True)
            SimulatedSensorReading.objects.filter(source_file='data.xlsx').update(source_file='dataofsensor.xlsx')
        count = SimulatedSensorReading.objects.filter(source_file='dataofsensor.xlsx').count()
        self.stdout.write(self.style.SUCCESS(
            f'Test temperature/pH readings available: {count}. Live sensors and alerts were not changed.'
        ))
