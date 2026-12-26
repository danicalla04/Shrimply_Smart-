"""Add Batch 16 production workbook totals without replacing dated records."""

import json
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Sum

from api.models import HarvestEntry, SeasonDataset
from api.source_financial import source_financial_summary
from api.source_harvest import source_harvest_kg
from .import_season_dataset import DATA_FILE


SOURCE_FILE = 'Production_Cost_and_Output.xlsx'


def row_key(row):
    return row.get('source_file'), row.get('source_sheet'), row.get('source_row')


def merge_rows(existing, incoming):
    """Append source rows once; refuse to silently replace changed source rows."""
    by_key = {row_key(row): row for row in existing if row.get('source_file') == SOURCE_FILE}
    additions = []
    for row in incoming:
        old = by_key.get(row_key(row))
        if old is not None:
            if old != row:
                raise CommandError(f'Existing {SOURCE_FILE} row {row.get("source_row")} differs; no changes made')
            continue
        additions.append(row)
    return list(existing) + additions, additions


class Command(BaseCommand):
    help = 'Safely add the Batch 16 production cost and output workbook to the existing season'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        batch = json.loads(DATA_FILE.read_text(encoding='utf-8'))['16']
        incoming = [row for row in batch['cost_rows'] if row.get('source_file') == SOURCE_FILE]
        if not incoming:
            raise CommandError(f'No {SOURCE_FILE} rows are packaged; rebuild season_records.json first')
        harvest = source_harvest_kg(incoming)
        if harvest is None:
            raise CommandError('Production workbook has no usable actual harvest total')
        expected_start = date.fromisoformat(batch['start_date'])

        with transaction.atomic():
            matches = list(SeasonDataset.objects.select_related('season').select_for_update().filter(batch_number=16))
            if len(matches) != 1:
                raise CommandError(f'Expected exactly one Batch 16 dataset; found {len(matches)}')
            dataset = matches[0]
            season = dataset.season
            if season.start_date != expected_start:
                raise CommandError(f'Batch 16 starts {season.start_date}, source starts {expected_start}; no changes made')
            if season.total_harvest_kg and abs(season.total_harvest_kg - harvest) > 0.01:
                raise CommandError(f'Existing harvest {season.total_harvest_kg:g} kg differs from source {harvest:g} kg')
            existing_source_harvest = source_harvest_kg(dataset.cost_rows)
            if existing_source_harvest is not None and abs(existing_source_harvest - harvest) > 0.01:
                raise CommandError(f'Existing source harvest {existing_source_harvest:g} kg differs from {harvest:g} kg')
            entry_sum = HarvestEntry.objects.filter(season=season).aggregate(value=Sum('amount'))['value']
            if entry_sum is not None and abs(entry_sum - harvest) > 0.01:
                raise CommandError(f'Harvest entries total {entry_sum:g} kg, but source says {harvest:g} kg')

            existing_finance = source_financial_summary(dataset.cost_rows)
            new_finance = source_financial_summary(incoming)
            for key, value in new_finance.items():
                old = existing_finance[key]
                if old is not None and value is not None and abs(old - value) > 0.01:
                    raise CommandError(f'Existing {key} {old:g} differs from source {value:g}; no changes made')

            costs, new_costs = merge_rows(dataset.cost_rows, incoming)
            records, new_records = merge_rows(dataset.all_records, incoming)
            self.stdout.write(f'Batch 16: {len(new_costs)} new cost/summary rows; '
                              f'{len(new_records)} new combined rows; harvest {harvest:g} kg; '
                              f'sales PHP {new_finance["sales_php"]:,.2f}; '
                              f'cost PHP {new_finance["cost_php"]:,.2f}')
            if options['dry_run']:
                return
            if not new_costs and not new_records:
                self.stdout.write('Already imported; no changes made')
                return

            dataset.cost_rows = costs
            dataset.all_records = records
            sources = [part.strip() for part in dataset.cost_source.split(';') if part.strip()]
            if SOURCE_FILE not in sources:
                sources.append(SOURCE_FILE)
            dataset.cost_source = '; '.join(sources)
            dataset.save(update_fields=['cost_rows', 'all_records', 'cost_source', 'imported_at'])
            if entry_sum is None:
                season.recompute_totals()
            self.stdout.write(self.style.SUCCESS('Batch 16 production rows imported. Daily feeds and season status unchanged.'))
