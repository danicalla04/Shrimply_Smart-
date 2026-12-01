"""Process due feeder schedules once, independently of an open browser."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from django.db import transaction
from django.utils import timezone

from .feeder_servo_scheduler import enqueue_servo_job
from .models import Alert, Feeder, FeederTelemetry, FeedingLog, WeatherCache


MAX_FEED_LATENESS = timedelta(minutes=2)


@dataclass
class FeedTickResult:
    status: str = 'not_due'
    feeder_id: Optional[int] = None
    portion_grams: Optional[int] = None
    due_at: object = None


def process_due_feeder(feeder_id, now=None):
    """Claim one due slot under a DB lock so cron and browsers cannot double-feed."""
    now = now or timezone.now()
    result = FeedTickResult(feeder_id=feeder_id)

    with transaction.atomic():
        feeder = Feeder.objects.select_for_update().get(pk=feeder_id)
        if feeder.schedule_type == 'daily' and not feeder.daily_schedule:
            if feeder.next_feed_at is not None:
                feeder.next_feed_at = None
                feeder.save(update_fields=['next_feed_at'])
            result.status = 'unscheduled'
            return result
        due_at = feeder.next_feed_at
        if not feeder.auto_enabled or due_at is None or due_at > now:
            return result

        result.due_at = due_at
        feeder.next_feed_at = feeder.get_next_feed_time()

        if now - due_at > MAX_FEED_LATENESS:
            feeder.save(update_fields=['next_feed_at'])
            if feeder.missed_feed_alert:
                Alert.objects.create(
                    parameter='missed_feed', severity='warning',
                    value=round((now - due_at).total_seconds() / 60, 1),
                    threshold_min=0, threshold_max=MAX_FEED_LATENESS.total_seconds() / 60,
                    message=f'Scheduled feed at {timezone.localtime(due_at):%Y-%m-%d %H:%M} was missed. '
                            'The feeder did not start a late command.',
                )
            result.status = 'missed'
            return result

        if FeederTelemetry.objects.filter(
            device_id='wemos-poller', motor_state='ON',
            run_started_at__isnull=False, run_seconds__isnull=False,
            run_stopped_at__isnull=True,
        ).exists():
            result.status = 'feeder_busy'
            return result

        weather_data = WeatherCache.get_weather('Oriental Mindoro') if feeder.weather_adaptation else None
        if not feeder.should_feed_based_on_weather(weather_data):
            feeder.save(update_fields=['next_feed_at'])
            result.status = 'weather_paused'
            return result

        portion = round(feeder.adjust_portion_for_weather(feeder.portion_for_due_feed(due_at), weather_data))
        capacity_before = feeder.capacity_current
        feeder.capacity_current = max(0, capacity_before - portion)
        feeder.last_fed_at = now
        feeder.save(update_fields=['capacity_current', 'last_fed_at', 'next_feed_at'])

        feed_type = 'weather_adjusted' if (weather_data and feeder.weather_adaptation) else 'scheduled'
        FeedingLog.objects.create(
            feeder=feeder, feed_type=feed_type, portion_grams=portion,
            capacity_before=capacity_before, capacity_after=feeder.capacity_current,
            weather_conditions=weather_data,
            notes=f'Auto feed scheduled for {timezone.localtime(due_at):%Y-%m-%d %H:%M}; '
                  f'{portion}g requested; hopper estimate was {capacity_before}g',
        )
        # The raw servo job uses the same database connection. If queuing
        # fails, roll back the feed log and advance so the next tick can retry.
        job_id = enqueue_servo_job(target_grams=portion, on_at=now, device_id='wemos-poller')
        if job_id is None:
            raise RuntimeError('Could not queue the feeder command')
        result.status = 'requested'
        result.portion_grams = portion

    from .views import _maybe_alert_feeder_capacity_low
    _maybe_alert_feeder_capacity_low(feeder)
    return result
