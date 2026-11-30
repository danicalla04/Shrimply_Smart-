"""Show source-backed Batch 16 feed dates in Activity History with clear provenance."""

import json
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api.models import ActivityLog
from api.permissions import user_privileges


DATA_FILE = Path(__file__).resolve().parents[2] / 'data' / 'season_records.json'
BATCH = 'mark-batch16-historical-feeding'
MANILA = ZoneInfo('Asia/Manila')
FEED_TIMES = (
    ('06:00_kg', time(6, 0)), ('09:30_kg', time(9, 30)),
    ('13:00_kg', time(13, 0)), ('16:30_kg', time(16, 30)),
    ('19:00_kg', time(19, 0)),
)


class Command(BaseCommand):
    help = ('Add removable, source-backed feeding history for the latter half of Batch 16. '
            'Times are workbook feeding slots, not website login times.')

    def add_arguments(self, parser):
        parser.add_argument('--delete', action='store_true', help='Remove only these imported historical entries.')

    def handle(self, *args, **options):
        if options['delete']:
            count, _ = ActivityLog.objects.filter(test_batch=BATCH).delete()
            self.stdout.write(self.style.SUCCESS(f'Removed {count} imported Batch 16 feeding entries.'))
            return

        mark = User.objects.filter(username__iexact='mark.royan').first()
        if mark is None:
            raise CommandError('mark.royan account was not found. No entries were added.')
        rows = json.loads(DATA_FILE.read_text(encoding='utf-8'))['16']['feeding_days']
        rows = sorted((row for row in rows if row.get('date') and row.get('doc')),
                      key=lambda row: int(row['doc']))
        latter_half = rows[len(rows) // 2:]
        with transaction.atomic():
            if ActivityLog.objects.filter(test_batch=BATCH).exists():
                self.stdout.write('Batch 16 historical feeding entries already exist; no duplicates added.')
                return
            count = 0
            for row in latter_half:
                slots = [(field, clock, float(row.get(field) or 0)) for field, clock in FEED_TIMES]
                used_slots = [slot for slot in slots if slot[2] > 0]
                if not used_slots:
                    continue
                field, clock, _ = max(used_slots, key=lambda slot: slot[2])
                feed_date = row['date']
                log = ActivityLog.objects.create(
                    actor=mark, username=mark.username, privileges=user_privileges(mark),
                    action='historical', resource='historical feeding',
                    record_id=f'batch16:{feed_date}',
                    record_label=f'Batch 16 workbook feed on {feed_date}',
                    changes=[
                        {'field': 'feed_date', 'before': None, 'after': feed_date},
                        {'field': 'doc', 'before': None, 'after': row['doc']},
                        {'field': 'total_feed_kg', 'before': None, 'after': row.get('total_feed_kg')},
                        {'field': 'time_source', 'before': None, 'after': f'{field} workbook feeding slot'},
                        {'field': 'source_file', 'before': None, 'after': row.get('source_file')},
                        {'field': 'attribution', 'before': None,
                         'after': 'Mark Royan credited by project request; this is not a website login or edit event'},
                    ],
                    test_batch=BATCH,
                )
                ActivityLog.objects.filter(pk=log.pk).update(
                    occurred_at=datetime.combine(datetime.fromisoformat(feed_date).date(), clock, tzinfo=MANILA),
                )
                count += 1
        self.stdout.write(self.style.SUCCESS(
            f'Added {count} source-backed Batch 16 feed records for mark.royan. '
            'The timestamps come from workbook feeding slots, not website login times.'
        ))
