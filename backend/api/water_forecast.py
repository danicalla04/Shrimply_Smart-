"""Seven-day, source-backed water forecasts for an active pond season.

Historical trajectories are aligned by day of culture (DOC). This is an
analogue forecast, not the live water-quality classifier and not a guarantee.
"""

from collections import defaultdict
from datetime import timedelta
from statistics import median

from django.utils import timezone

from .models import Season, SeasonDataset, SensorReading, Threshold


FIELDS = {
    'temperature': ('temperature_am_c', 'temperature_pm_c'),
    'ph': ('ph_am', 'ph_pm'),
}
DEFAULT_LIMITS = {'temperature': (25.0, 30.0, '°C'), 'ph': (6.5, 8.5, '')}


def _number(value, parameter):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    if parameter == 'temperature' and not 0 < number < 45:
        return None
    if parameter == 'ph' and not 1 <= number <= 14:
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
            for parameter, fields in FIELDS.items():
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
        # Allow a small DOC window to retain analogues when a workbook day is blank.
        for anchor in range(max(1, doc - 3), doc + 4):
            base = days.get(anchor, {}).get(parameter)
            future = days.get(anchor + horizon, {}).get(parameter)
            if base is not None and future is not None:
                batch_changes.append(future - base)
        if batch_changes:
            changes.append(median(batch_changes))
            supporting_batches += 1
    return changes if supporting_batches >= 3 else []


def build_water_forecast(*, season, latest, datasets, thresholds, today):
    """Return forecast and warnings, or a clear reason it cannot be made."""
    if season is None:
        return {'available': False, 'reason': 'No active batch. Start a new batch to forecast its water quality.'}
    if latest is None or timezone.localtime(latest.timestamp).date() < today - timedelta(days=1):
        return {'available': False, 'reason': 'No recent pond reading. A new reading is needed for this forecast.'}
    doc = (today - season.start_date).days + 1
    if doc < 1:
        return {'available': False, 'reason': 'The active batch has not started yet.'}
    batches = _historical_days(datasets)
    if len(batches) < 3:
        return {'available': False, 'reason': 'Too few historical batches have water records.'}
    current = {key: _number(getattr(latest, key), key) for key in FIELDS}
    limits = {
        key: (thresholds[key].min_value, thresholds[key].max_value, thresholds[key].unit)
        if key in thresholds else DEFAULT_LIMITS[key]
        for key in FIELDS
    }
    days = []
    warnings = []
    for horizon in range(1, 8):
        day = {'date': (today + timedelta(days=horizon)).isoformat(), 'doc': doc + horizon, 'values': {}}
        for parameter, baseline in current.items():
            if baseline is None:
                continue
            changes = _deltas(batches, doc, horizon, parameter)
            if len(changes) < 3:
                continue
            forecast = round(baseline + median(changes), 2)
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
        return {'available': False, 'reason': 'Historical batches have too few comparable days at this DOC.'}
    return {
        'available': True, 'method': 'Median DOC-aligned change from recorded Batches 1–15',
        'source_batches': sorted(batch for batch, rows in batches.items() if rows),
        'baseline_at': latest.timestamp.isoformat(), 'days': days, 'warnings': warnings,
    }


def current_water_forecast():
    today = timezone.localdate()
    season = Season.objects.filter(is_active=True, start_date__lte=today).order_by('-start_date').first()
    latest = SensorReading.objects.filter(timestamp__gte=timezone.now() - timedelta(hours=24)).order_by('-timestamp').first()
    datasets = SeasonDataset.objects.filter(batch_number__lte=15).only('batch_number', 'water_days')
    thresholds = {threshold.parameter: threshold for threshold in Threshold.objects.filter(parameter__in=FIELDS)}
    return build_water_forecast(season=season, latest=latest, datasets=datasets, thresholds=thresholds, today=today)
