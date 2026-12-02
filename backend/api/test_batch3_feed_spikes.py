"""Tests the narrowly scoped Batch 3 database repair command."""

from __future__ import annotations

import json
from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from api.batch3_feed_spikes import CORRECTIONS, SLOT_KEYS
from api.models import Season, SeasonDataset


SLOTS = {
    12: [2.8, 2.8, 2.8, 2.8, 2.8],
    23: [9, 9, 9.5, 10, 10.5],
    32: [17, 17.5, 18, 18.5, 18.5],
    47: [26.5, 26.5, 26.5, 26.5, 27],
    60: [30.5, 31, 31, 31.5, 31.5],
    84: [0, 0, 0, 0, 1],
}


class Batch3FeedSpikeRepairTests(TestCase):
    def setUp(self):
        season = Season.objects.create(name="Batch 3", start_date=date(2022, 6, 30))
        rows = [
            {"date": day, "doc": doc, "total_feed_kg": old,
             "quality_flags": "slot_sum_differs_from_daily_total",
             **dict(zip(SLOT_KEYS, SLOTS[doc]))}
            for (day, doc), (old, _) in CORRECTIONS.items()
        ]
        self.dataset = SeasonDataset.objects.create(
            season=season, batch_number=3, feeding_days=rows,
            all_records=[{**row, "record_type": "Daily", "review":
                          "slot_sum_differs_from_daily_total"} for row in rows],
        )

    def test_preview_then_apply_backs_up_and_corrects_only_totals(self):
        with TemporaryDirectory() as folder, override_settings(BASE_DIR=Path(folder)):
            call_command("fix_batch3_feed_spikes", stdout=StringIO())
            self.dataset.refresh_from_db()
            self.assertEqual(self.dataset.feeding_days[0]["total_feed_kg"], 110)
            self.assertEqual(list(Path(folder).rglob("*.json")), [])

            call_command("fix_batch3_feed_spikes", "--apply", stdout=StringIO())
            self.dataset.refresh_from_db()
            for field in ("feeding_days", "all_records"):
                self.assertEqual(len(getattr(self.dataset, field)), 6)
                for row in getattr(self.dataset, field):
                    self.assertEqual(row["total_feed_kg"], CORRECTIONS[(row["date"], row["doc"])][1])
            backups = list(Path(folder).rglob("*.json"))
            self.assertEqual(len(backups), 1)
            old = json.loads(backups[0].read_text(encoding="utf-8"))
            self.assertEqual(old["feeding_days"][0]["total_feed_kg"], 110)

            call_command("fix_batch3_feed_spikes", "--apply", stdout=StringIO())
            self.assertEqual(len(list(Path(folder).rglob("*.json"))), 1)

    def test_unexpected_total_is_rejected(self):
        rows = self.dataset.feeding_days
        rows[0]["total_feed_kg"] = 1234
        self.dataset.feeding_days = rows
        self.dataset.save(update_fields=["feeding_days"])
        with TemporaryDirectory() as folder, override_settings(BASE_DIR=Path(folder)):
            with self.assertRaises(CommandError):
                call_command("fix_batch3_feed_spikes", "--apply", stdout=StringIO())
            self.assertEqual(list(Path(folder).rglob("*.json")), [])
