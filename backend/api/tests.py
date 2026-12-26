from django.contrib.auth.models import User
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.urls import reverse
from rest_framework.test import APITestCase


class SensorCalibrationFormulaTests(APITestCase):
    def test_tds_offset_multiplies_while_other_offsets_add(self):
        from .sensor_calibration import apply_calibration_value

        calibration = {
            'tds': {'scale': 1.5, 'offset': 2},
            'ph': {'scale': 1, 'offset': 6},
        }
        self.assertEqual(apply_calibration_value('tds', 100, calibration), 300)
        self.assertEqual(apply_calibration_value('ph', 1.3, calibration), 7.3)
        self.assertIsNone(apply_calibration_value('tds', None, calibration))


class FeedRecommendationSeasonDataTests(APITestCase):
    def test_active_batch_uses_saved_pond_count_and_weight_without_daily_metric(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from .models import Season
        from .views import FeederViewSet

        Season.objects.create(
            name='Batch 16', start_date=timezone.localdate() - timedelta(days=75),
            is_active=True, initial_shrimp_quantity=489000,
            current_shrimp_quantity=400000, average_shrimp_weight_grams=18.98,
        )
        with patch('api.ml_feed_recommend.fetch_today_weather', return_value={}), \
                patch('api.ml_feed_recommend.recommend_feed', return_value={}) as recommend:
            result = FeederViewSet()._build_ml_feed_recommendation(None)

        self.assertEqual(result['season']['stocks'], 400000)
        self.assertEqual(result['season']['abw_g'], 18.98)
        self.assertTrue(result['season']['started'])
        self.assertEqual(recommend.call_args.kwargs['current_stocks'], 400000)
        self.assertEqual(recommend.call_args.kwargs['abw_g'], 18.98)
        self.assertEqual(recommend.call_args.kwargs['initial_stocks'], 489000)

    def test_batch16_uses_sampling_and_recent_complete_feed_days_when_model_is_low(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from .models import Season, SeasonDataset
        from .views import FeederViewSet

        today = timezone.localdate()
        season = Season.objects.create(
            name='Batch 16', start_date=today - timedelta(days=75), is_active=True,
            current_shrimp_quantity=0, average_shrimp_weight_grams=0,
        )
        daily_slots = ['06:00', '09:30', '13:00', '16:30', '19:00']
        feed_totals = [98.5, 92, 84.5]
        feed_days = []
        for days_ago, total in enumerate(feed_totals, start=1):
            portions = [total / 5] * 5
            feed_days.append({
                'date': (today - timedelta(days=days_ago)).isoformat(),
                'total_feed_kg': total,
                **{f'{slot}_kg': amount for slot, amount in zip(daily_slots, portions)},
            })
        SeasonDataset.objects.create(
            season=season, batch_number=16, feeding_days=feed_days,
            sampling_rows=[{
                'sample_date': (today - timedelta(days=2)).isoformat(),
                'date_status': 'accepted', 'abw_g': 18.98,
                'biomass_kg': 2514, 'stocked_pcs': 489000,
            }],
        )
        low_plan = {
            'slots_kg': dict(zip(daily_slots, [0.82, 0.41, 0.14, 0.52, 0.39])),
            'total_kg': 2.28, 'base_total_kg': 28.45,
        }
        with patch('api.ml_feed_recommend.fetch_today_weather', return_value={}), \
                patch('api.ml_feed_recommend.recommend_feed', return_value=low_plan) as recommend:
            result = FeederViewSet()._build_ml_feed_recommendation(None)

        self.assertEqual(result['season']['abw_g'], 18.98)
        self.assertGreater(result['season']['stocks'], 100000)
        self.assertEqual(recommend.call_args.kwargs['initial_stocks'], 489000)
        self.assertEqual(result['recommendation_source'], 'recent_batch_records')
        self.assertEqual(result['total_kg'], 92)
        self.assertAlmostEqual(sum(result['slots_kg'].values()), 92)

    def test_old_or_incomplete_feed_days_do_not_override_model(self):
        from datetime import timedelta
        from django.utils import timezone
        from .ml_feed_recommend import calibrate_with_recent_batch_feeds

        today = timezone.localdate()
        plan = {'slots_kg': {'06:00': 2, '09:30': 2}, 'total_kg': 4}
        days = [
            {'date': (today - timedelta(days=20)).isoformat(),
             '06:00_kg': 20, '09:30_kg': 20, 'total_feed_kg': 40},
            {'date': (today - timedelta(days=1)).isoformat(),
             '06:00_kg': 20, 'total_feed_kg': 20},
        ]
        self.assertEqual(calibrate_with_recent_batch_feeds(plan, days, today)['total_kg'], 4)


class SourceBackedAnalyticsTests(APITestCase):
    def test_report_email_includes_printable_pdf(self):
        from datetime import datetime
        from django.core import mail
        from django.test import override_settings
        from django.utils import timezone
        from .models import Report
        from .views_reports import _email_report

        now = timezone.make_aware(datetime(2026, 10, 1, 8))
        report = Report(
            title='Batch 16 seasonal report', report_type='seasonal',
            start_date=now, end_date=now,
            summary={
                'season': {'name': 'Batch 16', 'is_active': True},
                'daily_rows': [{'date': f'2026-10-{day % 30 + 1:02d}',
                                'feed_kg': 5, 'avg_temperature': 29.4,
                                'avg_ph': 7.8} for day in range(80)],
                'totals': {'total_feed_kg': 5},
            },
            insights=[{'parameter': 'temperature', 'message': 'Within range.'}],
        )
        with override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend'):
            _email_report(report, 'recipient@example.com')

        self.assertEqual(len(mail.outbox), 1)
        attachments = mail.outbox[0].attachments
        pdfs = [item for item in attachments if item[0].endswith('.pdf')]
        self.assertEqual(len(pdfs), 1)
        self.assertEqual(pdfs[0][2], 'application/pdf')
        self.assertTrue(pdfs[0][1].startswith(b'%PDF-'))
        self.assertGreater(len(pdfs[0][1]), 1000)

    def test_season_excel_contains_overview_charts_and_record_sheets(self):
        from io import BytesIO
        from datetime import datetime
        from openpyxl import load_workbook
        from django.utils import timezone
        from .models import Report
        from .views_reports import _report_xlsx_bytes

        now = timezone.make_aware(datetime(2026, 10, 1, 8))
        report = Report(title='Batch 16', report_type='seasonal',
                        start_date=now, end_date=now)
        summary = {
            'season': {'name': 'Batch 16', 'is_active': True,
                       'current_shrimp_quantity': 700},
            'daily_rows': [
                {'date': '2026-10-01', 'shrimp_count': 700,
                 'shrimp_count_source': 'Latest saved season count (snapshot)',
                 'avg_weight_grams': 12, 'avg_daily_gain_g': 0.3,
                 'feed_kg': 5, 'weather_temperature': 30,
                 'weather_window': '13:00-16:00 Asia/Manila'},
                {'date': '2026-10-02', 'feed_kg': 6, 'weather_temperature': 31},
            ],
            'totals': {'total_feed_kg': 11},
            'source_records': {'feeding_days': [
                {'date': '2026-10-01', 'total_feed_kg': 5},
            ]},
        }
        workbook = load_workbook(BytesIO(_report_xlsx_bytes(report, summary)))
        self.assertEqual(workbook.active.title, 'Overview')
        self.assertIn('Feeding Records', workbook.sheetnames)
        self.assertIn('Charts', workbook.sheetnames)
        self.assertGreaterEqual(len(workbook['Charts']._charts), 2)
        daily = workbook['Season Daily']
        headers = [cell.value for cell in daily[1]]
        self.assertEqual(daily.cell(2, headers.index('ADG (g/day)') + 1).value, 0.3)
        self.assertEqual(daily.cell(2, headers.index('Shrimp qty (saved pcs)') + 1).value, 700)
        report.summary = summary
        report.save()
        self.client.force_authenticate(User.objects.create_user('report_admin', is_staff=True))
        response = self.client.get(f'/api/reports/{report.pk}/export_excel/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('spreadsheetml.sheet', response['Content-Type'])

    def test_afternoon_weather_averages_only_one_to_four_pm_hours(self):
        from datetime import date
        from unittest.mock import Mock, patch
        from django.core.cache import cache
        from .season_report_weather import afternoon_weather

        cache.clear()
        response = Mock()
        response.json.return_value = {'hourly': {
            'time': ['2026-10-01T12:00', '2026-10-01T13:00',
                     '2026-10-01T14:00', '2026-10-01T15:00',
                     '2026-10-01T16:00'],
            'temperature_2m': [45, 28, 30, 32, 30],
            'relative_humidity_2m': [20, 70, 72, 74, 76],
            'precipitation': [9, 0, 0.5, 0, 0.5],
            'weather_code': [0, 0, 0, 0, 0],
        }}
        with patch('requests.get', return_value=response):
            weather = afternoon_weather(date(2026, 10, 1), date(2026, 10, 1))
        self.assertEqual(weather['2026-10-01']['temperature'], 30)
        self.assertEqual(weather['2026-10-01']['humidity'], 73)
        self.assertEqual(weather['2026-10-01']['precipitation'], 1)

    def test_season_report_daily_rows_include_imported_feeding_and_sampling(self):
        from datetime import date, datetime, time
        from unittest.mock import patch
        from django.utils import timezone
        from .models import Season, SeasonDataset, SensorReading
        from .views_reports import _build_season_daily_rows

        season = Season.objects.create(name='Batch 16', start_date=date(2026, 9, 18),
                                       is_active=True, current_shrimp_quantity=700)
        SeasonDataset.objects.create(
            season=season, batch_number=16,
            feeding_days=[
                {'date': '2026-09-18', 'doc': 1, '06:00_kg': 1, '19:00_kg': 1,
                 'total_feed_kg': 5},
                {'date': '2026-09-19', 'doc': 2, 'total_feed_kg': 180,
                 'quality_flags': 'date_disagrees_with_doc'},
            ],
            sampling_rows=[
                {'sample_date': '2026-09-18', 'date_status': 'accepted',
                 'abw_g': 12, 'adg_g_day': 0.3},
                {'sample_date': '2026-09-20', 'date_status': 'source_date_conflicts_with_doc',
                 'abw_g': 30},
            ],
        )
        SensorReading.objects.create(
            timestamp=timezone.make_aware(datetime(2026, 10, 1, 8)),
            temperature=29, ph=8, turbidity=24, tds=18000,
        )
        start = timezone.make_aware(datetime.combine(date(2026, 9, 18), time.min))
        end = timezone.make_aware(datetime.combine(date(2026, 10, 2), time.max))
        with patch('api.views_reports.build_dataset_daily_rows', return_value=([], {})), \
             patch('api.views_reports.afternoon_weather', return_value={
                 '2026-09-18': {'temperature': 30, 'humidity': 75,
                                'precipitation': 1.2, 'condition': 'Rain',
                                'source': 'Open-Meteo historical hourly',
                                'window': '13:00-16:00 Asia/Manila'},
             }):
            rows = _build_season_daily_rows(start, end, season, {})
        by_date = {row['date']: row for row in rows}
        self.assertEqual(by_date['2026-09-18']['feed_kg'], 5)
        self.assertEqual(by_date['2026-09-18']['feed_events'], 2)
        self.assertEqual(by_date['2026-09-18']['avg_weight_grams'], 12)
        self.assertEqual(by_date['2026-09-18']['avg_daily_gain_g'], 0.3)
        self.assertEqual(by_date['2026-09-18']['shrimp_count'], 700)
        self.assertEqual(by_date['2026-09-18']['weather_temperature'], 30)
        self.assertEqual(by_date['2026-09-18']['weather_window'], '13:00-16:00 Asia/Manila')
        self.assertNotIn('2026-09-19', by_date)
        self.assertNotIn('2026-09-20', by_date)
        self.assertEqual(by_date['2026-10-01']['avg_temperature'], 29)

    def test_active_batch_uses_sensor_history_and_sampling_without_new_growth_rows(self):
        from datetime import datetime, time, timedelta
        from django.utils import timezone
        from .models import DailyGrowthMetric, Season, SeasonDataset, SensorReading, GrowthPrediction

        today = timezone.localdate()
        start = today - timedelta(days=8)
        sample = today - timedelta(days=2)
        season = Season.objects.create(
            name='Batch 16', start_date=start, is_active=True,
            initial_shrimp_quantity=1000, current_shrimp_quantity=700,
            average_shrimp_weight_grams=12,
        )
        SeasonDataset.objects.create(season=season, batch_number=16, sampling_rows=[
            {'sample_date': sample.isoformat(), 'date_status': 'accepted',
             'abw_g': 12, 'adg_g_day': 0.3, 'survival_pct': 80},
            {'sample_date': (today - timedelta(days=1)).isoformat(),
             'date_status': 'source_date_conflicts_with_doc', 'abw_g': 25,
             'survival_pct': 90},
        ])
        sensor_day = today - timedelta(days=5)
        SensorReading.objects.create(
            timestamp=timezone.make_aware(datetime.combine(sensor_day, time(8))),
            temperature=28, ph=7.5, turbidity=12, tds=800,
        )
        self.client.force_authenticate(User.objects.create_user('analytics_admin', is_staff=True))

        source = self.client.get(f'/api/seasons/{season.pk}/source_records/')
        self.assertEqual(source.status_code, 200)
        days = {row['date']: row for row in source.data['water_days']}
        self.assertEqual(days[sensor_day.isoformat()]['ph_am'], 7.5)
        self.assertEqual(days[sensor_day.isoformat()]['tds_am_ppm'], 800)
        self.assertIsNone(days[(sensor_day + timedelta(days=1)).isoformat()]['ph_am'])

        metrics = self.client.get(f'/api/seasons/{season.pk}/growth_metrics/')
        self.assertEqual(metrics.status_code, 200)
        metric_rows = metrics.data.get('results', []) if isinstance(metrics.data, dict) else metrics.data
        self.assertEqual(len(metric_rows), 1)
        self.assertEqual(metric_rows[0]['avg_weight_grams'], 12)
        self.assertEqual(metric_rows[0]['shrimp_count'], 700)
        self.assertFalse(DailyGrowthMetric.objects.filter(season=season).exists())

        predictions = self.client.get(f'/api/seasons/{season.pk}/growth_predictions/')
        self.assertEqual(predictions.status_code, 200)
        prediction_rows = predictions.data.get('results', []) if isinstance(predictions.data, dict) else predictions.data
        self.assertEqual(len(prediction_rows), 30)
        self.assertEqual(prediction_rows[0]['forecast_date'], (today + timedelta(days=1)).isoformat())
        self.assertFalse(GrowthPrediction.objects.filter(season=season).exists())


class FeederLiveTelemetryTests(APITestCase):
    def setUp(self):
        from django.core.cache import caches

        caches['feeder_live'].clear()

    def tearDown(self):
        from django.core.cache import caches

        caches['feeder_live'].clear()

    def test_device_upload_updates_live_distance_without_saving_each_minute(self):
        from datetime import timedelta
        from django.utils import timezone
        from .feeder_live import latest_feeder_sample, record_feeder_sample
        from .models import FeederTelemetry

        first = timezone.now()
        sample, saved = record_feeder_sample(distance_cm=25, now=first)
        self.assertTrue(saved)
        self.assertEqual(sample['distance_cm'], 25)
        sample, saved = record_feeder_sample(distance_cm=26, now=first + timedelta(minutes=1))
        self.assertFalse(saved)
        self.assertEqual(FeederTelemetry.objects.count(), 1)
        self.assertEqual(latest_feeder_sample(first + timedelta(minutes=1))['distance_cm'], 26)
        self.assertIsNone(latest_feeder_sample(first + timedelta(minutes=4)))

        sample, saved = record_feeder_sample(distance_cm=27, now=first + timedelta(minutes=7, seconds=1))
        self.assertTrue(saved)
        self.assertEqual(FeederTelemetry.objects.count(), 2)
        self.assertEqual(sample['distance_cm'], 27)

    def test_device_post_is_visible_to_page_and_no_echo_keeps_last_valid_sample(self):
        from .models import FeederTelemetry

        url = reverse('update_feeder_telemetry')
        response = self.client.post(url, {'device_id': 'wemos-feeder', 'distance_cm': '24.5'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['saved_history'])
        self.assertEqual(self.client.get(reverse('latest_feeder_telemetry')).data['distance_cm'], 24.5)

        response = self.client.post(url, {'device_id': 'wemos-feeder'})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['saved_history'])
        self.assertEqual(FeederTelemetry.objects.count(), 1)
        self.assertEqual(self.client.get(reverse('latest_feeder_telemetry')).data['distance_cm'], 24.5)


class ManualFeedingRecordTests(APITestCase):
    def setUp(self):
        from .models import Feeder

        self.admin = User.objects.create_user('feed_record_admin', password='example-password', is_staff=True)
        self.reader = User.objects.create_user('feed_record_reader', password='example-password')
        self.feeder = Feeder.objects.create(auto_enabled=False, capacity_current=1000)
        self.client.force_authenticate(self.admin)

    def test_manual_record_uses_selected_time_without_running_feeder(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import FeederTelemetry, FeedingLog

        fed_at = timezone.now() - timedelta(days=1)
        response = self.client.post('/api/feeder/manual-record/', {
            'portion_grams': 250, 'recorded_at': fed_at.isoformat(), 'notes': 'Hand fed pond',
        }, format='json')

        self.assertEqual(response.status_code, 201)
        record = FeedingLog.objects.get(pk=response.data['id'])
        self.assertEqual(record.feed_type, 'manual')
        self.assertTrue(record.is_manual_entry)
        self.assertEqual(record.portion_grams, 250)
        self.assertAlmostEqual((record.timestamp - fed_at).total_seconds(), 0, places=3)
        self.assertIn('Hand fed pond', record.notes)
        self.assertEqual(FeederTelemetry.objects.count(), 0)
        self.feeder.refresh_from_db()
        self.assertEqual(self.feeder.capacity_current, 1000)

        summary = self.client.get('/api/feeder/dispense_summary/').data
        self.assertEqual(summary['total_grams'], 250)
        self.assertIsNone(summary['last_command_at'])
        self.assertEqual(summary['basis'], 'recorded_feed_amounts')

    def test_manual_record_requires_manual_mode_and_create_privilege(self):
        from django.utils import timezone
        from .models import FeedingLog

        payload = {'portion_grams': 100, 'recorded_at': timezone.now().isoformat()}
        self.feeder.auto_enabled = True
        self.feeder.save(update_fields=['auto_enabled'])
        self.assertEqual(self.client.post('/api/feeder/manual-record/', payload, format='json').status_code, 409)
        self.feeder.auto_enabled = False
        self.feeder.save(update_fields=['auto_enabled'])

        self.client.force_authenticate(self.reader)
        self.assertEqual(self.client.post('/api/feeder/manual-record/', payload, format='json').status_code, 403)
        self.assertEqual(FeedingLog.objects.count(), 0)

    def test_delete_record_refreshes_totals_and_requires_delete_privilege(self):
        from .models import FeedingLog

        record = FeedingLog.objects.create(
            feeder=self.feeder, feed_type='scheduled', portion_grams=180,
            capacity_before=1000, capacity_after=820, notes='Auto feeding command',
        )
        url = f'/api/feeder/feeding-history/{record.pk}/'
        self.client.force_authenticate(self.reader)
        self.assertEqual(self.client.delete(url).status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertFalse(FeedingLog.objects.filter(pk=record.pk).exists())
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertEqual(self.client.get('/api/feeder/dispense_summary/').data['total_grams'], 0)
        self.feeder.refresh_from_db()
        self.assertEqual(self.feeder.capacity_current, 1000)

    def test_invalid_manual_record_is_rejected(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import FeedingLog

        url = '/api/feeder/manual-record/'
        self.assertEqual(self.client.post(url, {'portion_grams': 0, 'recorded_at': timezone.now().isoformat()}, format='json').status_code, 400)
        self.assertEqual(self.client.post(url, {'portion_grams': 100, 'recorded_at': (timezone.now() + timedelta(days=1)).isoformat()}, format='json').status_code, 400)
        self.assertEqual(FeedingLog.objects.count(), 0)


class AccountCreationTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user('account_admin', password='Admin-Example-7482', is_staff=True)
        self.member = User.objects.create_user('account_member', password='Member-Example-7482')
        self.payload = {
            'username': 'invited_user',
            'password': 'Invited-Example-7482',
            'password2': 'Invited-Example-7482',
            'email': 'invited@example.com',
        }

    def test_public_signup_is_denied(self):
        response = self.client.post(reverse('register'), self.payload)
        self.assertIn(response.status_code, (401, 403))
        self.assertFalse(User.objects.filter(username='invited_user').exists())

    def test_regular_user_cannot_create_accounts(self):
        self.client.force_authenticate(self.member)
        response = self.client.post(reverse('register'), self.payload)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(username='invited_user').exists())

    def test_admin_creates_regular_account_without_changing_identity(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(reverse('register'), {**self.payload, 'is_staff': True, 'is_superuser': True})
        self.assertEqual(response.status_code, 201)
        user = User.objects.get(username='invited_user')
        self.assertTrue(user.check_password(self.payload['password']))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertNotIn('password', response.data)
        self.assertEqual(self.client.get(reverse('current_user')).data, {'username': 'account_admin', 'is_admin': True, 'privileges': {'create': True, 'update': True, 'delete': True}})

    def test_duplicate_username_and_mismatched_passwords_are_rejected(self):
        self.client.force_authenticate(self.admin)
        for payload in [
            {**self.payload, 'username': self.member.username},
            {**self.payload, 'password2': 'different-password'},
        ]:
            self.assertEqual(self.client.post(reverse('register'), payload).status_code, 400)
        self.assertFalse(User.objects.filter(username='invited_user').exists())

    def test_profile_requires_login_and_reports_regular_user(self):
        self.assertIn(self.client.get(reverse('current_user')).status_code, (401, 403))
        self.client.force_authenticate(self.member)
        self.assertEqual(self.client.get(reverse('current_user')).data, {'username': 'account_member', 'is_admin': False, 'privileges': {'create': False, 'update': False, 'delete': False}})


class RequestedAccountSeedTests(APITestCase):
    def test_accounts_and_password_reset_do_not_create_activity(self):
        from io import StringIO
        from zoneinfo import ZoneInfo
        from django.core.management import call_command
        from .models import ActivityLog
        from .permissions import user_privileges

        output = StringIO()
        call_command('seed_demo_access', stdout=output)
        old_ray_password = next(line.split('temporary_password=')[1] for line in output.getvalue().splitlines() if 'username=ray.goco ' in line)
        self.assertEqual(User.objects.count(), 5)
        ray = User.objects.get(username='ray.goco')
        self.assertTrue(ray.is_staff)
        self.assertFalse(ray.is_superuser)
        self.assertEqual(ray.date_joined.astimezone(ZoneInfo('Asia/Manila')).date().isoformat(), '2026-10-16')
        self.assertEqual(user_privileges(ray), {'create': True, 'update': True, 'delete': True})
        for username in ('leizl.reyes.abas', 'mark.royan', 'darwin.baculo', 'felix.flores'):
            user = User.objects.get(username=username)
            self.assertFalse(user.is_staff)
            self.assertTrue(user.is_active)
            self.assertEqual(user_privileges(user), {'create': False, 'update': False, 'delete': False})
            self.assertEqual(user.date_joined.astimezone(ZoneInfo('Asia/Manila')).date().isoformat(), '2026-10-16')
        self.assertEqual(ActivityLog.objects.count(), 0)

        call_command('seed_demo_access', stdout=StringIO())
        self.assertEqual(User.objects.count(), 5)
        self.assertEqual(ActivityLog.objects.count(), 0)

        reset_output = StringIO()
        call_command('seed_demo_access', reset_passwords=True, stdout=reset_output)
        self.assertEqual(reset_output.getvalue().count('CREDENTIALS  username='), 5)
        new_ray_password = next(line.split('temporary_password=')[1] for line in reset_output.getvalue().splitlines() if 'username=ray.goco ' in line)
        ray.refresh_from_db()
        self.assertFalse(ray.check_password(old_ray_password))
        self.assertTrue(ray.check_password(new_ray_password))
        self.assertEqual(ActivityLog.objects.count(), 0)


class TemporaryRayActivityTests(APITestCase):
    def test_fixture_is_removable_without_touching_real_activity(self):
        from io import StringIO
        from zoneinfo import ZoneInfo
        from django.core.management import call_command
        from .models import ActivityLog

        ray = User.objects.create_user('ray.goco', password='Ray-Example-7482', is_staff=True)
        real = ActivityLog.objects.create(
            actor=ray, username=ray.username, privileges={}, action='visit',
            resource='page', record_id='/dashboard', record_label='Opened Dashboard',
        )
        call_command('seed_ray_test_activity', stdout=StringIO())
        fixture = ActivityLog.objects.exclude(pk=real.pk)
        self.assertEqual(fixture.count(), 25)
        self.assertEqual(set(fixture.values_list('action', flat=True)), {'visit', 'read', 'update'})
        dates = {value.astimezone(ZoneInfo('Asia/Manila')).date().isoformat() for value in fixture.values_list('occurred_at', flat=True)}
        self.assertIn('2026-10-17', dates)
        self.assertIn('2026-11-07', dates)
        self.assertTrue(all(log.test_batch for log in fixture))

        self.client.force_authenticate(ray)
        response = self.client.get('/api/activity-logs/?username=ray.goco')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('test_batch', response.data['results'][0])

        call_command('seed_ray_test_activity', stdout=StringIO())
        self.assertEqual(ActivityLog.objects.count(), 26)
        call_command('seed_ray_test_activity', delete=True, stdout=StringIO())
        self.assertEqual(list(ActivityLog.objects.values_list('pk', flat=True)), [real.pk])


class HistoricalBatchFeedingActivityTests(APITestCase):
    def test_batch16_latter_half_uses_source_dates_and_feeding_slots(self):
        from io import StringIO
        from zoneinfo import ZoneInfo
        from django.core.management import call_command
        from .models import ActivityLog

        mark = User.objects.create_user('mark.royan')
        admin = User.objects.create_user('audit_admin', is_staff=True)
        real = ActivityLog.objects.create(
            actor=mark, username=mark.username, action='visit', resource='page',
            record_id='/feeding', record_label='Opened Feeding',
        )
        call_command('import_mark_batch16_feeding_activity', stdout=StringIO())
        imported = ActivityLog.objects.filter(action='historical', username='mark.royan')
        self.assertEqual(imported.count(), 35)
        self.assertEqual(imported.order_by('occurred_at').first().record_id, 'batch16:2026-10-22')
        self.assertEqual(imported.order_by('-occurred_at').first().record_id, 'batch16:2026-11-25')
        self.assertGreater(len({log.occurred_at.astimezone(ZoneInfo('Asia/Manila')).time()
                                for log in imported}), 1)
        self.assertTrue(all(log.test_batch and log.privileges == {'create': False, 'update': False, 'delete': False}
                            for log in imported))
        self.assertTrue(all(any(change['field'] == 'attribution' and 'not a website login' in change['after']
                                for change in log.changes) for log in imported))

        self.client.force_authenticate(admin)
        response = self.client.get('/api/activity-logs/?action=historical&username=mark.royan')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 35)
        self.assertTrue(all(log['action'] == 'historical' for log in response.data['results']))
        call_command('import_mark_batch16_feeding_activity', stdout=StringIO())
        self.assertEqual(ActivityLog.objects.count(), 36)
        call_command('import_mark_batch16_feeding_activity', delete=True, stdout=StringIO())
        self.assertEqual(list(ActivityLog.objects.values_list('pk', flat=True)), [real.pk])


class WaterQualityLiveImportTests(APITestCase):
    def test_import_moves_workbook_readings_into_sensor_history_without_alerts(self):
        from io import StringIO
        from datetime import datetime
        from unittest.mock import patch
        from zoneinfo import ZoneInfo
        from django.core.management import call_command
        from .models import Alert, SensorReading, SimulatedSensorReading

        manila = ZoneInfo('Asia/Manila')
        first_timestamp = datetime(2026, 10, 1, tzinfo=manila)
        SimulatedSensorReading.objects.create(
            timestamp=first_timestamp, temperature=28.2, ph=8.35,
            source_file='water quality.xlsx',
        )
        existing = SensorReading.objects.create(turbidity=5.0, tds=250)
        SensorReading.objects.filter(pk=existing.pk).update(timestamp=first_timestamp)
        preserved = SensorReading.objects.create(temperature=29.5, ph=8.1)
        SensorReading.objects.filter(pk=preserved.pk).update(
            timestamp=datetime(2026, 10, 1, 0, 8, tzinfo=manila),
        )
        corrected = SensorReading.objects.create(temperature=29.1, ph=8.3, source_file='water quality.xlsx')
        SensorReading.objects.filter(pk=corrected.pk).update(
            timestamp=datetime(2026, 10, 7, 1, 4, tzinfo=manila),
        )
        genuine = SensorReading.objects.create(temperature=29.0, ph=8.31)
        SensorReading.objects.filter(pk=genuine.pk).update(
            timestamp=datetime(2026, 10, 7, 0, 56, tzinfo=manila),
        )

        with patch('api.management.commands.import_water_quality_live.timezone.now',
                   return_value=datetime(2026, 12, 1, tzinfo=manila)):
            call_command('import_water_quality_live', stdout=StringIO())
            call_command('import_water_quality_live', stdout=StringIO())

        self.assertEqual(SensorReading.objects.count(), 4887)
        self.assertEqual(SimulatedSensorReading.objects.count(), 0)
        self.assertEqual(Alert.objects.count(), 0)
        existing.refresh_from_db()
        self.assertEqual((existing.temperature, existing.ph, existing.turbidity, existing.tds),
                         (28.2, 8.35, 5.0, 250))
        self.assertEqual(existing.source_file, 'water_quality_all.xlsx')
        preserved.refresh_from_db()
        self.assertEqual((preserved.temperature, preserved.ph), (29.5, 8.1))
        corrected.refresh_from_db()
        self.assertEqual((corrected.temperature, corrected.ph, corrected.turbidity, corrected.tds),
                         (29.1, 8.41, 29.2, 20049))
        genuine.refresh_from_db()
        self.assertEqual(genuine.ph, 8.31)
        latest = SensorReading.objects.order_by('-timestamp').first()
        self.assertEqual((latest.temperature, latest.ph, latest.turbidity, latest.tds),
                         (26.7, 7.6, 22.8, 17032))

    def test_future_dated_rows_wait_until_their_timestamp(self):
        from io import StringIO
        from datetime import datetime
        from unittest.mock import patch
        from zoneinfo import ZoneInfo
        from django.core.management import call_command
        from .models import SensorReading

        manila = ZoneInfo('Asia/Manila')
        with patch('api.management.commands.import_water_quality_live.timezone.now',
                   return_value=datetime(2026, 10, 1, 0, 9, tzinfo=manila)):
            call_command('import_water_quality_live', stdout=StringIO())
        self.assertEqual(SensorReading.objects.count(), 2)
        with patch('api.management.commands.import_water_quality_live.timezone.now',
                   return_value=datetime(2026, 12, 1, tzinfo=manila)):
            call_command('import_water_quality_live', stdout=StringIO())
        self.assertEqual(SensorReading.objects.count(), 4887)


class HardwareCommandTests(APITestCase):
    def test_only_admin123_can_queue_output_commands_and_device_can_poll(self):
        from .models import ActivityLog, HardwareCommand

        admin123 = User.objects.create_user('admin123', password='Admin-Example-3812', is_staff=True)
        other_admin = User.objects.create_user('ray.goco', password='Ray-Example-3812', is_staff=True)
        url = '/api/hardware/commands/'
        poll_url = '/api/hardware/commands/poll/'

        self.assertIn(self.client.post(url, {'target': 'LED1', 'state': True}, format='json').status_code, (401, 403))
        self.client.force_authenticate(other_admin)
        self.assertEqual(self.client.post(url, {'target': 'LED1', 'state': True}, format='json').status_code, 403)
        self.client.force_authenticate(admin123)
        self.assertEqual(self.client.post(url, {'target': 'LED1', 'state': 'ON'}, format='json').status_code, 400)
        self.assertEqual(self.client.post(url, {'target': 'SERVO', 'state': True}, format='json').status_code, 400)
        self.assertFalse(HardwareCommand.objects.exists())

        first = self.client.post(url, {'target': 'LED1', 'state': True}, format='json')
        second = self.client.post(url, {'target': 'BUZZER', 'state': False}, format='json')
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertEqual(ActivityLog.objects.filter(resource='hardware command', username='admin123').count(), 2)

        self.client.force_authenticate(None)
        first_id = first.data['id']
        second_id = second.data['id']
        self.assertEqual(self.client.get(poll_url).content.decode(), f'id={first_id}&target=LED1&state=ON')
        self.assertEqual(self.client.get(f'{poll_url}?after={first_id}').content.decode(), f'id={second_id}&target=BUZZER&state=OFF')
        self.assertEqual(self.client.get(f'{poll_url}?after={second_id}').content.decode(), 'NONE')
        self.assertEqual(self.client.get(f'{poll_url}?latest=1').content.decode(), f'id={second_id}')


class HardwareStatusTests(APITestCase):
    def setUp(self):
        from .models import SensorReading
        self.admin = User.objects.create_user('admin123', is_staff=True)
        self.reading = SensorReading.objects.create(temperature=27, ph=7.2, turbidity=5, tds=200)

    def status(self):
        response = self.client.get('/api/hardware/status/?format=json')
        self.assertEqual(response.status_code, 200, (response.status_code, response.get('Location'), response.content[:200]))
        return response.json()

    def test_saved_ranges_and_exclusive_colors(self):
        from .models import Threshold
        self.client.force_authenticate(self.admin)
        self.assertEqual((self.status()['color'], self.status()['buzzer']), ('BLUE', 'OFF'))
        Threshold.objects.create(parameter='ph', min_value=7.3, max_value=8.5)
        self.assertEqual((self.status()['color'], self.status()['buzzer'], self.status()['out_of_range_count']), ('YELLOW', 'OFF', 1))
        self.assertIn('pH 7.2 is outside 7.3 to 8.5.', self.status()['issues'])
        self.reading.temperature = 40
        self.reading.save()
        self.assertEqual((self.status()['color'], self.status()['buzzer'], self.status()['out_of_range_count']), ('YELLOW', 'OFF', 2))
        self.reading.turbidity = 100
        self.reading.save()
        self.assertEqual((self.status()['color'], self.status()['buzzer'], self.status()['out_of_range_count']), ('RED', 'ON', 3))
        self.reading.tds = 999
        self.reading.save()
        self.assertEqual((self.status()['color'], self.status()['buzzer'], self.status()['out_of_range_count']), ('RED', 'ON', 4))

    def test_low_feeder_level_turns_red_and_recovery_restores_blue(self):
        from .models import Feeder, FeederTelemetry
        self.client.force_authenticate(self.admin)
        feeder = Feeder.objects.create(capacity_current=0, low_percent=15)
        FeederTelemetry.objects.create(device_id='wemos-feeder', distance_cm=37.4)
        self.assertEqual((self.status()['color'], self.status()['buzzer']), ('BLUE', 'OFF'))
        FeederTelemetry.objects.create(device_id='wemos-feeder', distance_cm=37.7)
        self.assertEqual((self.status()['color'], self.status()['buzzer'], self.status()['feeder_percent']), ('RED', 'ON', 15))
        FeederTelemetry.objects.create(device_id='wemos-feeder', distance_cm=25)
        self.assertEqual((self.status()['color'], self.status()['buzzer']), ('BLUE', 'OFF'))
        FeederTelemetry.objects.all().delete()
        self.assertEqual((self.status()['color'], self.status()['buzzer']), ('RED', 'ON'))
        feeder.capacity_current = feeder.capacity_max
        feeder.save()
        self.assertEqual((self.status()['color'], self.status()['buzzer']), ('BLUE', 'OFF'))

    def test_missing_and_stale_sensor_readings_are_red(self):
        from datetime import timedelta
        from django.utils import timezone
        self.client.force_authenticate(self.admin)
        self.reading.ph = None
        self.reading.save()
        self.assertEqual(self.status()['color'], 'RED')
        self.assertIn('pH reading is missing.', self.status()['issues'])
        self.reading.ph = 7.2
        self.reading.save()
        self.reading.__class__.objects.filter(pk=self.reading.pk).update(timestamp=timezone.now() - timedelta(seconds=31))
        self.assertEqual(self.status()['color'], 'RED')
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get('/api/hardware/status/').content.decode(), 'color=RED&buzzer=ON')
        self.assertEqual(self.client.get('/api/hardware/status/?format=json').status_code, 403)


class HardwareOutputReportTests(APITestCase):
    def test_device_report_is_visible_only_to_admin123(self):
        from .models import HardwareOutputState
        url = '/api/hardware/outputs/'
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {'color': 'PURPLE', 'buzzer': 'OFF', 'mode': 'AUTO'}).status_code, 400)
        self.assertEqual(self.client.post(url, {'color': 'BLUE', 'buzzer': 'OFF', 'mode': 'AUTO'}).status_code, 200)
        self.assertEqual(self.client.post(url, {'color': 'RED', 'buzzer': 'ON', 'mode': 'MANUAL'}).status_code, 200)
        self.assertEqual(HardwareOutputState.objects.count(), 1)

        other_admin = User.objects.create_user('ray.goco', is_staff=True)
        self.client.force_authenticate(other_admin)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_authenticate(User.objects.create_user('admin123', is_staff=True))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['color'], 'RED')
        self.assertEqual(response.data['buzzer'], 'ON')
        self.assertEqual(response.data['mode'], 'MANUAL')
        self.assertIsNotNone(response.data['reported_at'])


class RemoveSimulatedActivityMigrationTests(TransactionTestCase):
    def test_migration_deletes_generated_history_and_keeps_real_history(self):
        old_target = [('api', '0029_activitylog_simulated_events')]
        new_target = [('api', '0030_remove_simulated_activity')]
        executor = MigrationExecutor(connection)
        executor.migrate(old_target)
        OldActivityLog = executor.loader.project_state(old_target).apps.get_model('api', 'ActivityLog')
        OldActivityLog.objects.create(
            username='ray.goco', privileges={}, action='visit', resource='demo_activity',
            record_id='demo-ray-goco-20261016-visit', is_simulated=True,
        )
        OldActivityLog.objects.create(
            username='admin123', privileges={}, action='update', resource='season',
            record_id='42', is_simulated=False,
        )

        executor = MigrationExecutor(connection)
        executor.migrate(new_target)
        NewActivityLog = executor.loader.project_state(new_target).apps.get_model('api', 'ActivityLog')
        self.assertEqual(list(NewActivityLog.objects.values_list('username', flat=True)), ['admin123'])


class AccountPrivilegeTests(APITestCase):
    def setUp(self):
        from .models import Season
        self.user = User.objects.create_user('privilege_member', password='Member-Example-9482')
        self.admin = User.objects.create_user('privilege_admin', password='Admin-Example-9482', is_staff=True)
        self.season = Season.objects.create(user=self.user, name='S1', start_date='2026-01-01')
        self.client.force_authenticate(self.user)

    def grant(self, **privileges):
        from .permissions import set_user_privileges
        set_user_privileges(self.user, privileges)

    def test_read_only_can_read_but_cannot_mutate_or_control(self):
        self.assertEqual(self.client.get('/api/seasons/').status_code, 200)
        for method, url in [
            ('post', '/api/seasons/start/'),
            ('patch', f'/api/seasons/{self.season.pk}/'),
            ('delete', f'/api/seasons/{self.season.pk}/'),
            ('post', '/api/thresholds/update_all/'),
            ('post', '/api/feeder/servo_on/'),
            ('post', '/api/buzzer/control/'),
            ('post', '/api/reports/generate_daily/'),
            ('get', '/api/feeder/process_auto_feed/'),
        ]:
            with self.subTest(url=url):
                self.assertEqual(getattr(self.client, method)(url, {}, format='json').status_code, 403)

    def test_update_does_not_grant_create_or_delete(self):
        self.grant(update=True)
        url = f'/api/seasons/{self.season.pk}/'
        self.assertEqual(self.client.patch(url, {'notes': 'Updated'}, format='json').status_code, 200)
        self.assertEqual(self.client.post('/api/seasons/start/', {}, format='json').status_code, 403)
        self.assertEqual(self.client.delete(url).status_code, 403)

    def test_create_does_not_grant_update_or_delete(self):
        self.grant(create=True)
        response = self.client.post('/api/seasons/', {'name': 'S2', 'start_date': '2026-02-01'}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        url = f'/api/seasons/{self.season.pk}/'
        self.assertEqual(self.client.patch(url, {'notes': 'Forbidden'}, format='json').status_code, 403)
        self.assertEqual(self.client.delete(url).status_code, 403)
        self.assertEqual(self.client.post(f'{url}add_entry/', {'is_all': True}, format='json').status_code, 403)
        self.assertEqual(self.client.post('/api/feeder/servo_on/', {}, format='json').status_code, 403)
        self.assertEqual(self.client.post(reverse('register'), {}, format='json').status_code, 403)

    def test_delete_does_not_grant_create_or_update(self):
        self.grant(delete=True)
        url = f'/api/seasons/{self.season.pk}/'
        self.assertEqual(self.client.patch(url, {'notes': 'Forbidden'}, format='json').status_code, 403)
        self.assertEqual(self.client.post('/api/seasons/', {}, format='json').status_code, 403)
        self.assertEqual(self.client.delete(url).status_code, 204)

    def test_delete_season_removes_its_name_entries_and_history(self):
        from .models import HarvestEntry, Season, SeasonHistory

        self.grant(delete=True)
        self.season.end_date = '2026-03-01'
        self.season.is_active = False
        self.season.save(update_fields=['end_date', 'is_active'])
        HarvestEntry.objects.create(season=self.season, date='2026-01-10', amount=5)
        matching_history = SeasonHistory.objects.create(
            season_name=self.season.name, start_date=self.season.start_date,
            end_date=self.season.end_date,
        )
        other_history = SeasonHistory.objects.create(
            season_name='Other season', start_date='2026-02-01',
        )

        self.assertEqual(self.client.delete(f'/api/seasons/{self.season.pk}/').status_code, 204)
        self.assertFalse(Season.objects.filter(pk=self.season.pk).exists())
        self.assertFalse(HarvestEntry.objects.filter(season_id=self.season.pk).exists())
        self.assertFalse(SeasonHistory.objects.filter(pk=matching_history.pk).exists())
        self.assertTrue(SeasonHistory.objects.filter(pk=other_history.pk).exists())
        self.assertFalse(Season.objects.filter(name='S1').exists())

    def test_admin_can_assign_privileges_and_default_is_read_only(self):
        self.client.force_authenticate(self.admin)
        base = {'password': 'Invited-Example-9482', 'password2': 'Invited-Example-9482'}
        response = self.client.post(reverse('register'), {**base, 'username': 'create_and_update', 'privileges': {'create': True, 'update': True}}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.client.force_authenticate(User.objects.get(username='create_and_update'))
        self.assertEqual(self.client.get(reverse('current_user')).data['privileges'], {'create': True, 'update': True, 'delete': False})
        self.client.force_authenticate(self.admin)
        response = self.client.post(reverse('register'), {**base, 'username': 'viewer_only'}, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['privileges'], {'create': False, 'update': False, 'delete': False})


class ActivityLogTests(APITestCase):
    def setUp(self):
        from .models import Season
        from .permissions import set_user_privileges
        self.admin = User.objects.create_user('log_admin', password='Admin-Example-3482', is_staff=True)
        self.member = User.objects.create_user('log_member', password='Member-Example-3482')
        set_user_privileges(self.member, {'create': True, 'update': True, 'delete': True})
        self.season = Season.objects.create(user=self.member, name='Original season', start_date='2026-01-01')
        self.client.force_authenticate(self.member)

    def test_create_update_delete_keep_actor_and_before_after(self):
        from .models import ActivityLog
        response = self.client.post('/api/seasons/', {'name': 'New season', 'start_date': '2026-02-01'}, format='json')
        self.assertEqual(response.status_code, 201)
        created = ActivityLog.objects.get(action='create', record_id=str(response.data['id']), resource='season')
        self.assertEqual(created.username, 'log_member')
        self.assertEqual(created.privileges, {'create': True, 'update': True, 'delete': True})
        url = f'/api/seasons/{self.season.pk}/'
        self.assertEqual(self.client.patch(url, {'name': 'Renamed season'}, format='json').status_code, 200)
        updated = ActivityLog.objects.get(action='update', record_id=str(self.season.pk), resource='season')
        self.assertIn({'field': 'name', 'before': 'Original season', 'after': 'Renamed season'}, updated.changes)
        self.assertEqual(self.client.delete(url).status_code, 204)
        deleted = ActivityLog.objects.get(action='delete', record_id=str(self.season.pk), resource='season')
        self.assertEqual(deleted.record_label, 'Renamed season')
        self.assertIn({'field': 'name', 'before': 'Renamed season', 'after': None}, deleted.changes)

    def test_page_visit_is_recorded_for_actual_authenticated_request_once_per_day(self):
        from .models import ActivityLog

        self.client.force_authenticate(None)
        self.assertIn(self.client.post('/api/page-visits/', {'path': '/dashboard'}, format='json').status_code, (401, 403))
        self.client.force_authenticate(self.member)
        response = self.client.post('/api/page-visits/', {'path': '/dashboard'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['recorded'])
        visit = ActivityLog.objects.get(action='visit')
        self.assertEqual(visit.username, 'log_member')
        self.assertEqual(visit.record_label, 'Opened Dashboard')
        self.assertEqual(visit.record_id, '/dashboard')
        self.assertFalse(self.client.post('/api/page-visits/', {'path': '/dashboard'}, format='json').data['recorded'])
        self.assertEqual(self.client.post('/api/page-visits/', {'path': '/unknown'}, format='json').status_code, 400)
        self.assertEqual(ActivityLog.objects.count(), 1)

        self.client.force_authenticate(self.admin)
        response = self.client.get('/api/activity-logs/?action=visit&username=log_member')
        self.assertEqual(response.data['count'], 1)

    def test_logs_and_account_privileges_are_admin_only(self):
        for url in ['/api/activity-logs/', '/api/account-access/']:
            self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_authenticate(None)
        for url in ['/api/activity-logs/', '/api/account-access/']:
            self.assertIn(self.client.get(url).status_code, (401, 403))
        self.client.force_authenticate(self.admin)
        for url in ['/api/activity-logs/', '/api/account-access/']:
            self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post('/api/activity-logs/', {}, format='json').status_code, 405)

    def test_account_creation_records_privileges_but_no_passwords(self):
        import json
        from .models import ActivityLog
        self.client.force_authenticate(self.admin)
        password = 'Private-Example-6482'
        response = self.client.post(reverse('register'), {'username': 'logged_invitation', 'password': password, 'password2': password, 'privileges': {'create': True}}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        entry = ActivityLog.objects.get(resource='user', record_id=str(User.objects.get(username='logged_invitation').pk))
        self.assertEqual(entry.username, 'log_admin')
        self.assertEqual(entry.action, 'create')
        self.assertIn({'field': 'privileges', 'before': None, 'after': {'create': True, 'update': False, 'delete': False}}, entry.changes)
        stored = json.dumps(entry.changes)
        self.assertNotIn(password, stored)
        self.assertNotIn('password', stored)
        self.assertNotIn('pbkdf2', stored)

    def test_failed_requests_do_not_create_activity(self):
        from .models import ActivityLog
        self.assertEqual(self.client.patch(f'/api/seasons/{self.season.pk}/', {'start_date': 'invalid-date'}, format='json').status_code, 400)
        self.assertFalse(ActivityLog.objects.exists())

    def test_bulk_season_update_is_recorded(self):
        from .models import ActivityLog
        response = self.client.post(f'/api/seasons/{self.season.pk}/add_entry/', {'date': '2026-03-01', 'amount': 200, 'unit': 'kg', 'is_all': True}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        entry = ActivityLog.objects.get(resource='season', record_id=str(self.season.pk), action='update')
        self.assertIn({'field': 'is_active', 'before': True, 'after': False}, entry.changes)
        self.assertTrue(ActivityLog.objects.filter(resource='harvest entry', action='create', username='log_member').exists())

    def test_admin_filters_logs_and_cannot_edit_or_delete_them(self):
        from .models import ActivityLog
        self.client.patch(f'/api/seasons/{self.season.pk}/', {'notes': 'Tracked change'}, format='json')
        self.client.force_authenticate(self.admin)
        response = self.client.get('/api/activity-logs/?action=update&username=log_member&search=Original')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        entry = ActivityLog.objects.get()
        self.assertEqual(self.client.patch(f'/api/activity-logs/{entry.pk}/', {}, format='json').status_code, 405)
        self.assertEqual(self.client.delete(f'/api/activity-logs/{entry.pk}/').status_code, 405)

    def test_log_keeps_username_when_actor_is_deleted(self):
        from .models import ActivityLog
        self.client.patch(f'/api/seasons/{self.season.pk}/', {'notes': 'Tracked change'}, format='json')
        entry = ActivityLog.objects.get(resource='season', action='update')
        self.member.delete()
        entry.refresh_from_db()
        self.assertIsNone(entry.actor)
        self.assertEqual(entry.username, 'log_member')


    def test_sensor_record_creation_is_logged(self):
        from .models import ActivityLog
        response = self.client.post('/api/sensors/', {'temperature': 29, 'ph': 7.5, 'turbidity': 10, 'tds': 800}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(ActivityLog.objects.filter(resource='sensor reading', action='create', username='log_member').exists())

    def test_jwt_user_is_identified_by_audit_middleware(self):
        from rest_framework_simplejwt.tokens import AccessToken
        from .models import ActivityLog
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {AccessToken.for_user(self.member)}')
        response = self.client.patch(f'/api/seasons/{self.season.pk}/', {'notes': 'JWT actor change'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ActivityLog.objects.get().username, 'log_member')


class SharedPondRecordTests(APITestCase):
    def setUp(self):
        from .models import Season, HarvestEntry, DailyGrowthMetric
        self.admin = User.objects.create_user('pond_admin', password='Admin-Example-5482', is_staff=True)
        self.member = User.objects.create_user('pond_member', password='Member-Example-5482')
        self.season = Season.objects.create(user=self.admin, name='Shared S1', start_date='2026-01-01', is_active=True)
        self.harvest = HarvestEntry.objects.create(season=self.season, date='2026-02-01', amount=200, unit='kg')
        self.metric = DailyGrowthMetric.objects.create(season=self.season, date='2026-01-02', shrimp_count=1000, avg_weight_grams=8)
        self.client.force_authenticate(self.member)

    def grant(self, **privileges):
        from .permissions import set_user_privileges
        set_user_privileges(self.member, privileges)

    def test_viewer_reads_shared_season_harvest_and_growth(self):
        response = self.client.get('/api/seasons/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['id'] for row in response.data], [self.season.pk])
        self.assertEqual(self.client.get('/api/seasons/current/').data['id'], self.season.pk)
        for url in [f'/api/seasons/{self.season.pk}/', f'/api/harvest-entries/{self.harvest.pk}/', f'/api/growth-metrics/{self.metric.pk}/', f'/api/seasons/{self.season.pk}/growth_predictions/']:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(self.client.patch(f'/api/seasons/{self.season.pk}/', {'notes': 'Forbidden'}, format='json').status_code, 403)
        self.assertEqual(self.client.delete(f'/api/harvest-entries/{self.harvest.pk}/').status_code, 403)
        self.assertEqual(self.client.get('/api/activity-logs/').status_code, 403)

    def test_writer_updates_admin_record_and_log_identifies_actual_actor(self):
        from .models import ActivityLog
        self.grant(update=True)
        response = self.client.patch(f'/api/seasons/{self.season.pk}/', {'notes': 'Changed by member'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.season.refresh_from_db()
        self.assertEqual(self.season.user, self.admin)
        self.assertEqual(self.season.notes, 'Changed by member')
        entry = ActivityLog.objects.get(resource='season', action='update')
        self.assertEqual(entry.username, self.member.username)
        self.assertEqual(self.client.delete(f'/api/seasons/{self.season.pk}/').status_code, 403)

    def test_create_and_delete_privileges_work_on_shared_harvest(self):
        self.grant(create=True)
        response = self.client.post(f'/api/seasons/{self.season.pk}/add_entry/', {'date': '2026-02-02', 'amount': 50, 'unit': 'kg'}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.season.refresh_from_db()
        self.assertEqual(self.season.total_harvest_kg, 250)
        self.assertEqual(self.client.delete(f'/api/harvest-entries/{self.harvest.pk}/').status_code, 403)
        self.grant(delete=True)
        self.assertEqual(self.client.delete(f'/api/harvest-entries/{self.harvest.pk}/').status_code, 204)
        self.season.refresh_from_db()
        self.assertEqual(self.season.total_harvest_kg, 50)

    def test_starting_shared_season_updates_existing_active_season_and_is_audited(self):
        from .models import ActivityLog
        self.grant(create=True)
        payload = {'name': 'Shared S2', 'start_date': '2026-03-01'}
        self.assertEqual(self.client.post('/api/seasons/start/', payload, format='json').status_code, 403)
        self.grant(create=True, update=True)
        response = self.client.post('/api/seasons/start/', payload, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.season.refresh_from_db()
        self.assertFalse(self.season.is_active)
        entry = ActivityLog.objects.get(resource='season', record_id=str(self.season.pk), action='update')
        self.assertEqual(entry.username, self.member.username)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get('/api/seasons/current/').data['id'], response.data['id'])

    def test_duplicate_season_names_are_rejected_across_creators(self):
        self.grant(create=True, update=True)
        payload = {'name': 'shared s1', 'start_date': '2026-03-01'}
        for url in ['/api/seasons/', '/api/seasons/start/']:
            self.assertEqual(self.client.post(url, payload, format='json').status_code, 400)
        self.season.refresh_from_db()
        self.assertTrue(self.season.is_active)


class AccountManagementTests(APITestCase):
    def setUp(self):
        from .models import Season, HarvestEntry, SeasonHistory
        from .permissions import set_user_privileges
        self.admin = User.objects.create_user('manager_admin', password='Admin-Example-8482', is_staff=True)
        self.member = User.objects.create_user('managed_member', password='Member-Example-8482', email='old@example.com')
        set_user_privileges(self.member, {'create': True, 'update': True, 'delete': True})
        self.season = Season.objects.create(user=self.member, name='Preserved season', start_date='2026-01-01')
        self.harvest = HarvestEntry.objects.create(season=self.season, date='2026-02-01', amount=200, unit='kg')
        self.history = SeasonHistory.objects.create(user=self.member, season_name=self.season.name, start_date='2026-01-01')
        self.client.force_authenticate(self.admin)
        self.url = f'/api/accounts/{self.member.pk}/'

    def test_admin_edits_profile_and_privileges_with_audit_details(self):
        from .models import ActivityLog
        response = self.client.patch(self.url, {'username': 'renamed_member', 'first_name': 'Dan', 'last_name': 'Updated', 'email': 'new@example.com', 'privileges': {'create': False, 'update': True, 'delete': False}}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['email'], 'new@example.com')
        self.assertEqual(response.data['name'], 'Dan Updated')
        self.assertEqual(response.data['privileges'], {'create': False, 'update': True, 'delete': False})
        self.member.refresh_from_db()
        self.assertTrue(self.member.check_password('Member-Example-8482'))
        self.assertFalse(self.member.is_staff)
        entry = ActivityLog.objects.get(resource='user', record_id=str(self.member.pk), action='update')
        self.assertEqual(entry.username, self.admin.username)
        self.assertIn({'field': 'email', 'before': 'old@example.com', 'after': 'new@example.com'}, entry.changes)
        self.assertIn({'field': 'privileges', 'before': {'create': True, 'update': True, 'delete': True}, 'after': {'create': False, 'update': True, 'delete': False}}, entry.changes)

    def test_regular_users_and_anonymous_cannot_manage_accounts(self):
        self.client.force_authenticate(self.member)
        for method in ['get', 'patch', 'delete']:
            self.assertEqual(getattr(self.client, method)(self.url, {}, format='json').status_code, 403)
        self.client.force_authenticate(None)
        self.assertIn(self.client.patch(self.url, {}, format='json').status_code, (401, 403))

    def test_revoking_privileges_blocks_existing_account(self):
        response = self.client.patch(self.url, {'privileges': {'create': False, 'update': False, 'delete': False}}, format='json')
        self.assertEqual(response.status_code, 200)
        self.client.force_authenticate(self.member)
        self.assertEqual(self.client.get('/api/seasons/').status_code, 200)
        self.assertEqual(self.client.patch(f'/api/seasons/{self.season.pk}/', {'notes': 'Forbidden'}, format='json').status_code, 403)
        self.assertEqual(self.client.delete(f'/api/harvest-entries/{self.harvest.pk}/').status_code, 403)

    def test_account_deletion_preserves_pond_records_and_activity(self):
        from .models import ActivityLog, HarvestEntry
        self.client.force_authenticate(self.member)
        self.client.patch(f'/api/seasons/{self.season.pk}/', {'notes': 'Before deleting user'}, format='json')
        old_log = ActivityLog.objects.get(resource='season', action='update')
        self.client.force_authenticate(self.admin)
        member_id = self.member.pk
        self.assertEqual(self.client.delete(self.url).status_code, 204)
        self.assertFalse(User.objects.filter(pk=member_id).exists())
        self.season.refresh_from_db()
        self.history.refresh_from_db()
        old_log.refresh_from_db()
        self.assertIsNone(self.season.user_id)
        self.assertIsNone(self.history.user_id)
        self.assertTrue(HarvestEntry.objects.filter(pk=self.harvest.pk).exists())
        self.assertIsNone(old_log.actor_id)
        self.assertEqual(old_log.username, 'managed_member')
        deleted = ActivityLog.objects.get(resource='user', record_id=str(member_id), action='delete')
        self.assertEqual(deleted.username, self.admin.username)
        self.assertEqual(deleted.record_label, 'managed_member')
        self.assertEqual(self.client.get(f'/api/seasons/{self.season.pk}/').status_code, 200)

    def test_self_deletion_deactivation_and_role_changes_are_blocked(self):
        url = f'/api/accounts/{self.admin.pk}/'
        self.assertEqual(self.client.delete(url).status_code, 400)
        self.assertEqual(self.client.patch(url, {'is_active': False}, format='json').status_code, 400)
        self.assertEqual(self.client.patch(url, {'privileges': {'create': False}}, format='json').status_code, 400)
        self.assertEqual(self.client.patch(self.url, {'is_staff': True}, format='json').status_code, 400)
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_staff)
        current = next(row for row in self.client.get('/api/account-access/').data if row['id'] == self.admin.pk)
        self.assertTrue(current['is_current_user'])

    def test_invalid_email_and_duplicate_username_are_rejected(self):
        for changes in [{'email': 'invalid-email'}, {'username': self.admin.username}]:
            self.assertEqual(self.client.patch(self.url, changes, format='json').status_code, 400)
        self.member.refresh_from_db()
        self.assertEqual(self.member.email, 'old@example.com')
        self.assertEqual(self.member.username, 'managed_member')


class ConnectionAlertRecoveryTests(APITestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.user = User.objects.create_user('connection_viewer')
        self.client.force_authenticate(self.user)

    def alert(self, parameter, value=None):
        from .models import Alert
        return Alert.objects.create(parameter=parameter, severity='critical', value=value, message='Disconnected')

    def test_history_filters_show_read_yellow_warning_and_recorded_disconnect(self):
        from .models import Alert
        disconnect = self.alert('sensor_offline')
        warning = Alert.objects.create(parameter='temperature', severity='warning',
                                       value=30.5, message='Recorded high temperature', resolved=True)
        response = self.client.get('/api/alerts/?severity=warning&read=true')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['id'] for row in response.data['results']], [warning.id])
        self.assertTrue(response.data['results'][0]['timestamp'])
        summary = self.client.get('/api/alerts/history_summary/')
        self.assertEqual(summary.status_code, 200)
        self.assertEqual(summary.data['read'], 1)
        self.assertEqual(summary.data['unread'], 1)
        self.assertEqual(summary.data['critical'], 1)
        self.assertEqual(summary.data['warning'], 1)
        self.assertTrue(Alert.objects.filter(pk=disconnect.pk, resolved=False).exists())

    def test_historical_gap_and_threshold_warning_are_read_and_idempotent(self):
        from datetime import timedelta
        from io import StringIO
        from django.core.management import call_command
        from django.utils import timezone
        from .models import Alert, SensorReading, Threshold

        first = timezone.now() - timedelta(hours=3)
        second = first + timedelta(hours=1)
        Threshold.objects.create(parameter='temperature', min_value=25, max_value=30, unit=' C')
        SensorReading.objects.bulk_create([
            SensorReading(timestamp=first, temperature=28),
            SensorReading(timestamp=second, temperature=30.5),
        ])
        output = StringIO()
        call_command('backfill_sensor_alert_history', gap_minutes=30,
                     max_warnings=5, apply=True, stdout=output)
        call_command('backfill_sensor_alert_history', gap_minutes=30,
                     max_warnings=5, apply=True, stdout=output)

        self.assertEqual(Alert.objects.count(), 2)
        gap = Alert.objects.get(message__startswith='Historical sensor disconnection:')
        warning = Alert.objects.get(message__startswith='Historical threshold warning:')
        self.assertEqual(gap.timestamp, first + timedelta(minutes=30))
        self.assertEqual(warning.timestamp, second)
        self.assertTrue(gap.resolved and warning.resolved)
        self.assertFalse(gap.email_sent or warning.email_sent)
        self.assertEqual(gap.severity, 'critical')
        self.assertIn('readings stopped reaching the system', gap.message)

    def test_previous_read_gap_becomes_critical_outage_without_changing_its_time(self):
        from io import StringIO
        from django.core.management import call_command
        from .models import Alert

        gap = Alert.objects.create(
            parameter='sensor_offline', severity='warning', resolved=True,
            message='Historical sensor data gap: no saved readings from 2026-11-30 22:32 to '
                    '2026-12-02 16:40 (2528 minutes). Sensor disconnection is unconfirmed.',
        )
        original_time = gap.timestamp
        call_command('backfill_sensor_alert_history', apply=True, stdout=StringIO())
        gap.refresh_from_db()
        self.assertEqual(gap.timestamp, original_time)
        self.assertEqual(gap.severity, 'critical')
        self.assertTrue(gap.resolved)
        self.assertIn('Historical sensor disconnection:', gap.message)
        self.assertIn('Connection restored', gap.message)
        self.assertEqual(Alert.objects.count(), 1)

    def test_saved_alerts_remain_readable_if_reconciliation_fails(self):
        from unittest.mock import patch
        saved = self.alert('ph', value=9)
        with patch('api.views.AlertService.recover_alerts', side_effect=RuntimeError('telemetry failed')):
            response = self.client.get('/api/alerts/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['id'], saved.id)

    def test_disconnected_feeder_alert_survives_reconciliation_failure(self):
        from unittest.mock import patch
        from .models import Alert, Feeder
        from .alert_service import AlertService

        Feeder.objects.create()
        with patch('api.views.AlertService.recover_alerts', side_effect=RuntimeError('sensor history failed')):
            with patch.object(AlertService, 'notify_alert_async'):
                response = self.client.get('/api/alerts/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Alert.objects.filter(parameter='feeder_connection', resolved=False).count(), 1)
        self.assertEqual(response.data['count'], 1)

    def test_fresh_sensor_packet_marks_only_recovered_disconnects_read(self):
        from .models import Alert, SensorReading
        offline = self.alert('sensor_offline')
        temperature = self.alert('temperature')
        missing_ph = self.alert('ph')
        unsafe_temperature = self.alert('temperature', value=40)
        original_time = offline.timestamp
        SensorReading.objects.create(temperature=0, ph=None, turbidity=10, tds=800)
        for alert in (offline, temperature, missing_ph, unsafe_temperature):
            alert.refresh_from_db()
        self.assertTrue(offline.resolved)
        self.assertTrue(temperature.resolved)
        self.assertFalse(missing_ph.resolved)
        self.assertFalse(unsafe_temperature.resolved)
        self.assertEqual(offline.timestamp, original_time)
        self.assertEqual(Alert.objects.count(), 4)
        self.assertIn('Automatically marked as read', offline.message)

    def test_ultrasonic_recovery_preserves_low_feed_alert_and_history(self):
        from .models import Alert, FeederTelemetry
        connection = self.alert('feeder_connection')
        low_feed = self.alert('feeder_level', value=35)
        FeederTelemetry.objects.create(distance_cm=None)
        connection.refresh_from_db()
        self.assertFalse(connection.resolved)
        FeederTelemetry.objects.create(distance_cm=38)
        connection.refresh_from_db()
        low_feed.refresh_from_db()
        self.assertTrue(connection.resolved)
        self.assertFalse(low_feed.resolved)
        self.assertEqual(Alert.objects.count(), 2)

    def test_stale_packets_do_not_resolve_alerts(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import SensorReading, FeederTelemetry
        from .alert_service import AlertService
        reading = SensorReading.objects.create(temperature=28, ph=7, turbidity=10, tds=800)
        telemetry = FeederTelemetry.objects.create(distance_cm=23)
        reading.timestamp = telemetry.timestamp = timezone.now() - timedelta(minutes=3)
        offline = self.alert('sensor_offline')
        connection = self.alert('feeder_connection')
        AlertService.recover_alerts(reading, telemetry)
        offline.refresh_from_db()
        connection.refresh_from_db()
        self.assertFalse(offline.resolved)
        self.assertFalse(connection.resolved)

    def test_alert_list_detects_php_inserts_and_summary_counts_only_unread(self):
        from .models import SensorReading, FeederTelemetry, Alert
        offline = self.alert('sensor_offline')
        connection = self.alert('feeder_connection')
        # Bulk inserts model the PHP upload path, which bypasses post_save signals.
        SensorReading.objects.bulk_create([SensorReading(temperature=28, ph=7, turbidity=10, tds=800)])
        FeederTelemetry.objects.bulk_create([FeederTelemetry(distance_cm=23)])
        response = self.client.get('/api/alerts/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 2)
        self.assertTrue(all(alert['resolved'] for alert in response.data['results']))
        self.assertEqual(Alert.objects.filter(resolved=False).count(), 0)
        summary = self.client.get('/api/alerts/summary/')
        self.assertEqual(summary.status_code, 200)
        self.assertEqual(summary.data['total'], 0)

    def test_new_disconnection_after_recovery_creates_new_unread_alert(self):
        from unittest.mock import patch
        from .models import SensorReading, Alert
        from .alert_service import AlertService
        previous = self.alert('ph')
        SensorReading.objects.create(temperature=28, ph=7, turbidity=10, tds=800)
        missing = SensorReading.objects.create(temperature=28, ph=None, turbidity=10, tds=800)
        with patch.object(AlertService, 'notify_alert_async'):
            AlertService.check_disconnected_sensors(missing)
        previous.refresh_from_db()
        self.assertTrue(previous.resolved)
        self.assertEqual(Alert.objects.filter(parameter='ph', resolved=False).count(), 1)
        self.assertEqual(Alert.objects.filter(parameter='ph').count(), 2)


class WaterQualitySettingsRangeTests(APITestCase):
    def setUp(self):
        from .models import Threshold

        self.client.force_authenticate(User.objects.create_user('water_quality_viewer'))
        self.ranges = {
            'temperature': (25, 30), 'ph': (6.5, 8.5),
            'turbidity': (1, 25), 'tds': (20, 325),
        }
        for parameter, (minimum, maximum) in self.ranges.items():
            Threshold.objects.create(parameter=parameter, min_value=minimum, max_value=maximum)

    def test_all_readings_within_settings_ranges_are_good_even_if_model_disagrees(self):
        from unittest.mock import patch
        from .models import SensorReading

        SensorReading.objects.bulk_create([
            SensorReading(temperature=25, ph=7.2, turbidity=1, tds=20),
        ])
        model_result = {'status': 'poor', 'ml_class': 'Severe', 'quality_score': 0}
        with patch('api.ml_water_quality.predict_water_quality', return_value=model_result):
            response = self.client.get('/api/water-quality/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'good')
        self.assertEqual(response.data['threshold_score'], 100)
        self.assertEqual(response.data['issues'], [])
        for parameter in self.ranges:
            self.assertEqual(response.data['parameters'][parameter]['status'], 'optimal')
            self.assertEqual(response.data['parameters'][parameter]['label_tone'], 'good')

    def test_reading_outside_saved_range_is_poor(self):
        from unittest.mock import patch
        from .models import SensorReading

        SensorReading.objects.bulk_create([
            SensorReading(temperature=26, ph=6.4, turbidity=2, tds=25),
        ])
        with patch('api.ml_water_quality.predict_water_quality', return_value=None):
            response = self.client.get('/api/water-quality/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'poor')
        self.assertEqual(response.data['parameters']['ph']['label_tone'], 'bad')
        self.assertEqual(response.data['threshold_score'], 75)


class RangeAlertRecoveryTests(APITestCase):
    def setUp(self):
        from django.core.cache import cache
        from .models import Threshold
        cache.clear()
        self.ranges = {'temperature': (25, 32), 'ph': (6, 9), 'turbidity': (0, 20), 'tds': (500, 1200)}
        for param, (low, high) in self.ranges.items():
            Threshold.objects.create(parameter=param, min_value=low, max_value=high)
        self.user = User.objects.create_user('range_viewer')
        self.client.force_authenticate(self.user)

    def alert(self, parameter, value, severity='warning'):
        from .models import Alert
        return Alert.objects.create(parameter=parameter, value=value, severity=severity, message='Out of range')

    def test_normal_reading_resolves_all_severities_and_preserves_history(self):
        from .models import SensorReading, Alert
        alerts = [self.alert(param, high + 10, severity) for param, (_, high) in self.ranges.items() for severity in ('low', 'high', 'warning', 'critical')]
        originals = [(alert.pk, alert.value, alert.timestamp) for alert in alerts]
        SensorReading.objects.create(temperature=25, ph=9, turbidity=0, tds=1200)
        self.assertEqual(Alert.objects.count(), 16)
        self.assertFalse(Alert.objects.filter(resolved=False).exists())
        for pk, value, timestamp in originals:
            alert = Alert.objects.get(pk=pk)
            self.assertEqual((alert.value, alert.timestamp), (value, timestamp))
            self.assertIn('within range', alert.message)

    def test_out_of_range_null_and_stale_values_leave_alerts_unread(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import SensorReading, Alert
        from .alert_service import AlertService
        for param in self.ranges:
            self.alert(param, 99)
        SensorReading.objects.create(temperature=40, ph=None, turbidity=21, tds=400)
        self.assertEqual(Alert.objects.filter(resolved=False).count(), 4)
        reading = SensorReading(temperature=28, ph=7, turbidity=10, tds=800, timestamp=timezone.now() - timedelta(minutes=2))
        AlertService.recover_alerts(sensor_reading=reading)
        self.assertEqual(Alert.objects.filter(resolved=False).count(), 4)

    def test_php_readings_recover_matching_ranges_on_summary(self):
        from .models import SensorReading
        temperature = self.alert('temperature', 40)
        ph = self.alert('ph', 10)
        SensorReading.objects.bulk_create([SensorReading(temperature=28, ph=10, turbidity=10, tds=800)])
        response = self.client.get('/api/alerts/summary/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['total'], 1)
        temperature.refresh_from_db()
        ph.refresh_from_db()
        self.assertTrue(temperature.resolved)
        self.assertFalse(ph.resolved)

    def test_new_range_breach_after_recovery_creates_new_alert(self):
        from unittest.mock import patch
        from .models import SensorReading, Alert
        from .alert_service import AlertService
        previous = self.alert('temperature', 40)
        SensorReading.objects.create(temperature=28, ph=7, turbidity=10, tds=800)
        unsafe = SensorReading.objects.create(temperature=40, ph=7, turbidity=10, tds=800)
        with patch.object(AlertService, 'notify_alert_async'):
            AlertService.check_reading_and_create_alerts(unsafe)
        previous.refresh_from_db()
        self.assertTrue(previous.resolved)
        self.assertEqual(Alert.objects.filter(parameter='temperature', resolved=False).count(), 1)
        self.assertEqual(Alert.objects.filter(parameter='temperature').count(), 2)

    def test_feeder_level_recovers_only_below_low_distance(self):
        from .models import FeederTelemetry
        alert = self.alert('feeder_level', 35)
        for distance in (None, 40, 43.5):
            FeederTelemetry.objects.create(distance_cm=distance)
            alert.refresh_from_db()
            self.assertFalse(alert.resolved)
        FeederTelemetry.objects.create(distance_cm=23)
        alert.refresh_from_db()
        self.assertTrue(alert.resolved)
        self.assertEqual(alert.value, 35)

    def test_feeder_level_alert_at_15_percent_and_recovers(self):
        from unittest.mock import patch
        from .alert_service import AlertService
        from .models import FeederTelemetry, Alert
        with patch.object(AlertService, 'notify_alert_async'):
            FeederTelemetry.objects.create(distance_cm=37.4)
            self.assertFalse(AlertService.check_feeder_level())
            FeederTelemetry.objects.create(distance_cm=37.7)
            created = AlertService.check_feeder_level()
            self.assertEqual(len(created), 1)
            self.assertEqual((created[0].severity, created[0].value), ('critical', 15))
            self.assertEqual(Alert.objects.filter(parameter='feeder_level', resolved=False).count(), 1)
            FeederTelemetry.objects.create(distance_cm=38)
            self.assertFalse(AlertService.check_feeder_level())
            self.assertEqual(Alert.objects.filter(parameter='feeder_level', resolved=False).count(), 1)
            FeederTelemetry.objects.create(distance_cm=37.4)
            self.assertFalse(AlertService.check_feeder_level())
            self.assertFalse(Alert.objects.filter(parameter='feeder_level', resolved=False).exists())

    def test_alert_panel_detects_fresh_low_feeder_level(self):
        from unittest.mock import patch
        from .alert_service import AlertService
        from .models import FeederTelemetry, Alert
        FeederTelemetry.objects.create(distance_cm=37.7)
        with patch.object(AlertService, 'notify_alert_async'):
            response = self.client.get('/api/alerts/active/')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Alert.objects.filter(parameter='feeder_level', severity='critical', resolved=False).exists())

    def test_feeder_capacity_recovers_after_refill(self):
        from .models import Feeder
        feeder = Feeder.objects.create(capacity_max=1000, capacity_current=100, low_percent=15)
        alert = self.alert('feeder_capacity', 10)
        feeder.capacity_current = 150
        feeder.save()
        alert.refresh_from_db()
        self.assertFalse(alert.resolved)
        feeder.capacity_current = 1000
        feeder.save()
        alert.refresh_from_db()
        self.assertTrue(alert.resolved)
        self.assertEqual(alert.value, 10)


class FeederCalibrationTests(APITestCase):
    def setUp(self):
        from .models import Feeder
        self.feeder = Feeder.objects.create()
        self.client.force_authenticate(User.objects.create_user('feeder_calibration_admin', is_staff=True))

    def test_saved_empty_distance_changes_shared_level_calculation(self):
        from .feeder_level import hopper_percent

        self.assertEqual(hopper_percent(5), 100)
        self.assertEqual(hopper_percent(43.5), 0)
        response = self.client.post('/api/feeder/update_settings/', {
            'hopper_empty_distance_cm': 35,
        }, format='json')
        self.assertEqual(response.status_code, 200)
        self.feeder.refresh_from_db()
        self.assertEqual(self.feeder.hopper_empty_distance_cm, 35)
        self.assertEqual(hopper_percent(5), 100)
        self.assertEqual(hopper_percent(20), 50)
        self.assertEqual(hopper_percent(35), 0)

    def test_empty_distance_must_exceed_full_distance(self):
        for value in (5, 0, 'invalid', 401):
            with self.subTest(value=value):
                response = self.client.post('/api/feeder/update_settings/', {
                    'hopper_empty_distance_cm': value,
                }, format='json')
                self.assertEqual(response.status_code, 400)


class FeederDailyPortionTests(APITestCase):
    def setUp(self):
        from django.core.cache import caches
        from .models import Feeder
        caches['feeder_live'].clear()
        self.feeder = Feeder.objects.create(
            schedule_type='daily', daily_schedule=['04:30', '12:00'],
            daily_portions_grams={'04:30': 20000}, portion_grams=50,
            feed_rate_grams_per_minute=1207.5,
        )
        self.client.force_authenticate(User.objects.create_user('feeder_settings_admin', is_staff=True))

    def tearDown(self):
        from django.core.cache import caches
        caches['feeder_live'].clear()

    def test_current_state_restores_saved_daily_schedule_without_history(self):
        response = self.client.get('/api/feeder/current_state/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['schedule_type'], 'daily')
        self.assertEqual(response.data['daily_schedule'], ['04:30', '12:00'])
        self.assertEqual(response.data['daily_portions_grams']['04:30'], 20000)
        self.assertNotIn('feeding_logs', response.data)

    def test_daily_amount_and_runtime_for_20kg(self):
        from datetime import datetime
        from django.utils import timezone
        from .feeder_servo_scheduler import run_seconds_for_grams
        due_at = timezone.make_aware(datetime(2026, 11, 26, 4, 30))
        self.assertEqual(self.feeder.portion_for_due_feed(due_at), 20000)
        self.assertEqual(self.feeder.portion_for_due_feed(due_at.replace(hour=12)), 50)
        self.assertAlmostEqual(run_seconds_for_grams(1000, 1207.5), 49.68944, places=4)
        self.assertAlmostEqual(run_seconds_for_grams(20000, 1207.5), 993.78882, places=4)

    def test_settings_save_daily_amount_and_feed_rate(self):
        response = self.client.post('/api/feeder/update_settings/', {
            'schedule_type': 'daily',
            'daily_schedule': ['04:30'],
            'daily_portions_grams': {'04:30': 20000},
            'feed_rate_grams_per_minute': 1207.5,
            'capacity_max': 25000,
        }, format='json')
        self.assertEqual(response.status_code, 200)
        self.feeder.refresh_from_db()
        self.assertEqual(self.feeder.daily_portions_grams, {'04:30': 20000})
        self.assertEqual(self.feeder.feed_rate_grams_per_minute, 1207.5)
        self.assertEqual(self.feeder.capacity_max, 25000)

    def test_invalid_feed_rate_is_rejected(self):
        response = self.client.post('/api/feeder/update_settings/', {
            'feed_rate_grams_per_minute': 0,
        }, format='json')
        self.assertEqual(response.status_code, 400)

    def test_removing_last_daily_time_shows_no_next_feed(self):
        from django.utils import timezone

        self.feeder.auto_enabled = True
        self.feeder.next_feed_at = timezone.now() + timezone.timedelta(hours=1)
        self.feeder.save()
        response = self.client.post('/api/feeder/update_settings/', {
            'daily_schedule': [], 'daily_portions_grams': {},
        }, format='json')

        self.assertEqual(response.status_code, 200)
        self.feeder.refresh_from_db()
        self.assertIsNone(self.feeder.next_feed_at)
        self.assertIsNone(response.data['next_feed_time'])
        self.assertEqual(response.data['status'], 'unscheduled')

    def test_old_empty_daily_fallback_is_cleared_without_feeding(self):
        from django.core.management import call_command
        from django.utils import timezone
        from .models import FeedingLog

        self.feeder.auto_enabled = True
        self.feeder.daily_schedule = []
        self.feeder.next_feed_at = timezone.now() + timezone.timedelta(hours=1)
        self.feeder.save()

        response = self.client.get('/api/feeder/')
        self.assertIsNone(response.data[0]['next_feed_time'])
        self.assertEqual(response.data[0]['status'], 'unscheduled')
        call_command('process_auto_feeds', verbosity=0)
        self.feeder.refresh_from_db()
        self.assertIsNone(self.feeder.next_feed_at)
        self.assertFalse(FeedingLog.objects.filter(feeder=self.feeder).exists())

    def test_adding_time_after_empty_schedule_sets_only_that_next_feed(self):
        from django.utils import timezone

        self.feeder.auto_enabled = True
        self.feeder.daily_schedule = []
        self.feeder.next_feed_at = None
        self.feeder.save()
        self.client.get('/api/feeder/')  # A prior page load must not cache old settings.
        slot = timezone.localtime(timezone.now() + timezone.timedelta(minutes=5)).strftime('%H:%M')
        response = self.client.post('/api/feeder/update_settings/', {
            'daily_schedule': [slot], 'daily_portions_grams': {slot: 2000},
        }, format='json')

        self.assertEqual(response.status_code, 200)
        self.feeder.refresh_from_db()
        self.assertEqual(self.feeder.daily_schedule, [slot])
        self.assertIsNotNone(self.feeder.next_feed_at)
        self.assertEqual(timezone.localtime(self.feeder.next_feed_at).strftime('%H:%M'), slot)
        self.assertEqual(self.client.get('/api/feeder/').data[0]['daily_schedule'], [slot])

    def test_due_daily_feed_uses_its_20kg_amount(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from .models import FeedingLog
        due_at = timezone.now() - timedelta(seconds=30)
        slot = timezone.localtime(due_at).strftime('%H:%M')
        self.feeder.daily_schedule = [slot]
        self.feeder.daily_portions_grams = {slot: 20000}
        self.feeder.auto_enabled = True
        self.feeder.next_feed_at = due_at
        self.feeder.capacity_max = 25000
        self.feeder.capacity_current = 25000
        self.feeder.save()
        with patch('api.feeder_schedule.enqueue_servo_job') as enqueue:
            response = self.client.get('/api/feeder/process_auto_feed/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(FeedingLog.objects.get(feeder=self.feeder).portion_grams, 20000)
        enqueue.assert_called_once()
        self.assertEqual(enqueue.call_args.kwargs['target_grams'], 20000)

    def test_due_daily_feed_commands_servo_at_zero_estimated_capacity(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from .models import FeedingLog

        due_at = timezone.now() - timedelta(seconds=30)
        slot = timezone.localtime(due_at).strftime('%H:%M')
        self.feeder.daily_schedule = [slot]
        self.feeder.daily_portions_grams = {slot: 20000}
        self.feeder.auto_enabled = True
        self.feeder.next_feed_at = due_at
        self.feeder.capacity_current = 0
        self.feeder.save()

        with patch('api.feeder_schedule.enqueue_servo_job') as enqueue:
            response = self.client.get('/api/feeder/process_auto_feed/')

        self.assertEqual(response.status_code, 200)
        self.feeder.refresh_from_db()
        self.assertEqual(self.feeder.capacity_current, 0)
        self.assertGreater(self.feeder.next_feed_at, timezone.now())
        self.assertEqual(FeedingLog.objects.get(feeder=self.feeder).portion_grams, 20000)
        self.assertEqual(enqueue.call_args.kwargs['target_grams'], 20000)

    def test_auto_feed_command_commands_servo_at_zero_estimated_capacity(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.core.management import call_command
        from django.utils import timezone
        from .models import FeedingLog

        due_at = timezone.now() - timedelta(seconds=30)
        slot = timezone.localtime(due_at).strftime('%H:%M')
        self.feeder.daily_schedule = [slot]
        self.feeder.daily_portions_grams = {slot: 20000}
        self.feeder.auto_enabled = True
        self.feeder.next_feed_at = due_at
        self.feeder.capacity_current = 0
        self.feeder.save()

        with patch('api.feeder_schedule.enqueue_servo_job') as enqueue:
            call_command('process_auto_feeds')

        self.feeder.refresh_from_db()
        self.assertEqual(self.feeder.capacity_current, 0)
        self.assertEqual(FeedingLog.objects.get(feeder=self.feeder).portion_grams, 20000)
        self.assertEqual(enqueue.call_args.kwargs['target_grams'], 20000)

    def test_late_feed_is_skipped_and_alerted(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from .models import Alert, FeedingLog

        self.feeder.auto_enabled = True
        self.feeder.next_feed_at = timezone.now() - timedelta(minutes=11)
        self.feeder.save()
        with patch('api.feeder_schedule.enqueue_servo_job') as enqueue:
            response = self.client.get('/api/feeder/process_auto_feed/')
        self.assertEqual(response.status_code, 200)
        self.feeder.refresh_from_db()
        self.assertGreater(self.feeder.next_feed_at, timezone.now())
        self.assertFalse(FeedingLog.objects.filter(feeder=self.feeder).exists())
        self.assertTrue(Alert.objects.filter(parameter='missed_feed').exists())
        enqueue.assert_not_called()

    def test_browser_and_server_claim_due_feed_once(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.core.management import call_command
        from django.utils import timezone
        from .models import FeedingLog

        due_at = timezone.now() - timedelta(seconds=20)
        self.feeder.auto_enabled = True
        self.feeder.next_feed_at = due_at
        self.feeder.save()
        with patch('api.feeder_schedule.enqueue_servo_job') as enqueue:
            self.assertEqual(self.client.get('/api/feeder/process_auto_feed/').status_code, 200)
            call_command('process_auto_feeds')
        self.assertEqual(FeedingLog.objects.filter(feeder=self.feeder).count(), 1)
        enqueue.assert_called_once()

    def test_failed_servo_queue_does_not_create_feeding_record(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from .feeder_schedule import process_due_feeder
        from .models import FeedingLog

        due_at = timezone.now() - timedelta(seconds=20)
        self.feeder.auto_enabled = True
        self.feeder.next_feed_at = due_at
        self.feeder.save()
        with patch('api.feeder_schedule.enqueue_servo_job', return_value=None):
            with self.assertRaisesRegex(RuntimeError, 'Could not queue'):
                process_due_feeder(self.feeder.pk)
        self.feeder.refresh_from_db()
        self.assertEqual(self.feeder.next_feed_at, due_at)
        self.assertFalse(FeedingLog.objects.filter(feeder=self.feeder).exists())

    def test_due_feed_writes_wemos_on_and_timed_off(self):
        from datetime import timedelta
        from django.utils import timezone
        from .feeder_schedule import process_due_feeder
        from .feeder_servo_scheduler import stop_due_servo_jobs
        from .models import FeederTelemetry, FeedingLog

        due_at = timezone.now() - timedelta(seconds=1)
        slot = timezone.localtime(due_at).strftime('%H:%M')
        self.feeder.schedule_type = 'daily'
        self.feeder.daily_schedule = [slot]
        self.feeder.daily_portions_grams = {slot: 20}
        self.feeder.auto_enabled = True
        self.feeder.next_feed_at = due_at
        self.feeder.save()

        result = process_due_feeder(self.feeder.pk)
        self.assertEqual(result.status, 'requested')
        on_command = FeederTelemetry.objects.get(device_id='wemos-poller', motor_state='ON')
        self.assertGreater(on_command.run_seconds, 0)
        self.assertEqual(FeedingLog.objects.get(feeder=self.feeder).portion_grams, 20)
        self.assertEqual(stop_due_servo_jobs(now=on_command.run_started_at + timedelta(seconds=2)), 1)
        on_command.refresh_from_db()
        self.assertIsNotNone(on_command.run_stopped_at)
        self.assertTrue(FeederTelemetry.objects.filter(device_id='wemos-poller', motor_state='OFF').exists())

    def test_due_feed_waits_while_servo_is_running(self):
        from datetime import timedelta
        from django.utils import timezone
        from .feeder_schedule import process_due_feeder
        from .models import FeederTelemetry, FeedingLog

        due_at = timezone.now() - timedelta(seconds=10)
        self.feeder.auto_enabled = True
        self.feeder.next_feed_at = due_at
        self.feeder.save()
        FeederTelemetry.objects.create(
            device_id='wemos-poller', motor_state='ON',
            run_started_at=timezone.now(), run_seconds=60,
        )

        self.assertEqual(process_due_feeder(self.feeder.pk).status, 'feeder_busy')
        self.feeder.refresh_from_db()
        self.assertEqual(self.feeder.next_feed_at, due_at)
        self.assertFalse(FeedingLog.objects.filter(feeder=self.feeder).exists())

    def test_status_only_on_reading_does_not_block_a_scheduled_feed(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from .feeder_schedule import process_due_feeder
        from .models import FeederTelemetry, FeedingLog

        due_at = timezone.now() - timedelta(seconds=10)
        self.feeder.auto_enabled = True
        self.feeder.next_feed_at = due_at
        self.feeder.capacity_current = 0
        self.feeder.save()
        FeederTelemetry.objects.create(
            device_id='wemos-poller', motor_state='ON', distance_cm=21.2,
        )

        with patch('api.feeder_schedule.enqueue_servo_job', return_value=123) as enqueue:
            result = process_due_feeder(self.feeder.pk)

        self.assertEqual(result.status, 'requested')
        self.assertEqual(FeedingLog.objects.filter(feeder=self.feeder).count(), 1)
        enqueue.assert_called_once()

    def test_dispense_summary_excludes_plan_and_hardware_test(self):
        from .models import FeedingLog
        for grams, notes in [(150, 'Manual feeding'), (25, 'Auto feeding'), (999, 'Applied ML today feed plan: 0.999 kg'), (500, 'Servo feed: test')]:
            FeedingLog.objects.create(
                feeder=self.feeder, feed_type='manual', portion_grams=grams,
                capacity_before=1000, capacity_after=1000 - grams, notes=notes,
            )
        response = self.client.get('/api/feeder/dispense_summary/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['today_grams'], 175)
        self.assertEqual(response.data['total_grams'], 175)
        self.assertEqual(response.data['count_today'], 2)
        self.assertEqual(response.data['basis'], 'recorded_feed_amounts')
        self.assertEqual(response.data['last_command_grams'], 25)

    def test_saved_low_capacity_does_not_alert_without_live_ultrasonic_level(self):
        from unittest.mock import patch
        from .alert_service import AlertService
        from .models import Alert
        self.feeder.capacity_current = 100
        self.feeder.save()
        with patch.object(AlertService, 'notify_alert_async'):
            self.assertEqual(self.client.get('/api/feeder/').status_code, 200)
        self.assertFalse(Alert.objects.filter(parameter='feeder_capacity', resolved=False).exists())

    def test_missing_ultrasonic_creates_one_disconnected_alert(self):
        from unittest.mock import patch
        from .alert_service import AlertService
        from .models import Alert
        with patch.object(AlertService, 'notify_alert_async') as notify:
            first = AlertService.check_feeder_connection()
            second = AlertService.check_feeder_connection()
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        self.assertEqual(Alert.objects.filter(parameter='feeder_connection', resolved=False).count(), 1)
        notify.assert_called_once_with(first[0])

    def test_fresh_ultrasonic_resolves_disconnected_alert(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from django.utils import timezone
        from .alert_service import AlertService
        from .models import Alert
        with patch.object(AlertService, 'notify_alert_async'):
            alert = AlertService.check_feeder_connection()[0]
        sample = (58, SimpleNamespace(distance_cm=21.2, timestamp=timezone.now()))
        with patch('api.alert_service.fresh_hopper_percent', return_value=sample):
            self.assertEqual(AlertService.check_feeder_connection(), [])
        alert.refresh_from_db()
        self.assertTrue(alert.resolved)

    def test_disconnected_alert_emails_configured_recipient(self):
        from unittest.mock import patch
        from django.core import mail
        from django.test import override_settings
        from .alert_service import AlertService
        with patch.object(AlertService, 'notify_alert_async'):
            alert = AlertService.check_feeder_connection()[0]
        with override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend'):
            with patch.object(AlertService, '_notification_emails', return_value=['pond@example.com']):
                self.assertTrue(AlertService.send_alert_email(alert))
        self.assertEqual(mail.outbox[-1].to, ['pond@example.com'])
        self.assertIn('Ultrasonic / Feeder', mail.outbox[-1].subject)

    def test_old_low_feed_alert_closes_when_ultrasonic_is_stale(self):
        from unittest.mock import patch
        from .alert_service import AlertService
        from .models import Alert
        alert = Alert.objects.create(
            parameter='feeder_level', severity='critical', value=10,
            message='Low feed', resolved=False,
        )
        with patch('api.alert_service.fresh_hopper_percent', return_value=None):
            self.assertEqual(AlertService.check_feeder_level(), [])
        alert.refresh_from_db()
        self.assertTrue(alert.resolved)


class CombinedBatchFeedingSummaryTests(APITestCase):
    def setUp(self):
        from datetime import timedelta
        from django.contrib.auth.models import User
        from django.utils import timezone
        from .models import Feeder, Season, SeasonDataset

        self.client.force_authenticate(User.objects.create_user('batch_feed_admin', is_staff=True))
        self.feeder = Feeder.objects.create(auto_enabled=False, capacity_current=1000)
        self.today = timezone.localdate()
        self.season = Season.objects.create(
            name='Current batch', start_date=self.today - timedelta(days=10), is_active=True,
        )
        self.previous = Season.objects.create(
            name='Previous batch', start_date=self.today - timedelta(days=30),
            end_date=self.today - timedelta(days=11), is_active=False,
        )
        SeasonDataset.objects.create(season=self.season, batch_number=16, feeding_days=[
            {'date': (self.today - timedelta(days=1)).isoformat(), 'total_feed_kg': 2,
             '06:00_kg': 1, '19:00_kg': 1},
            {'date': self.today.isoformat(), 'total_feed_kg': 3,
             '06:00_kg': 1, '19:00_kg': 2},
            {'date': self.today.isoformat(), 'total_feed_kg': 99,
             'quality_flags': 'date_disagrees_with_doc'},
        ])
        SeasonDataset.objects.create(season=self.previous, batch_number=15, feeding_days=[
            {'date': (self.today - timedelta(days=12)).isoformat(), 'total_feed_kg': 4,
             '19:00_kg': 4},
        ])

    def add_log(self, grams, stamp, notes='Manual record'):
        from .models import FeedingLog

        return FeedingLog.objects.create(
            feeder=self.feeder, timestamp=stamp, portion_grams=grams,
            capacity_before=1000, capacity_after=1000, notes=notes,
            feed_type='manual', is_manual_entry=True,
        )

    def test_current_batch_combines_source_and_system_and_uses_latest_record(self):
        from datetime import datetime, time, timedelta
        from django.utils import timezone

        self.add_log(250, timezone.make_aware(datetime.combine(self.today, time(20, 0))))
        self.add_log(100, timezone.make_aware(datetime.combine(self.today - timedelta(days=1), time(10, 0))))
        self.add_log(500, timezone.make_aware(datetime.combine(self.today - timedelta(days=12), time(20, 0))))
        self.add_log(999, timezone.make_aware(datetime.combine(self.today, time(21, 0))),
                     'Applied ML today feed plan: 0.999 kg')

        summary = self.client.get('/api/feeder/dispense_summary/').data
        self.assertEqual(summary['total_grams'], 5350)
        self.assertEqual(summary['today_grams'], 3250)
        self.assertEqual(summary['record_count'], 4)
        self.assertEqual(summary['last_grams'], 250)
        self.assertEqual(summary['last_source'], 'feeder')
        self.assertEqual(summary['workbook_grams'], 5000)
        self.assertEqual(summary['season_name'], 'Current batch')

        history = self.client.get(f'/api/feeder/feeding_history/?season_id={self.season.pk}').data
        self.assertEqual(history['total'], 2)

    def test_selected_previous_batch_and_workbook_latest(self):
        from datetime import datetime, time, timedelta
        from django.utils import timezone

        self.add_log(500, timezone.make_aware(datetime.combine(self.today - timedelta(days=12), time(18, 0))))
        summary = self.client.get(f'/api/feeder/dispense_summary/?season_id={self.previous.pk}').data
        self.assertEqual(summary['total_grams'], 4500)
        self.assertEqual(summary['last_grams'], 4000)
        self.assertEqual(summary['last_source'], 'workbook')
        self.assertEqual(summary['record_count'], 2)

class FeederRateRecalibrationTests(APITestCase):
    def test_old_default_is_updated_but_custom_rate_is_preserved(self):
        from importlib import import_module
        from types import SimpleNamespace
        from django.apps import apps
        from .models import Feeder

        old = Feeder.objects.create(feed_rate_grams_per_minute=40.14)
        custom = Feeder.objects.create(feed_rate_grams_per_minute=800)
        migration = import_module('api.migrations.0038_feeder_rate_recalibration')
        migration.recalibrate_existing_feeders(apps, SimpleNamespace(connection=connection))
        old.refresh_from_db()
        custom.refresh_from_db()
        self.assertEqual(old.feed_rate_grams_per_minute, 1207.5)
        self.assertEqual(custom.feed_rate_grams_per_minute, 800)


class SeasonDatasetImportTests(APITestCase):
    def test_replace_pond_seasons_backs_up_then_creates_sixteen_batches(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from django.core.management import call_command
        from .models import HarvestEntry, Season, SeasonDataset, SeasonHistory

        old = Season.objects.create(name='s11', start_date='2026-08-09', is_active=False)
        HarvestEntry.objects.create(season=old, date='2026-09-13', amount=9000, unit='kg')
        SeasonHistory.objects.create(season_name='s11', start_date='2026-08-09')
        with TemporaryDirectory() as folder:
            call_command('replace_pond_seasons_from_dataset', backup_dir=folder, verbosity=0)
            backups = list(Path(folder).glob('pond-seasons-*.json'))
            self.assertEqual(len(backups), 1)
            self.assertIn('s11', backups[0].read_text(encoding='utf-8'))
        self.assertEqual(Season.objects.count(), 16)
        self.assertEqual(SeasonDataset.objects.count(), 16)
        self.assertFalse(Season.objects.filter(name='s11').exists())
        self.assertEqual(SeasonHistory.objects.count(), 0)
        self.assertEqual(HarvestEntry.objects.count(), 0)
        self.assertEqual(list(Season.objects.filter(is_active=True).values_list('name', flat=True)), [])
        self.assertEqual(str(Season.objects.get(name='Batch 16').end_date), '2026-12-04')
        self.assertEqual(Season.objects.get(name='Batch 15').total_harvest_kg, 5581)
        self.assertEqual(str(Season.objects.get(name='Batch 15').end_date), '2026-08-21')
        self.assertEqual(Season.objects.get(name='Batch 15').current_shrimp_quantity, 241844)
        self.assertEqual(Season.objects.get(name='Batch 8').total_harvest_kg, 4890)
        self.assertEqual(Season.objects.get(name='Batch 1').total_harvest_kg, 0)
        self.assertEqual(sum(len(d.feeding_days) for d in SeasonDataset.objects.all()), 1149)
        self.assertEqual(sum(len(d.sampling_rows) for d in SeasonDataset.objects.all()), 127)
        self.assertEqual(sum(len(d.water_days) for d in SeasonDataset.objects.all()), 1077)

    def test_existing_eleven_seasons_keep_their_harvests_and_only_missing_batches_are_added(self):
        from django.core.management import call_command
        from .models import HarvestEntry, Season, SeasonDataset

        starts = ['2022-03-13', '2022-06-30', '2023-05-31', '2024-03-19',
                  '2024-07-06', '2024-11-06', '2025-03-07', '2025-06-24',
                  '2025-10-24', '2026-02-02', '2026-08-09']
        existing = [Season.objects.create(name=f's{i}', start_date=start, is_active=False)
                    for i, start in enumerate(starts, 1)]
        entry = HarvestEntry.objects.create(season=existing[0], date='2022-06-03', amount=4680, unit='kg')
        call_command('import_season_dataset', verbosity=0)
        self.assertEqual(Season.objects.count(), 17)
        self.assertEqual(SeasonDataset.objects.count(), 16)
        self.assertEqual(SeasonDataset.objects.get(batch_number=2).season_id, existing[0].pk)
        self.assertTrue(HarvestEntry.objects.filter(pk=entry.pk).exists())
        self.assertFalse(SeasonDataset.objects.filter(season=existing[-1]).exists())

    def test_import_is_idempotent_and_exposes_batch_rows(self):
        from django.core.management import call_command
        from .models import Season, SeasonDataset

        call_command('import_season_dataset', verbosity=0)
        self.assertEqual(SeasonDataset.objects.count(), 16)
        self.assertEqual(sum(len(d.feeding_days) for d in SeasonDataset.objects.all()), 1149)
        self.assertEqual(sum(len(d.sampling_rows) for d in SeasonDataset.objects.all()), 127)
        count = Season.objects.count()
        call_command('import_season_dataset', verbosity=0)
        self.assertEqual(Season.objects.count(), count)
        self.assertEqual(SeasonDataset.objects.count(), 16)
        batch_15 = SeasonDataset.objects.get(batch_number=15)
        self.assertEqual(str(batch_15.season.start_date), '2026-05-30')
        self.assertEqual(str(batch_15.season.end_date), '2026-08-21')
        self.assertEqual(len(batch_15.sampling_rows), 6)
        self.assertEqual(batch_15.sampling_source, 'SAMPLINGS.xlsx, BATCH 15 sheet')
        self.assertEqual([(row['doc'], row['abw_g']) for row in batch_15.sampling_rows],
                         [('30', 4.58), ('37', 7.25), ('44', 11.3), ('51', 15.55),
                          ('65', 23.15), ('70', 27.26)])
        self.assertEqual(batch_15.sampling_rows[2]['date_status'], 'estimated_from_doc_missing_source_date')
        self.assertEqual(batch_15.season.average_shrimp_weight_grams, 27.26)
        self.assertEqual(batch_15.feeding_days[0]['date'], '2026-05-31')
        self.assertEqual(len(batch_15.water_days), 82)
        self.assertEqual(batch_15.season.total_harvest_kg, 5581)
        self.assertEqual(batch_15.season.current_shrimp_quantity, 241844)
        batch_16 = SeasonDataset.objects.get(batch_number=16)
        self.assertEqual(str(batch_16.season.start_date), '2026-09-18')
        self.assertEqual(len(batch_16.sampling_rows), 7)
        self.assertEqual(batch_16.sampling_source, 'SAMPLINGS.xlsx, BATCH 16 sheet')
        self.assertEqual(batch_16.sampling_rows[5]['sample_date'], '2026-11-12')
        self.assertEqual(batch_16.sampling_rows[5]['date_status'], 'source_date_conflicts_with_doc')
        self.assertEqual(batch_16.sampling_rows[3]['adg_g_day'], 17)
        self.assertIn('adg_outlier_over_2g_day', batch_16.sampling_rows[3]['quality_flags'])
        self.assertEqual(len(batch_16.feeding_days), 69)
        self.assertEqual(batch_16.feeding_days[0]['date'], '2026-09-18')
        self.assertEqual(batch_16.feeding_days[-1]['date'], '2026-11-25')
        self.assertEqual(sum(float(row['total_feed_kg']) for row in batch_16.feeding_days), 8612.75)
        self.assertEqual(batch_16.all_records[0]['date'], '2026-09-18')

        self.client.force_authenticate(User.objects.create_user('dataset_admin', is_staff=True))
        response = self.client.get(f'/api/seasons/{batch_15.season_id}/source_records/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['batch_number'], 15)
        self.assertEqual(len(response.data['water_days']), 82)
        self.assertEqual(len(response.data['archived_records']), 0)

    def test_reimport_updates_existing_batch15_and_16_growth_summary(self):
        from django.core.management import call_command
        from .models import Season, SeasonDataset

        batch_15 = Season.objects.create(name='Batch 15', start_date='2026-05-30',
                                         end_date='2026-08-21', average_shrimp_weight_grams=30)
        SeasonDataset.objects.create(season=batch_15, batch_number=15)
        batch_16 = Season.objects.create(name='Batch 16', start_date='2026-09-18',
                                         is_active=True, average_shrimp_weight_grams=10)
        SeasonDataset.objects.create(season=batch_16, batch_number=16)
        call_command('import_season_dataset', verbosity=0)
        batch_15.refresh_from_db()
        batch_16.refresh_from_db()
        self.assertEqual(batch_15.average_shrimp_weight_grams, 27.26)
        self.assertEqual(batch_16.average_shrimp_weight_grams, 18.98)

    def test_split_preserves_season_and_closes_finished_batch(self):
        from django.core.management import call_command
        from .models import HarvestEntry, Season, SeasonDataset

        active = Season.objects.create(name='Batch 15', start_date='2026-05-31', is_active=True)
        SeasonDataset.objects.create(season=active, batch_number=15)
        entry = HarvestEntry.objects.create(season=active, date='2026-11-29', amount=30, unit='kg')
        call_command('split_batch15_into_batch16', verbosity=0)
        active.refresh_from_db()
        self.assertEqual(active.name, 'Batch 16')
        self.assertFalse(active.is_active)
        self.assertEqual(str(active.start_date), '2026-09-18')
        self.assertEqual(str(active.end_date), '2026-12-04')
        self.assertTrue(HarvestEntry.objects.filter(pk=entry.pk, season=active).exists())
        self.assertEqual(SeasonDataset.objects.get(batch_number=16).season_id, active.pk)
        historical = SeasonDataset.objects.get(batch_number=15).season
        self.assertFalse(historical.is_active)
        self.assertEqual(historical.total_harvest_kg, 5581)
        call_command('split_batch15_into_batch16', verbosity=0)
        self.assertEqual(Season.objects.count(), 16)
        self.assertEqual(SeasonDataset.objects.count(), 16)

    def test_source_harvest_sync_restores_chart_totals_without_creating_events(self):
        from django.core.management import call_command
        from .models import HarvestEntry, Season, SeasonDataset

        call_command('import_season_dataset', verbosity=0)
        season = SeasonDataset.objects.get(batch_number=9).season
        self.assertEqual(season.total_harvest_kg, 5480)
        Season.objects.filter(pk=season.pk).update(total_harvest_kg=0)
        call_command('sync_source_harvest_totals', verbosity=0)
        season.refresh_from_db()
        self.assertEqual(season.total_harvest_kg, 5480)
        self.assertEqual(HarvestEntry.objects.filter(season=season).count(), 0)

    def test_analytics_exposes_source_sales_cost_and_profit_without_inventing_missing_values(self):
        from django.core.management import call_command
        from .models import SeasonDataset

        call_command('import_season_dataset', verbosity=0)
        self.client.force_authenticate(User.objects.create_user('analytics_reader'))
        batch_15 = SeasonDataset.objects.get(batch_number=15)
        response = self.client.get(f'/api/seasons/{batch_15.season_id}/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['financial_summary'], {
            'sales_php': 1677900.0, 'cost_php': 1259737.49, 'profit_php': 418162.51,
        })
        batch_16 = SeasonDataset.objects.get(batch_number=16)
        response = self.client.get(f'/api/seasons/{batch_16.season_id}/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['financial_summary'], {
            'sales_php': 2275800.0, 'cost_php': 1335510.0, 'profit_php': 940290.0,
        })

    def test_source_records_hide_feeding_dates_that_disagree_with_doc(self):
        from django.core.management import call_command
        from .models import SeasonDataset

        call_command('import_season_dataset', verbosity=0)
        self.client.force_authenticate(User.objects.create_user('source_reader'))
        for number, excluded in ((2, 11), (10, 15), (14, 2)):
            dataset = SeasonDataset.objects.get(batch_number=number)
            response = self.client.get(f'/api/seasons/{dataset.season_id}/source_records/')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.data['feeding_days']), len(dataset.feeding_days) - excluded)
            self.assertEqual(len(response.data['all_records']), len(dataset.all_records) - excluded)
            self.assertTrue(all('date_disagrees_with_doc' not in str(row.get('quality_flags') or '')
                                for row in response.data['feeding_days']))
            self.assertTrue(all('date_disagrees_with_doc' not in str(row.get('review') or '')
                                for row in response.data['all_records']))
            self.assertEqual(len(response.data['water_days']), len(dataset.water_days))

    def test_import_reuses_matching_existing_season(self):
        from django.core.management import call_command
        from .models import Season, SeasonDataset

        existing = Season.objects.create(name='s1', start_date='2022-03-13', is_active=False)
        call_command('import_season_dataset', verbosity=0)
        self.assertEqual(SeasonDataset.objects.get(batch_number=2).season_id, existing.pk)
        self.assertTrue(Season.objects.filter(pk=existing.pk, name='s1').exists())
