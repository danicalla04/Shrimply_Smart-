"""Process due automatic feeds. Run once each minute with the systemd timer."""

from django.core.management.base import BaseCommand
from django.utils import timezone

from api.feeder_schedule import process_due_feeder
from api.models import Feeder


class Command(BaseCommand):
    help = 'Process due auto-feed events for active feeders'

    def handle(self, *args, **options):
        now = timezone.now()
        feeder_ids = list(Feeder.objects.filter(auto_enabled=True, next_feed_at__lte=now).values_list('pk', flat=True))
        if not feeder_ids:
            self.stdout.write('No feeders due for auto-feeding.')
            return
        for feeder_id in feeder_ids:
            result = process_due_feeder(feeder_id, now=now)
            self.stdout.write(f'Feeder {feeder_id}: {result.status}' +
                              (f' ({result.portion_grams}g requested)' if result.portion_grams else ''))
