"""Link source backed sampling and daily feeding rows to pond seasons."""

import json
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api.models import Season, SeasonDataset


DATA_FILE = Path(__file__).resolve().parents[2] / 'data' / 'season_records.json'


def start_date_for(batch):
    if batch.get('start_date'):
        return date.fromisoformat(batch['start_date'])
    days = batch['feeding_days']
    if days:
        first = min(days, key=lambda row: row['doc'])
        return date.fromisoformat(first['date']) - timedelta(days=first['doc'] - 1)
    estimates = []
    for row in batch['sampling_rows']:
        if row.get('sample_date') and row.get('doc') and row.get('date_status') == 'accepted':
            estimates.append(date.fromisoformat(row['sample_date']) - timedelta(days=int(row['doc']) - 1))
    if not estimates:
        for row in batch['sampling_rows']:
            if row.get('sample_date') and row.get('doc'):
                estimates.append(date.fromisoformat(row['sample_date']) - timedelta(days=int(row['doc']) - 1))
    if not estimates:
        raise CommandError('Cannot determine a start date for a source batch')
    return Counter(estimates).most_common(1)[0][0]


class Command(BaseCommand):
    help = 'Import source backed feeding and sampling data without deleting existing seasons'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        data = json.loads(DATA_FILE.read_text(encoding='utf-8'))
        if (not options['dry_run'] and '16' in data and
                SeasonDataset.objects.filter(batch_number=15, season__is_active=True).exists() and
                not SeasonDataset.objects.filter(batch_number=16).exists()):
            raise CommandError('Active Batch 15 needs to be moved to Batch 16 first; run split_batch15_into_batch16')
        for number in range(1, 17):
            batch = data[str(number)]
            start = start_date_for(batch)
            dataset_match = SeasonDataset.objects.filter(batch_number=number).select_related('season').first()
            if dataset_match:
                season = dataset_match.season
            else:
                candidates = [s for s in Season.objects.all() if abs((s.start_date - start).days) <= 2]
                if len(candidates) > 1:
                    raise CommandError(f'Batch {number}: multiple seasons near {start}; resolve manually')
                season = candidates[0] if candidates else None
                named = Season.objects.filter(name__iexact=f'Batch {number}').first()
                if season is None and named:
                    if abs((named.start_date - start).days) > 2:
                        raise CommandError(f'Batch {number}: existing name has a different start date')
                    season = named
            action = 'update' if season else 'create'
            self.stdout.write(f'Batch {number}: {action} {season.name if season else f"Batch {number}"} '
                              f'({start}), {len(batch["feeding_days"])} feeding days, '
                              f'{len(batch["sampling_rows"])} samples')
            if options['dry_run']:
                continue
            with transaction.atomic():
                weights = [(int(row['doc']), float(row['abw_g'])) for row in batch['sampling_rows']
                           if row.get('abw_g') and 0 < float(row['abw_g']) <= 50 and row.get('doc')]
                if season is not None and batch.get('start_date') and season.start_date != start:
                    season.start_date = start
                    season.save(update_fields=['start_date'])
                if season is None:
                    sample_dates = [date.fromisoformat(row['sample_date']) for row in batch['sampling_rows']
                                    if row.get('sample_date')]
                    feed_dates = [date.fromisoformat(row['date']) for row in batch['feeding_days']
                                  if row.get('date')]
                    end = max(sample_dates + feed_dates) if sample_dates or feed_dates else start
                    current = (number == 16 and not batch.get('end_date') and
                               not Season.objects.filter(is_active=True).exists())
                    stocks = [int(float(row['stocked_pcs'])) for row in batch['sampling_rows']
                              if row.get('stocked_pcs') and 0 < float(row['stocked_pcs']) <= 1000000]
                    season = Season.objects.create(
                        name=f'Batch {number}', start_date=start,
                        end_date=None if current else date.fromisoformat(batch['end_date']) if batch.get('end_date') else end,
                        initial_shrimp_quantity=Counter(stocks).most_common(1)[0][0] if stocks else 0,
                        current_shrimp_quantity=batch.get('final_shrimp_quantity') or
                            (Counter(stocks).most_common(1)[0][0] if stocks else 0),
                        average_shrimp_weight_grams=max(weights)[1] if weights else 0,
                        notes=f'Source batch {number}; feeding and sampling records available in Season Overview.',
                    )
                SeasonDataset.objects.update_or_create(
                    season=season,
                    defaults={
                        'batch_number': number,
                        'feeding_days': batch['feeding_days'],
                        'sampling_rows': batch['sampling_rows'],
                        'all_records': batch.get('all_records', []),
                        'archived_records': batch.get('archived_records', []),
                        'water_days': batch.get('water_days', []),
                        'cost_rows': batch.get('cost_rows', []),
                        'feeding_source': batch['feeding_source'][:160],
                        'sampling_source': batch['sampling_source'][:160],
                        'water_source': batch.get('water_source', '')[:160],
                        'cost_source': batch.get('cost_source', '')[:320],
                    },
                )
                if number in (15, 16) and weights:
                    latest_weight = max(weights)[1]
                    if season.average_shrimp_weight_grams != latest_weight:
                        season.average_shrimp_weight_grams = latest_weight
                        season.save(update_fields=['average_shrimp_weight_grams'])
                season.recompute_totals()
