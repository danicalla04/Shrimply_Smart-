"""Seven-day, source-backed water forecasts from the last pond readings.

Historical trajectories are aligned by day of culture (DOC). This is an
analogue forecast, not the live water-quality classifier and not a guarantee.
"""

from collections import defaultdict
from datetime import timedelta
from math import isfinite
from statistics import median

from django.db.models import Q
from django.utils import timezone

from .models import Season, SeasonDataset, SensorReading, Threshold


HISTORICAL_FIELDS = {
    'temperature': ('temperature_am_c', 'temperature_pm_c'),
    'ph': ('ph_am', 'ph_pm'),
}
SENSOR_FIELDS = ('temperature', 'ph', 'turbidity', 'tds')
DEFAULT_LIMITS = {
    'temperature': (25.0, 30.0, '°C'),
    'ph': (6.5, 8.5, ''),
    'turbidity': (1.0, 25.0, 'NTU'),
    'tds': (20.0, 325.0, 'ppm'),
}


def _number(value, parameter):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    if not isfinite(number):
        return None
    if parameter == 'temperature' and not 0 < number < 45:
        return None
    if parameter == 'ph' and not 1 <= number <= 14:
        return None
    if parameter in ('turbidity', 'tds') and number < 0:
        return None
    return number


def _historical_days(datasets):
    """Use only coherent DOC rows; average the available AM/PM readings."""
    batches = {}
    for dataset in datasets:
        if not 1 <= dataset.batch_number <= 15:
            continue
        days = defaultdict(lambda: defaultdict(list))
        for row in dataset.water_days or []:
            if row.get('review'):
                continue
            try:
                doc = int(row.get('doc'))
            except (ValueError, TypeError):
                continue
            if doc < 1:
                continue
            for parameter, fields in HISTORICAL_FIELDS.items():
                values = [_number(row.get(field), parameter) for field in fields]
                values = [value for value in values if value is not None]
                if values:
                    days[doc][parameter].append(sum(values) / len(values))
        batches[dataset.batch_number] = {
            doc: {key: median(values) for key, values in parameters.items()}
            for doc, parameters in days.items()
        }
    return batches


def _deltas(batches, doc, horizon, parameter):
    """Compare a day to its future day in each historical batch."""
    changes = []
    supporting_batches = 0
    for days in batches.values():
        batch_changes = []
        # If there is no matching season, use the overall recorded batch pattern.
        anchors = range(max(1, doc - 3), doc + 4) if doc else sorted(days)
        for anchor in anchors:
            base = days.get(anchor, {}).get(parameter)
            future = days.get(anchor + horizon, {}).get(parameter)
            if base is not None and future is not None:
                batch_changes.append(future - base)
        if batch_changes:
            changes.append(median(batch_changes))
            supporting_batches += 1
    return changes if supporting_batches >= 3 else []


def _recent_baselines(readings, anchor_date):
    """One median per day keeps high-frequency sensor packets from dominating."""
    daily = defaultdict(lambda: defaultdict(list))
    for reading in readings:
        day = timezone.localtime(reading.timestamp).date()
        if not anchor_date - timedelta(days=6) <= day <= anchor_date:
            continue
        for parameter in SENSOR_FIELDS:
            value = _number(getattr(reading, parameter, None), parameter)
            if value is not None:
                daily[day][parameter].append(value)
    return {
        day: {parameter: median(values) for parameter, values in fields.items()}
        for day, fields in daily.items()
    }


def _daily_trend(daily, parameter):
    points = sorted((day, values[parameter]) for day, values in daily.items() if parameter in values)
    points = points[-4:]
    if len(points) < 2:
        return None
    slopes = [
        (right_value - left_value) / (right_day - left_day).days
        for (left_day, left_value), (right_day, right_value) in zip(points, points[1:])
    ]
    # Cap a single day jump; a failed probe should not dominate a week of estimates.
    cap = {'temperature': 2.0, 'ph': 0.4, 'turbidity': 5.0, 'tds': 1000.0}[parameter]
    return max(-cap, min(cap, median(slopes)))


def _damped_trend_change(trend, horizon):
    """Extend a recent daily slope with diminishing weight, without a flat cutoff."""
    return trend * sum(0.8 ** step for step in range(horizon))


def build_water_forecast(*, season, latest, readings, datasets, thresholds, today):
    """Return forecast and warnings, or a clear reason it cannot be made."""
    if latest is None:
        return {'available': False, 'reason': 'No stored pond readings are available for a forecast.'}
    anchor_date = timezone.localtime(latest.timestamp).date()
    doc = (anchor_date - season.start_date).days + 1 if season else None
    if doc is not None and doc < 1:
        doc = None
    batches = _historical_days(datasets)
    if sum(bool(rows) for rows in batches.values()) < 3:
        return {'available': False, 'reason': 'Too few historical batches have water records.'}
    daily = _recent_baselines(readings, anchor_date)
    current = {
        key: next((daily[day][key] for day in sorted(daily, reverse=True) if key in daily[day]), None)
        for key in SENSOR_FIELDS
    }
    # A recent packet may be available even if the history query has not included it.
    for key in SENSOR_FIELDS:
        if current[key] is None:
            current[key] = _number(getattr(latest, key, None), key)
    limits = {
        key: (thresholds[key].min_value, thresholds[key].max_value, thresholds[key].unit)
        if key in thresholds else DEFAULT_LIMITS[key]
        for key in SENSOR_FIELDS
    }
    days = []
    warnings = []
    for horizon in range(1, 8):
        # The plotted dates are always the upcoming seven days. The last stored
        # day is the value baseline even if monitoring has since stopped.
        day = {'date': (today + timedelta(days=horizon)).isoformat(), 'doc': doc + horizon if doc else None, 'values': {}}
        for parameter, baseline in current.items():
            if baseline is None:
                continue
            changes = _deltas(batches, doc, horizon, parameter) if parameter in HISTORICAL_FIELDS else []
            trend = _daily_trend(daily, parameter)
            if len(changes) < 3 and trend is None:
                continue
            historical_change = median(changes) if changes else None
            recent_change = _damped_trend_change(trend, horizon) if trend is not None else None
            if historical_change is not None and recent_change is not None:
                change = 0.6 * historical_change + 0.4 * recent_change
            else:
                change = historical_change if historical_change is not None else recent_change
            forecast = round(max(0, baseline + change), 3 if parameter == 'ph' else 2)
            lower, upper, unit = limits[parameter]
            day['values'][parameter] = forecast
            if forecast < lower or forecast > upper:
                warnings.append({
                    'date': day['date'], 'parameter': parameter, 'value': forecast,
                    'min': lower, 'max': upper, 'unit': unit,
                    'direction': 'below' if forecast < lower else 'above',
                })
        days.append(day)
    if not any(day['values'] for day in days):
        return {'available': False, 'reason': 'The stored readings and historical batches have too few comparable values.'}
    return {
        'available': True,
        'method': 'Temperature and pH use recent sensor trends plus recorded Batches 1–15; turbidity and TDS use recent sensor trends only',
        'source_batches': sorted(batch for batch, rows in batches.items() if rows),
        'baseline_at': latest.timestamp.isoformat(), 'baseline_date': anchor_date.isoformat(),
        'baseline_age_days': max(0, (today - anchor_date).days),
        'days': days, 'warnings': warnings,
    }


def current_water_forecast():
    today = timezone.localdate()
    latest = SensorReading.objects.filter(
        Q(temperature__isnull=False) | Q(ph__isnull=False) |
        Q(turbidity__isnull=False) | Q(tds__isnull=False)
    ).order_by('-timestamp').first()
    anchor_date = timezone.localtime(latest.timestamp).date() if latest else today
    season = Season.objects.filter(start_date__lte=anchor_date).filter(
        Q(end_date__gte=anchor_date) | Q(end_date__isnull=True)
    ).order_by('-start_date').first()
    readings = list(SensorReading.objects.filter(
        timestamp__gte=latest.timestamp - timedelta(days=7),
        timestamp__lte=latest.timestamp,
    ).only('timestamp', *SENSOR_FIELDS).order_by('-timestamp')[:3000]) if latest else []
    datasets = SeasonDataset.objects.filter(batch_number__lte=15).only('batch_number', 'water_days')
    thresholds = {threshold.parameter: threshold for threshold in Threshold.objects.filter(parameter__in=SENSOR_FIELDS)}
    return build_water_forecast(season=season, latest=latest, readings=readings,
                                datasets=datasets, thresholds=thresholds, today=today)
