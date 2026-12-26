"""Preserve the active cycle while importing completed Batch 15 and current Batch 16."""

from datetime import date

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api.models import Season, SeasonDataset


class Command(BaseCommand):
    help = 'Move the active Batch 15 season to Batch 16, then import both source batches'

    def handle(self, *args, **options):
        with transaction.atomic():
            old_dataset = SeasonDataset.objects.select_related('season').filter(batch_number=15).first()
            current = old_dataset.season if old_dataset and old_dataset.season.is_active else None
            if current is None:
                current = Season.objects.filter(name__iexact='Batch 15', is_active=True).first()
            if current and not SeasonDataset.objects.filter(batch_number=16).exists():
                if Season.objects.filter(name__iexact='Batch 16').exclude(pk=current.pk).exists():
                    raise CommandError('Batch 16 already exists; inspect its records before splitting')
                current.name = 'Batch 16'
                current.start_date = date(2026, 9, 18)
                current.end_date = None
                current.notes = (current.notes + '\nCurrent cycle reassigned from Batch 15 after checking '
                                 'the May-August completed Batch 15 source files.').strip()
                current.save(update_fields=['name', 'start_date', 'end_date', 'notes'])
                if old_dataset and old_dataset.season_id == current.pk:
                    old_dataset.batch_number = 16
                    old_dataset.save(update_fields=['batch_number'])
                self.stdout.write('Moved existing active season to Batch 16.')
            call_command('import_season_dataset', stdout=self.stdout)
            historical = SeasonDataset.objects.select_related('season').get(batch_number=15).season
            current = SeasonDataset.objects.select_related('season').get(batch_number=16).season
            if historical.is_active or historical.end_date != date(2026, 8, 21):
                historical.is_active = False
                historical.end_date = date(2026, 8, 21)
                historical.save(update_fields=['is_active', 'end_date'])
            batch16_end = date(2026, 12, 4)
            if current.is_active or current.end_date != batch16_end:
                current.is_active = False
                current.end_date = batch16_end
                current.save(update_fields=['is_active', 'end_date'])
            self.stdout.write(self.style.SUCCESS(
                f'Batch 15 completed: {historical.start_date} to {historical.end_date}, '
                f'{historical.total_harvest_kg:g} kg; Batch 16 completed {batch16_end}.'
            ))
