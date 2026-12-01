"""Import each December CSV row at its real timestamp, without future rows."""

import time

from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ValidationError

from api.csv_sensor_feed import import_due_csv_sensor_rows, read_csv_sensor_rows


class Command(BaseCommand):
    help = 'Import due Dec 2-5 CSV water readings; --loop keeps checking every 30 seconds.'

    def add_arguments(self, parser):
        parser.add_argument('--loop', action='store_true', help='Keep importing new rows as their times arrive')

    def handle(self, *args, **options):
        try:
            rows = read_csv_sensor_rows()
        except (OSError, ValidationError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f'Validated {len(rows)} CSV rows. Source: Dec 2-5 water-quality CSV.')
        while True:
            added, future = import_due_csv_sensor_rows(rows)
            if added or not options['loop']:
                self.stdout.write(f'Inserted {added} due rows; {future} future rows remain.')
                self.stdout.flush()
            if not options['loop'] or not future:
                return
            time.sleep(30)
