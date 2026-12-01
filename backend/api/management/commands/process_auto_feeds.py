"""Process due feeds and timed servo stops, once or continuously."""

import logging
import time

from django.core.management.base import BaseCommand
from django.utils import timezone

from api.feeder_schedule import process_due_feeder
from api.feeder_servo_scheduler import stop_due_servo_jobs
from api.models import Feeder

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Run scheduled feeding and stop the servo when the measured duration ends'

    def add_arguments(self, parser):
        parser.add_argument('--loop', action='store_true', help='Keep checking in the background')
        parser.add_argument('--interval', type=float, default=1.0, help='Seconds between checks in loop mode')

    def handle(self, *args, **options):
        if not options['loop']:
            self.process_once()
            return
        interval = max(0.5, float(options['interval']))
        self.stdout.write(f'Automatic feeder checking every {interval:g} seconds')
        while True:
            try:
                self.process_once()
            except Exception:
                logger.exception('Automatic feeding check failed')
            time.sleep(interval)

    def process_once(self):
        now = timezone.now()
        cleared = Feeder.objects.filter(
            auto_enabled=True, schedule_type='daily', daily_schedule=[],
            next_feed_at__isnull=False,
        ).update(next_feed_at=None)
        if cleared:
            self.stdout.write(f'Cleared {cleared} next feed(s) with no daily times')
        stopped = stop_due_servo_jobs(now=now)
        if stopped:
            self.stdout.write(f'Stopped {stopped} timed servo run(s)')
        feeder_ids = list(Feeder.objects.filter(auto_enabled=True, next_feed_at__lte=now).values_list('pk', flat=True))
        for feeder_id in feeder_ids:
            result = process_due_feeder(feeder_id, now=now)
            if result.status not in {'not_due', 'feeder_busy'}:
                self.stdout.write(f'Feeder {feeder_id}: {result.status}' +
                                  (f' ({result.portion_grams}g requested)' if result.portion_grams else ''))
