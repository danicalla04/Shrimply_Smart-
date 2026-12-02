"""Correct the six Batch 3 feed-total spikes in local derived data files.

Run from CAPSTONE2: py -3 notebooks/fix_batch3_feed_sources.py
Raw files under data of shrimp/unprocess are deliberately preserved.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import openpyxl
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from api.batch3_feed_spikes import CORRECTIONS, SLOT_KEYS, correct_rows  # noqa: E402

BACKUP_DIR = ROOT / "data of shrimp/unprocess/backups/batch3_feed_spikes"


def backup(path):
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = BACKUP_DIR / (path.name + ".before_correction")
    if not target.exists():
        shutil.copy2(path, target)


def repair_json():
    path = ROOT / "backend/api/data/season_records.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    counts = {}
    for field in ("feeding_days", "all_records", "archived_records"):
        fixed, changed, seen = correct_rows(data["3"].get(field, []))
        if field == "feeding_days" and seen != set(CORRECTIONS):
            raise ValueError("Missing one or more Batch 3 feeding days")
        data["3"][field] = fixed
        counts[field] = len(changed)
    if any(counts.values()):
        backup(path)
        path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return counts


def repair_main_workbook():
    path = ROOT / "data of shrimp/all data/All_Batches_Complete_Data.xlsx"
    book = openpyxl.load_workbook(path)
    sheet = book["Batch 3"]
    names = {cell.value: cell.column for cell in sheet[1]}
    changed = 0
    for cells in list(sheet.rows)[1:]:
        doc = cells[names["doc"] - 1].value
        date = cells[names["date"] - 1].value
        key = (str(date), int(doc)) if doc is not None else None
        if key not in CORRECTIONS:
            continue
        old, expected = CORRECTIONS[key]
        values = [float(cells[names[name] - 1].value) for name in SLOT_KEYS]
        if abs(sum(values) - expected) > 0.001:
            raise ValueError(f"Batch 3 {key}: slots do not match")
        total = cells[names["total_feed_kg"] - 1]
        if abs(float(total.value) - expected) < 0.001:
            continue
        if abs(float(total.value) - old) > 0.001:
            raise ValueError(f"Batch 3 {key}: unexpected total")
        total.value = expected
        flag = cells[names["review"] - 1]
        if flag.value:
            flag.value = "; ".join(x.strip() for x in str(flag.value).split(";")
                                    if x.strip() != "slot_sum_differs_from_daily_total")
        changed += 1
    if changed:
        backup(path)
        book.save(path)
    return changed


def repair_normalized_workbook():
    path = ROOT / "capstone/Shrimply_Smart/dataset/feedOfSrimpDateAndAmount/june30,2022-sep09,2022.xlsx"
    book = openpyxl.load_workbook(path)
    sheet = book.active
    names = {str(cell.value).lower(): cell.column for cell in sheet[1]}
    changed = 0
    for cells in list(sheet.rows)[1:]:
        doc = cells[names["doc"] - 1].value
        if doc is None:
            continue
        date = str(cells[names["date"] - 1].value)
        key = (date, int(doc))
        if key not in CORRECTIONS:
            continue
        old, expected = CORRECTIONS[key]
        total = cells[names["total_feed_per_day"] - 1]
        if abs(float(total.value) - expected) < 0.001:
            continue
        if abs(float(total.value) - old) > 0.001:
            raise ValueError(f"Unexpected normalized total for {key}")
        total.value = expected
        changed += 1
    if changed:
        backup(path)
        book.save(path)
    return changed


def repair_training_csv():
    path = ROOT / "capstone/Shrimply_Smart/dataset/data/feed_weather_training.csv"
    data = pd.read_csv(path)
    changed = 0
    for (date, doc), (old, expected) in CORRECTIONS.items():
        mask = (data.season == "june30,2022-sep09,2022") & (data.doc == doc) & (data.date == date)
        if int(mask.sum()) != 1:
            raise ValueError(f"Expected one ML row for {(date, doc)}")
        current = float(data.loc[mask, "total_feed_kg"].iloc[0])
        if abs(current - expected) < 0.001:
            continue
        if abs(current - old) > 0.001:
            raise ValueError(f"Unexpected ML total for {(date, doc)}")
        data.loc[mask, "total_feed_kg"] = expected
        changed += 1
    if changed:
        backup(path)
        data.to_csv(path, index=False)
    return changed


def repair_per_batch_workbook():
    path = ROOT / "data of shrimp/per_batch_dataset/Batch_03_feeding_and_sampling.xlsx"
    book = openpyxl.load_workbook(path)
    days = book["Daily Feeding"]
    names = {cell.value: cell.column for cell in days[1]}
    daily = {}
    changed = 0
    for cells in list(days.rows)[1:]:
        doc = int(cells[names["doc"] - 1].value)
        key = (str(cells[names["date"] - 1].value), doc)
        total = cells[names["total_feed_kg"] - 1]
        if key in CORRECTIONS:
            old, expected = CORRECTIONS[key]
            if abs(float(total.value) - old) < 0.001:
                total.value = expected
                flag = cells[names["quality_flags"] - 1]
                if flag.value:
                    flag.value = "; ".join(x.strip() for x in str(flag.value).split(";")
                                            if x.strip() != "slot_sum_differs_from_daily_total")
                changed += 1
            elif abs(float(total.value) - expected) > 0.001:
                raise ValueError(f"Unexpected per-batch total for {key}")
        daily[doc] = float(total.value or 0)
    events = book["Feed Events"]
    ev_names = {cell.value: cell.column for cell in events[1]}
    for cells in list(events.rows)[1:]:
        key = (str(cells[ev_names["date"] - 1].value), int(cells[ev_names["doc"] - 1].value))
        if key in CORRECTIONS:
            flag = cells[ev_names["daily_quality_flags"] - 1]
            if flag.value:
                flag.value = "; ".join(x.strip() for x in str(flag.value).split(";")
                                        if x.strip() != "slot_sum_differs_from_daily_total")
    sample = book["ML by Sampling"]
    sample_names = {cell.value: cell.column for cell in sample[1]}
    for cells in list(sample.rows)[1:]:
        doc = int(cells[sample_names["doc"] - 1].value)
        cells[sample_names["daily_feed_on_doc_kg"] - 1].value = daily.get(doc)
        cells[sample_names["feed_last_7_days_kg"] - 1].value = sum(
            daily.get(day, 0) for day in range(max(1, doc - 6), doc + 1))
        cells[sample_names["feed_cumulative_through_doc_kg"] - 1].value = sum(
            amount for day, amount in daily.items() if day <= doc)
    if changed:
        backup(path)
        book.save(path)
    return changed


if __name__ == "__main__":
    print(json.dumps({"season_records": repair_json(),
                      "combined_workbook": repair_main_workbook(),
                      "normalized_feed_workbook": repair_normalized_workbook(),
                      "ml_training_csv": repair_training_csv(),
                      "per_batch_workbook": repair_per_batch_workbook()}, indent=2))
