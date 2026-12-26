from datetime import date, datetime, timedelta, timezone as dt_timezone
from types import SimpleNamespace

from django.test import SimpleTestCase

from .water_forecast import build_water_forecast


class WaterForecastTests(SimpleTestCase):
    def setUp(self):
        self.today = date(2026, 12, 3)
        self.season = SimpleNamespace(start_date=self.today - timedelta(days=19))
        self.latest = SimpleNamespace(
            timestamp=datetime(2026, 12, 3, 10, tzinfo=dt_timezone.utc),
            temperature=29, ph=8.3,
        )
        self.readings = [self.latest]
        self.thresholds = {
            'temperature': SimpleNamespace(min_value=25, max_value=30, unit='°C'),
            'ph': SimpleNamespace(min_value=6.5, max_value=8.5, unit=''),
        }
        self.datasets = [
            SimpleNamespace(batch_number=batch, water_days=[
                {'doc': 20, 'temperature_am_c': '29', 'temperature_pm_c': '29', 'ph_am': '8.3', 'ph_pm': '8.3', 'review': ''},
                {'doc': 21, 'temperature_am_c': '31', 'temperature_pm_c': '31', 'ph_am': '8.8', 'ph_pm': '8.8', 'review': ''},
            ])
            for batch in range(2, 7)
        ]

    def test_warns_only_for_predicted_threshold_crossings(self):
        result = build_water_forecast(
            season=self.season, latest=self.latest, readings=self.readings, datasets=self.datasets,
            thresholds=self.thresholds, today=self.today,
        )
        self.assertTrue(result['available'])
        self.assertEqual(len(result['days']), 7)
        self.assertEqual({w['parameter'] for w in result['warnings']}, {'temperature', 'ph'})
        self.assertEqual({w['date'] for w in result['warnings']}, {'2026-12-04'})

    def test_excludes_conflicted_source_rows(self):
        for dataset in self.datasets:
            dataset.water_days[1]['review'] = 'source_date_conflicts_with_doc'
        result = build_water_forecast(
            season=self.season, latest=self.latest, readings=self.readings, datasets=self.datasets,
            thresholds=self.thresholds, today=self.today,
        )
        self.assertFalse(result['available'])

    def test_no_warning_when_forecast_stays_in_range(self):
        self.latest.temperature = 27
        self.latest.ph = 7.5
        result = build_water_forecast(
            season=self.season, latest=self.latest, readings=self.readings, datasets=self.datasets,
            thresholds=self.thresholds, today=self.today,
        )
        self.assertTrue(result['available'])
        self.assertEqual(result['warnings'], [])

    def test_uses_last_recorded_day_without_active_season(self):
        self.latest.timestamp -= timedelta(days=7)
        result = build_water_forecast(
            season=None, latest=self.latest, readings=self.readings, datasets=self.datasets,
            thresholds=self.thresholds, today=self.today,
        )
        self.assertTrue(result['available'])
        self.assertEqual(result['baseline_age_days'], 7)
        self.assertEqual(result['baseline_date'], '2026-11-26')
        self.assertEqual(result['days'][0]['date'], '2026-12-04')

    def test_recent_daily_readings_affect_forecast(self):
        previous = SimpleNamespace(
            timestamp=self.latest.timestamp - timedelta(days=1), temperature=29, ph=8.3,
        )
        result = build_water_forecast(
            season=self.season, latest=self.latest, readings=[previous, self.latest], datasets=self.datasets,
            thresholds=self.thresholds, today=self.today,
        )
        self.assertTrue(result['available'])
        self.assertEqual(result['days'][0]['values']['temperature'], 30.2)

    def test_all_four_sensors_continue_changing_after_day_three(self):
        self.latest.turbidity = 23
        self.latest.tds = 17016
        previous = SimpleNamespace(
            timestamp=self.latest.timestamp - timedelta(days=1),
            temperature=28, ph=8.2, turbidity=22, tds=16900,
        )
        result = build_water_forecast(
            season=self.season, latest=self.latest, readings=[previous, self.latest],
            datasets=self.datasets, thresholds=self.thresholds, today=self.today,
        )
        self.assertTrue(result['available'])
        self.assertEqual(set(result['days'][0]['values']), {'temperature', 'ph', 'turbidity', 'tds'})
        for parameter in ('temperature', 'ph', 'turbidity', 'tds'):
            self.assertNotEqual(result['days'][3]['values'][parameter], result['days'][6]['values'][parameter])

    def test_no_reading_is_unavailable(self):
        result = build_water_forecast(
            season=None, latest=None, readings=[], datasets=self.datasets,
            thresholds=self.thresholds, today=self.today,
        )
        self.assertFalse(result['available'])
