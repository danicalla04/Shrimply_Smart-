"""Close Batch 16 and remove records after 2026-12-04 Asia/Manila.

Pass --all-app-records to include dated alerts, weather, reports and audit
events. Accounts and configuration rows are not dated batch history.
"""

import gzip
import os
from datetime import date, datetime, time, timedelta
from itertools import chain
from pathlib import Path

from django.core import serializers
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Avg, Q
from django.utils import timezone
from zoneinfo import ZoneInfo

from api.models import (
    ActivityLog, Alert, APIPerformance, DailyGrowthMetric, Feeder,
    FeederTelemetry, FeedingLog, GrowthPrediction, HardwareCommand,
    HardwareOutputState, HarvestEntry, ModelRetrainingLog, Report, Season,
    SeasonDataset, SeasonHistory, SensorReading, SimulatedSensorReading,
    WeatherCache, WeatherForecast, WeatherPrediction,
)
from api.source_harvest import source_harvest_kg


END_DATE = date(2026, 12, 4)
START_DATE = date(2026, 9, 18)
MANILA = ZoneInfo('Asia/Manila')
AFTER_END = datetime.combine(END_DATE + timedelta(days=1), time.min, tzinfo=MANILA)
SOURCE_LISTS = {
    'feeding_days': 'date',
    'sampling_rows': 'sample_date',
    'all_records': 'date',
    'archived_records': 'date',
    'water_days': 'date',
}


def is_after_end(row, field):
    value = row.get(field)
    if not value:
        return False
    try:
        return date.fromisoformat(str(value)[:10]) > END_DATE
    except ValueError:
        return False  # Keep unparseable source dates for manual review.


class Command(BaseCommand):
    help = ('End Batch 16 on 2026-12-04, back up and delete later Batch 16, '
            'sensor, and feeder records; --all-app-records includes other dated history')

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--all-app-records', action='store_true')
        parser.add_argument(
            '--force-feeder-state', action='store_true',
            help='Allow cleanup when the latest queued command is ON but the latest reported state is OFF',
        )
        parser.add_argument(
            '--backup-dir',
            default=str(Path(__file__).resolve().parents[3] / 'cleanup_backups'),
        )

    def handle(self, *args, **options):
        with transaction.atomic():
            matches = list(SeasonDataset.objects.select_related('season').select_for_update().filter(batch_number=16))
            if len(matches) != 1:
                raise CommandError(f'Expected one Batch 16 dataset, found {len(matches)}')
            dataset = matches[0]
            season = dataset.season
            if season.start_date != START_DATE:
                raise CommandError(f'Batch 16 start {season.start_date} does not match {START_DATE}')
            if Season.objects.exclude(pk=season.pk).filter(start_date__gt=END_DATE).exists():
                raise CommandError('A newer season exists. Refusing to remove shared sensor or feeder records.')
            source_harvest = source_harvest_kg(dataset.cost_rows)
            if source_harvest != 7586:
                raise CommandError('Batch 16 production data is missing or differs; import/check it first')
            if season.end_date not in (None, END_DATE):
                raise CommandError(f'Batch 16 already has a different end date: {season.end_date}')

            history_matches = list(SeasonHistory.objects.filter(
                season_name__iexact=season.name, start_date=START_DATE,
            ).select_for_update())
            if len(history_matches) > 1:
                raise CommandError('Multiple Batch 16 history snapshots exist; resolve them before cleanup')
            history = history_matches[0] if history_matches else None

            queries = {
                'sensor_readings': SensorReading.objects.filter(timestamp__gte=AFTER_END),
                'test_sensor_readings': SimulatedSensorReading.objects.filter(timestamp__gte=AFTER_END),
                'feeding_logs': FeedingLog.objects.filter(timestamp__gte=AFTER_END),
                'feeder_telemetry': FeederTelemetry.objects.filter(timestamp__gte=AFTER_END),
                'growth_metrics': DailyGrowthMetric.objects.filter(season=season, date__gt=END_DATE),
                'growth_predictions': GrowthPrediction.objects.filter(season=season).filter(
                    Q(prediction_date__gt=END_DATE) | Q(forecast_date__gt=END_DATE) |
                    Q(estimated_harvest_date__gt=END_DATE) | Q(created_at__gte=AFTER_END)
                ),
                'harvest_entries': HarvestEntry.objects.filter(season=season, date__gt=END_DATE),
            }
            if options['all_app_records']:
                other_history = SeasonHistory.objects.filter(end_date__gt=END_DATE)
                if history:
                    other_history = other_history.exclude(pk=history.pk)
                queries.update({
                    'alerts': Alert.objects.filter(timestamp__gte=AFTER_END),
                    'weather_cache': WeatherCache.objects.filter(timestamp__gte=AFTER_END),
                    'weather_forecasts': WeatherForecast.objects.filter(
                        Q(forecast_date__gt=END_DATE) | Q(created_at__gte=AFTER_END) |
                        Q(updated_at__gte=AFTER_END)
                    ),
                    'weather_predictions': WeatherPrediction.objects.filter(
                        Q(forecast_date__gte=AFTER_END) | Q(verification_date__gte=AFTER_END) |
                        Q(created_at__gte=AFTER_END) | Q(updated_at__gte=AFTER_END)
                    ),
                    'api_performance': APIPerformance.objects.filter(
                        Q(month__gt=END_DATE) | Q(created_at__gte=AFTER_END) |
                        Q(updated_at__gte=AFTER_END)
                    ),
                    'model_retraining_logs': ModelRetrainingLog.objects.filter(
                        Q(month_end__gt=END_DATE) | Q(retraining_date__gte=AFTER_END)
                    ),
                    'reports': Report.objects.filter(
                        Q(start_date__gte=AFTER_END) | Q(end_date__gte=AFTER_END) |
                        Q(created_at__gte=AFTER_END) | Q(updated_at__gte=AFTER_END) |
                        Q(generated_at__gte=AFTER_END)
                    ),
                    'other_season_history': other_history,
                    'activity_logs': ActivityLog.objects.filter(occurred_at__gte=AFTER_END),
                    'hardware_commands': HardwareCommand.objects.filter(created_at__gte=AFTER_END),
                    'hardware_output_states': HardwareOutputState.objects.filter(reported_at__gte=AFTER_END),
                })
            source_changes = {}
            for field, date_field in SOURCE_LISTS.items():
                existing = getattr(dataset, field)
                kept = [row for row in existing if not is_after_end(row, date_field)]
                source_changes[field] = (kept, len(existing) - len(kept))

            # The WeMos PHP poller uses the newest web-control/wemos-poller
            # ON/OFF row by ID. Older manual ON rows are not updated when an
            # OFF row is queued, so their run_stopped_at field is not decisive.
            latest_command = FeederTelemetry.objects.filter(
                device_id__in=('web-control', 'wemos-poller'),
                motor_state__in=('ON', 'OFF'),
            ).order_by('-pk').first()
            latest_state = FeederTelemetry.objects.exclude(motor_state='').order_by('-pk').first()
            command_on = bool(latest_command and latest_command.motor_state == 'ON')
            reported_off = bool(latest_state and latest_state.motor_state == 'OFF')
            if (latest_state and latest_state.motor_state == 'ON') or (
                command_on and not (options['force_feeder_state'] and reported_off)
            ):
                raise CommandError(
                    f'Latest feeder command={latest_command.motor_state if latest_command else "none"}; '
                    f'latest reported state={latest_state.motor_state if latest_state else "none"}. '
                    'Use Servo OFF or, if the motor is physically stopped and the reported state is OFF, '
                    'rerun with --force-feeder-state.'
                )
            if command_on and options['force_feeder_state']:
                self.stdout.write('Forcing cleanup of stale queued ON command; latest reported state is OFF.')

            ids_by_name = {name: list(qs.values_list('pk', flat=True)) for name, qs in queries.items()}
            counts = {name: len(ids) for name, ids in ids_by_name.items()}
            for name, count in counts.items():
                self.stdout.write(f'{name}: {count} after 2026-12-04')
            for name, (_, count) in source_changes.items():
                self.stdout.write(f'Batch 16 {name}: {count} after 2026-12-04')
            enabled_feeders = Feeder.objects.filter(auto_enabled=True).count()
            future_feeder_schedules = Feeder.objects.filter(next_feed_at__gte=AFTER_END).count()
            self.stdout.write(f'Automatic feeders to disable: {enabled_feeders}')
            self.stdout.write(f'Post-harvest next-feed times to clear: {future_feeder_schedules}')
            self.stdout.write(f'Batch 16: {season.end_date or "open"}, '
                              f'{"active" if season.is_active else "completed"} -> completed 2026-12-04')
            if options['dry_run']:
                return

            needs_change = (season.is_active or season.end_date != END_DATE or not history or
                            enabled_feeders or future_feeder_schedules or any(counts.values()) or
                            any(count for _, count in source_changes.values()))
            if not needs_change:
                self.stdout.write('Already closed and cleaned; no changes made')
                return

            backup_dir = Path(options['backup_dir'])
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup = backup_dir / f'batch16-after-dec4-{timezone.now():%Y%m%d-%H%M%S-%f}.json.gz'
            preserved = chain(
                [season, dataset], [history] if history else [],
                Feeder.objects.all().iterator(),
                *(qs.model.objects.filter(pk__in=ids_by_name[name]).iterator(chunk_size=500)
                  for name, qs in queries.items()),
            )
            try:
                with gzip.open(backup, 'xt', encoding='utf-8') as handle:
                    serializers.serialize('json', preserved, stream=handle)
                os.chmod(backup, 0o600)
            except Exception as exc:
                backup.unlink(missing_ok=True)
                raise CommandError(f'Backup failed; database unchanged: {exc}') from exc
            self.stdout.write(f'Backup: {backup}')

            # Delete only the IDs that were included in the backup. Newly
            # arriving packets remain available for a later cleanup run.
            for name, qs in queries.items():
                ids = ids_by_name[name]
                if ids:
                    qs.model.objects.filter(pk__in=ids).delete()
            changed_fields = []
            for field, (kept, removed) in source_changes.items():
                if removed:
                    setattr(dataset, field, kept)
                    changed_fields.append(field)
            if changed_fields:
                dataset.save(update_fields=changed_fields + ['imported_at'])

            # Stop future automatic feeds now that there is no active batch.
            Feeder.objects.filter(
                Q(auto_enabled=True) | Q(next_feed_at__gte=AFTER_END)
            ).update(auto_enabled=False, next_feed_at=None)
            season.end_date = END_DATE
            season.is_active = False
            season.save(update_fields=['end_date', 'is_active', 'updated_at'])
            season.recompute_totals()  # Harvest entries deleted by queryset skip model.delete().

            readings = SensorReading.objects.filter(timestamp__gte=datetime.combine(
                START_DATE, time.min, tzinfo=MANILA), timestamp__lt=AFTER_END)
            avgs = readings.aggregate(temperature=Avg('temperature'), ph=Avg('ph'), tds=Avg('tds'))
            snapshot = history or SeasonHistory(season_name=season.name, start_date=season.start_date)
            snapshot.user = season.user
            snapshot.end_date = END_DATE
            snapshot.total_harvest_kg = season.total_harvest_kg
            snapshot.harvest_count = season.harvest_count
            snapshot.entry_count = season.entry_count
            snapshot.initial_shrimp_quantity = season.initial_shrimp_quantity
            snapshot.current_shrimp_quantity = season.current_shrimp_quantity
            snapshot.average_shrimp_weight_grams = season.average_shrimp_weight_grams
            snapshot.average_temp = avgs['temperature']
            snapshot.average_ph = avgs['ph']
            snapshot.average_tds = avgs['tds']
            snapshot.notes = season.notes
            snapshot.save()
            self.stdout.write(self.style.SUCCESS('Batch 16 completed and selected post-Dec 4 records removed.'))
