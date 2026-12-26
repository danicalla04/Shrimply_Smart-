from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from api.models import Season, SeasonDataset
from api.source_financial import source_financial_summary


class Batch16ProductionImportTests(TestCase):
    def setUp(self):
        self.season = Season.objects.create(
            name='Batch 16', start_date='2026-09-18', is_active=True,
            initial_shrimp_quantity=489000,
        )
        self.feeds = [{'date': '2026-11-25', 'doc': 69, 'total_feed_kg': 98.5}]
        self.dataset = SeasonDataset.objects.create(
            season=self.season, batch_number=16, feeding_days=self.feeds,
        )

    def test_import_is_additive_and_idempotent(self):
        call_command('import_batch16_production', dry_run=True, verbosity=0)
        self.dataset.refresh_from_db()
        self.assertEqual(self.dataset.cost_rows, [])

        call_command('import_batch16_production', verbosity=0)
        self.dataset.refresh_from_db()
        self.season.refresh_from_db()
        self.assertEqual(len(self.dataset.cost_rows), 28)
        self.assertEqual(len(self.dataset.all_records), 28)
        self.assertEqual(self.dataset.feeding_days, self.feeds)
        self.assertTrue(self.season.is_active)
        self.assertEqual(self.season.total_harvest_kg, 7586)
        self.assertEqual(source_financial_summary(self.dataset.cost_rows), {
            'sales_php': 2275800.0,
            'cost_php': 1335510.0,
            'profit_php': 940290.0,
        })

        call_command('import_batch16_production', verbosity=0)
        self.dataset.refresh_from_db()
        self.assertEqual(len(self.dataset.cost_rows), 28)
        self.assertEqual(len(self.dataset.all_records), 28)

    def test_conflicting_harvest_refuses_to_change_anything(self):
        self.season.total_harvest_kg = 7000
        self.season.save(update_fields=['total_harvest_kg'])
        with self.assertRaises(CommandError):
            call_command('import_batch16_production', verbosity=0)
        self.dataset.refresh_from_db()
        self.assertEqual(self.dataset.cost_rows, [])
        self.assertEqual(self.dataset.feeding_days, self.feeds)

    def test_conflicting_sourced_harvest_refuses_to_append(self):
        self.dataset.cost_rows = [{
            'record_type': 'Production summary', 'cost_item': 'Actual Harvest',
            'cost_quantity': '7000 kg', 'source_file': 'earlier_source.xlsx',
        }]
        self.dataset.save(update_fields=['cost_rows'])
        with self.assertRaises(CommandError):
            call_command('import_batch16_production', verbosity=0)
        self.dataset.refresh_from_db()
        self.assertEqual(len(self.dataset.cost_rows), 1)
