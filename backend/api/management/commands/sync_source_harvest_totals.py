"""Refresh historical harvest totals for imported batches already in Ponds."""

from django.core.management.base import BaseCommand

from api.models import SeasonDataset


class Command(BaseCommand):
    help = 'Use sourced total harvests for seasons with no recorded harvest entries'

    def handle(self, *args, **options):
        for dataset in SeasonDataset.objects.select_related('season').order_by('batch_number'):
            season = dataset.season
            season.recompute_totals()
            self.stdout.write(
                f'Batch {dataset.batch_number}: {season.total_harvest_kg:g} kg '
                f'({season.entry_count} recorded harvest entries)'
            )
