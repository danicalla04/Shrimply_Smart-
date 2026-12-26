"""Back up and replace Ponds seasons with the fifteen source batches."""

import json
import os
from collections import Counter
from datetime import date
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from api.models import Season, SeasonDataset, SeasonHistory
from .import_season_dataset import DATA_FILE, start_date_for


class Command(BaseCommand):
    help = 'Back up Ponds history, then replace it with Batch 1 through Batch 16'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--backup-dir', default=str(Path(__file__).resolve().parents[3] / 'season_backups'))

    def handle(self, *args, **options):
        data = json.loads(DATA_FILE.read_text(encoding='utf-8'))
        if set(data) != {str(n) for n in range(1, 17)}:
            raise CommandError('Source package must contain exactly Batch 1 through Batch 16')
        starts = {n: start_date_for(data[str(n)]) for n in range(1, 17)}
        existing = list(Season.objects.values_list('name', flat=True))
        self.stdout.write(f'Existing Ponds seasons: {len(existing)} ({", ".join(existing)})')
        self.stdout.write('Replacement: Batch 1 through Batch 16; Batch 16 completed 2026-12-04')
        self.stdout.write(f'Source rows: {sum(len(v["feeding_days"]) for v in data.values())} feeding days; '
                          f'{sum(len(v["sampling_rows"]) for v in data.values())} samples')
        if options['dry_run']:
            return

        backup_dir = Path(options['backup_dir'])
        backup_dir.mkdir(parents=True, exist_ok=True)
        filename = f'pond-seasons-{timezone.localtime():%Y%m%d-%H%M%S}.json'
        backup = backup_dir / filename
        try:
            descriptor = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
                call_command('dumpdata', 'api.Season', 'api.SeasonDataset',
                             'api.HarvestEntry', 'api.SeasonHistory',
                             'api.DailyGrowthMetric', 'api.GrowthPrediction',
                             stdout=handle, verbosity=0)
        except Exception as exc:
            backup.unlink(missing_ok=True)
            raise CommandError(f'Backup failed; Ponds data was not changed: {exc}') from exc
        self.stdout.write(f'Backup saved: {backup}')

        with transaction.atomic():
            SeasonHistory.objects.all().delete()
            Season.objects.all().delete()
            for number in range(1, 17):
                batch = data[str(number)]
                samples = sorted(batch['sampling_rows'],
                                 key=lambda row: (row.get('sample_date') is None, row.get('sample_date') or '9999',
                                                  int(row['doc']) if row.get('doc') else 0))
                feeding = sorted(batch['feeding_days'], key=lambda row: (row.get('date') or '9999', row.get('doc') or 0))
                dates = [date.fromisoformat(row['sample_date']) for row in samples if row.get('sample_date')]
                dates += [date.fromisoformat(row['date']) for row in feeding if row.get('date')]
                end_date = max(dates) if dates else starts[number]
                stocks = [int(float(row['stocked_pcs'])) for row in samples
                          if row.get('stocked_pcs') and 0 < float(row['stocked_pcs']) <= 1000000]
                weights = [(int(row['doc']), float(row['abw_g'])) for row in samples
                           if row.get('doc') and row.get('abw_g') and 0 < float(row['abw_g']) <= 50]
                stock = Counter(stocks).most_common(1)[0][0] if stocks else 0
                season = Season.objects.create(
                    name=f'Batch {number}', start_date=starts[number],
                    end_date=(None if number == 16 and not batch.get('end_date') else
                              date.fromisoformat(batch['end_date']) if batch.get('end_date') else end_date),
                    is_active=number == 16 and not batch.get('end_date'),
                    initial_shrimp_quantity=stock,
                    current_shrimp_quantity=batch.get('final_shrimp_quantity') or stock,
                    average_shrimp_weight_grams=max(weights)[1] if weights else 0,
                    notes=f'Imported from source Batch {number}. Sampling dates marked estimated or conflicting require review.',
                )
                SeasonDataset.objects.create(
                    season=season, batch_number=number,
                    feeding_days=feeding, sampling_rows=samples,
                    all_records=batch.get('all_records', []),
                    archived_records=batch.get('archived_records', []),
                    water_days=batch.get('water_days', []),
                    cost_rows=batch.get('cost_rows', []),
                    feeding_source=batch['feeding_source'][:160],
                    sampling_source=batch['sampling_source'][:160],
                    water_source=batch.get('water_source', '')[:160],
                    cost_source=batch.get('cost_source', '')[:320],
                )
                season.recompute_totals()
        self.stdout.write(self.style.SUCCESS('Ponds now contains Batch 1 through Batch 16.'))
