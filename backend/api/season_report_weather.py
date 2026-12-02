"""Historical afternoon weather for seasonal reports."""

from collections import Counter, defaultdict
from datetime import date, datetime
import logging

from django.core.cache import cache


logger = logging.getLogger(__name__)

_URL = 'https://archive-api.open-meteo.com/v1/archive'
_WMO = {
    0: 'Clear', 1: 'Mainly clear', 2: 'Partly cloudy', 3: 'Overcast',
    45: 'Fog', 48: 'Fog', 51: 'Drizzle', 53: 'Drizzle', 55: 'Drizzle',
    61: 'Rain', 63: 'Rain', 65: 'Heavy rain', 80: 'Rain showers',
    81: 'Rain showers', 82: 'Heavy showers', 95: 'Thunderstorm',
}


def afternoon_weather(start: date, end: date):
    """Return actual/reanalysis hourly values averaged over 13:00-16:00 PHT.

    Precipitation is a sum over those hours. Days without hourly values are
    omitted; callers can retain their existing daily weather fallback.
    """
    if end < start:
        return {}
    cache_key = f'season-afternoon-weather:{start}:{end}'
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    import requests

    try:
        response = requests.get(_URL, params={
            'latitude': 13.4117, 'longitude': 121.1803,
            'start_date': start.isoformat(), 'end_date': end.isoformat(),
            'hourly': 'temperature_2m,relative_humidity_2m,precipitation,weather_code',
            'timezone': 'Asia/Manila',
        }, timeout=8)
        response.raise_for_status()
        hourly = response.json().get('hourly') or {}
        buckets = defaultdict(lambda: {'temperature': [], 'humidity': [], 'precipitation': [], 'codes': []})
        stamps = hourly.get('time') or []
        for index, stamp in enumerate(stamps):
            try:
                moment = datetime.fromisoformat(stamp)
            except (TypeError, ValueError):
                continue
            if not 13 <= moment.hour <= 16:
                continue
            bucket = buckets[moment.date().isoformat()]
            for field, target in (
                ('temperature_2m', 'temperature'),
                ('relative_humidity_2m', 'humidity'),
                ('precipitation', 'precipitation'),
                ('weather_code', 'codes'),
            ):
                values = hourly.get(field) or []
                if index < len(values) and values[index] is not None:
                    bucket[target].append(float(values[index]))
        result = {}
        for day, bucket in buckets.items():
            temperatures = bucket['temperature']
            if not temperatures:
                continue
            codes = bucket['codes']
            code = int(Counter(codes).most_common(1)[0][0]) if codes else None
            result[day] = {
                'temperature': round(sum(temperatures) / len(temperatures), 2),
                'humidity': round(sum(bucket['humidity']) / len(bucket['humidity']), 1)
                if bucket['humidity'] else None,
                'precipitation': round(sum(bucket['precipitation']), 2)
                if bucket['precipitation'] else None,
                'condition': _WMO.get(code) if code is not None else None,
                'source': 'Open-Meteo historical hourly',
                'window': '13:00-16:00 Asia/Manila',
            }
        cache.set(cache_key, result, 24 * 60 * 60)
        return result
    except (requests.RequestException, ValueError, TypeError) as exc:
        logger.warning('Historical weather unavailable for %s to %s: %s', start, end, exc)
        return {}
