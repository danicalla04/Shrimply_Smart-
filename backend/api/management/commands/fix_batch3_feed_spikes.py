"""Correct Batch 3 imported daily totals after backing up the database row."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api.batch3_feed_spikes import CORRECTIONS, correct_rows
from api.models import SeasonDataset


class Command(BaseCommand):
    help = "Preview or repair six Batch 3 source-feed total spikes; --apply writes a backup first"

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write the corrected records")

    def handle(self, *args, **options):
        with transaction.atomic():
            dataset = SeasonDataset.objects.select_for_update().get(batch_number=3)
            fields = ("feeding_days", "all_records", "archived_records")
            updates = {}
            for field in fields:
                value = getattr(dataset, field) or []
                try:
                    corrected, changed, seen = correct_rows(value)
                except (ValueError, TypeError, KeyError) as exc:
                    raise CommandError(f"{field}: {exc}") from exc
                if field == "feeding_days" and seen != set(CORRECTIONS):
                    missing = sorted(set(CORRECTIONS) - seen)
                    raise CommandError(f"Batch 3 feeding_days missing expected records: {missing}")
                updates[field] = corrected
                self.stdout.write(f"{field}: {len(changed)} totals need correction")

            if not options["apply"]:
                self.stdout.write("Preview only. Run with --apply to back up and update Batch 3.")
                return
            if all(updates[field] == getattr(dataset, field) for field in fields):
                self.stdout.write("Batch 3 totals are already corrected.")
                return

            backup_dir = Path(settings.BASE_DIR) / "data_backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            backup_path = backup_dir / f"batch3_feed_spikes_before_{stamp}.json"
            backup = {"dataset_id": dataset.pk, "batch_number": 3,
                      **{field: getattr(dataset, field) for field in fields}}
            with backup_path.open("x", encoding="utf-8") as handle:
                json.dump(backup, handle, ensure_ascii=False, indent=2)
            for field in fields:
                setattr(dataset, field, updates[field])
            dataset.save(update_fields=[*fields, "imported_at"])
            self.stdout.write(f"Corrected Batch 3. Backup: {backup_path}")
