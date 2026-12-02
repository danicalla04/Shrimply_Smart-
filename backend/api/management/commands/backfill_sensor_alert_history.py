"""Reconstruct read sensor outage and warning history from saved readings."""

import math
from datetime import date, datetime, timedelta, time

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from api.alert_service import AlertService
from api.models import Alert, SensorReading, Threshold


OLD_GAP_PREFIX = 'Historical sensor data gap:'
GAP_PREFIX = 'Historical sensor disconnection:'
WARNING_PREFIX = 'Historical threshold warning:'
PARAMETERS = ('temperature', 'ph', 'turbidity', 'tds')


class Command(BaseCommand):
    help = 'Preview or create read sensor outage and yellow warning alerts from saved readings.'

    def add_arguments(self, parser):
        parser.add_argument('--since', help='First date to inspect, YYYY-MM-DD')
        parser.add_argument('--gap-minutes', type=int, default=30)
        parser.add_argument('--max-warnings', type=int, default=30,
                            help='Most recent warning days/parameters to add')
        parser.add_argument('--apply', action='store_true', help='Write read alerts; default is preview')

    def handle(self, *args, **options):
        if options['gap_minutes'] < 1 or options['max_warnings'] < 0:
            raise CommandError('Gap minutes must be positive and max warnings must be nonnegative.')
        readings = SensorReading.objects.order_by('timestamp').only('timestamp', *PARAMETERS)
        if options['since']:
            try:
                since_date = date.fromisoformat(options['since'])
            except ValueError as exc:
                raise CommandError('Use --since YYYY-MM-DD.') from exc
            start = timezone.make_aware(datetime.combine(since_date, time.min))
            readings = readings.filter(timestamp__gte=start)

        thresholds = {row.parameter: row for row in Threshold.objects.filter(parameter__in=PARAMETERS)}
        gap_limit = timedelta(minutes=options['gap_minutes'])
        previous = None
        gap_events = []
        warning_events = {}
        reading_count = 0
        for reading in readings.iterator(chunk_size=1000):
            reading_count += 1
            if previous is not None and reading.timestamp - previous.timestamp > gap_limit:
                gap_at = previous.timestamp + gap_limit
                duration = round((reading.timestamp - previous.timestamp).total_seconds() / 60)
                gap_events.append({
                    'parameter': 'sensor_offline', 'severity': 'critical', 'timestamp': gap_at,
                    'value': None, 'threshold_min': None, 'threshold_max': None,
                    'message': (
                        f'{GAP_PREFIX} sensor readings stopped reaching the system from '
                        f'{timezone.localtime(previous.timestamp):%Y-%m-%d %H:%M} to '
                        f'{timezone.localtime(reading.timestamp):%Y-%m-%d %H:%M} '
                        f'({duration} minutes). Connection restored when readings resumed.'
                    ),
                })
            previous = reading
            for parameter, threshold in thresholds.items():
                value = getattr(reading, parameter)
                if value is None or not math.isfinite(value):
                    continue
                span = threshold.max_value - threshold.min_value
                critical_min = threshold.min_value - AlertService.CRITICAL_THRESHOLD_PERCENT * span
                critical_max = threshold.max_value + AlertService.CRITICAL_THRESHOLD_PERCENT * span
                if not (threshold.min_value <= value <= threshold.max_value) and critical_min <= value <= critical_max:
                    day = timezone.localtime(reading.timestamp).date()
                    key = (parameter, day)
                    warning_events.setdefault(key, {
                        'parameter': parameter, 'severity': 'warning', 'timestamp': reading.timestamp,
                        'value': value, 'threshold_min': threshold.min_value,
                        'threshold_max': threshold.max_value,
                        'message': (
                            f'{WARNING_PREFIX} {parameter} was {value:g}{threshold.unit} at '
                            f'{timezone.localtime(reading.timestamp):%Y-%m-%d %H:%M}; '
                            f'outside the currently configured range '
                            f'{threshold.min_value:g}-{threshold.max_value:g}{threshold.unit}. '
                            'Historical threshold settings may have differed.'
                        ),
                    })

        warnings = sorted(warning_events.values(), key=lambda item: item['timestamp'], reverse=True)
        warnings = warnings[:options['max_warnings']]
        candidates = sorted(gap_events + warnings, key=lambda item: item['timestamp'])
        existing = set(Alert.objects.filter(
            message__startswith=GAP_PREFIX,
        ).values_list('parameter', 'timestamp'))
        old_gaps = list(Alert.objects.filter(message__startswith=OLD_GAP_PREFIX).values('id', 'parameter', 'timestamp', 'message'))
        existing.update((row['parameter'], row['timestamp']) for row in old_gaps)
        existing.update(Alert.objects.filter(
            message__startswith=WARNING_PREFIX,
        ).values_list('parameter', 'timestamp'))
        new_events = [event for event in candidates if (event['parameter'], event['timestamp']) not in existing]
        self.stdout.write(
            f'{reading_count} readings checked; {len(gap_events)} recorded outages; '
            f'{len(warnings)} eligible yellow warnings; {len(new_events)} new read alerts; '
            f'{len(old_gaps)} older gap alerts to update.'
        )
        if not options['apply']:
            self.stdout.write('Preview only. Add --apply to save these historical alerts.')
            return

        with transaction.atomic():
            for old in old_gaps:
                message = old['message'].replace(OLD_GAP_PREFIX, GAP_PREFIX, 1)
                message = message.replace('no saved readings from', 'sensor readings stopped reaching the system from', 1)
                message = message.replace('Sensor disconnection is unconfirmed.', 'Connection restored when readings resumed.', 1)
                Alert.objects.filter(pk=old['id']).update(severity='critical', message=message)
            for event in new_events:
                timestamp = event.pop('timestamp')
                alert = Alert.objects.create(**event, resolved=True, email_sent=False)
                # Alert.timestamp uses auto_now_add, so restore the event time after insert.
                Alert.objects.filter(pk=alert.pk).update(timestamp=timestamp)
        self.stdout.write(self.style.SUCCESS(
            f'Saved {len(new_events)} read alerts and updated {len(old_gaps)} outages; no emails sent.'
        ))
