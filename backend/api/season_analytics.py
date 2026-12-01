"""Read-only analytics built from the records already linked to a season."""

from collections import defaultdict
from datetime import datetime, time, timedelta

from django.utils import timezone

from .models import DailyGrowthMetric, SeasonDataset, SensorReading


def sensor_water_days(season):
    """Daily AM/PM sensor averages, with missing calendar days kept as gaps."""
    start = timezone.make_aware(datetime.combine(season.start_date, time.min))
    last_day = min(season.end_date or timezone.localdate(), timezone.localdate())
    end = timezone.make_aware(datetime.combine(last_day + timedelta(days=1), time.min))
    readings = SensorReading.objects.filter(timestamp__gte=start, timestamp__lt=end).values_list(
        'timestamp', 'temperature', 'ph', 'turbidity', 'tds'
    ).iterator(chunk_size=2000)
    buckets = defaultdict(lambda: defaultdict(list))
    for stamp, temperature, ph, turbidity, tds in readings:
        local = timezone.localtime(stamp)
        period = 'am' if local.hour < 12 else 'pm'
        for name, value in (('temperature', temperature), ('ph', ph),
                            ('turbidity', turbidity), ('tds', tds)):
            if value is not None:
                buckets[local.date()][f'{name}_{period}'].append(value)
    if not buckets:
        return []
    fields = {
        'temperature_am': 'temperature_am_c', 'temperature_pm': 'temperature_pm_c',
        'ph_am': 'ph_am', 'ph_pm': 'ph_pm',
        'turbidity_am': 'turbidity_am_ntu', 'turbidity_pm': 'turbidity_pm_ntu',
        'tds_am': 'tds_am_ppm', 'tds_pm': 'tds_pm_ppm',
    }
    rows = []
    day = season.start_date
    while day <= last_day:
        values = buckets.get(day, {})
        row = {'date': day.isoformat()}
        for source, target in fields.items():
            samples = values.get(source, [])
            row[target] = round(sum(samples) / len(samples), 2) if samples else None
        rows.append(row)
        day += timedelta(days=1)
    return rows


def source_growth_metrics(season):
    """Use accepted sampling measurements without creating daily DB entries."""
    try:
        dataset = season.source_dataset
    except SeasonDataset.DoesNotExist:
        return []
    initial = season.initial_shrimp_quantity or 0
    feed_by_date = {row.get('date'): row.get('total_feed_kg') for row in dataset.feeding_days}
    result = []
    for row in dataset.sampling_rows:
        if row.get('date_status') not in ('accepted', None, ''):
            continue
        try:
            day = datetime.fromisoformat(str(row['sample_date'])).date()
            weight = float(row['abw_g'])
            survival = float(row.get('survival_pct') or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if day < season.start_date or (season.end_date and day > season.end_date):
            continue
        if not 0 < weight <= 50:
            continue
        if initial and 0 < survival <= 100:
            count = round(initial * survival / 100)
        else:
            count = 0
        if not count:
            continue
        try:
            adg = float(row.get('adg_g_day') or 0)
        except (TypeError, ValueError):
            adg = 0
        if not 0 <= adg <= 2:
            adg = 0
        try:
            feed_grams = max(0, float(feed_by_date.get(day.isoformat()) or 0)) * 1000
        except (TypeError, ValueError):
            feed_grams = 0
        result.append(DailyGrowthMetric(
            season=season, date=day, shrimp_count=count, avg_weight_grams=weight,
            daily_weight_gain_grams=adg, feed_amount_grams=feed_grams,
            notes='Derived from accepted batch sampling; shrimp count estimated from recorded survival.',
        ))
    result.sort(key=lambda metric: metric.date)
    if result and season.current_shrimp_quantity:
        result[-1].shrimp_count = season.current_shrimp_quantity
        result[-1].notes += ' Latest count uses current pond estimate.'
    return result
