"""Exact corrections for six mistranscribed Batch 3 daily feed totals.

The five time-slot amounts are retained. Only the total, which disagrees with
their sum, is replaced. The raw source workbook remains available for audit.
"""

from __future__ import annotations

from copy import deepcopy


SLOT_KEYS = ("06:00_kg", "09:30_kg", "13:00_kg", "16:30_kg", "19:00_kg")
CORRECTIONS = {
    ("2022-07-11", 12): (110.0, 14.0),
    ("2022-07-22", 23): (342.0, 48.0),
    ("2022-07-31", 32): (605.5, 89.5),
    ("2022-08-15", 47): (1754.5, 133.0),
    ("2022-08-28", 60): (1910.0, 155.5),
    ("2022-09-21", 84): (2553.0, 1.0),
}


def correct_rows(rows):
    """Return corrected copies, changed keys, and all target keys seen.

    Raise on unexpected values so a changed source is reviewed rather than
    silently overwritten.
    """
    corrected = deepcopy(rows)
    changed, seen = [], set()
    for row in corrected:
        if not isinstance(row, dict):
            continue
        try:
            key = (str(row.get("date")), int(row.get("doc")))
        except (TypeError, ValueError):
            continue
        if key not in CORRECTIONS:
            continue
        if row.get("record_type") not in (None, "Daily"):
            continue
        seen.add(key)
        old, expected = CORRECTIONS[key]
        slots = [float(row[name]) for name in SLOT_KEYS]
        if abs(sum(slots) - expected) > 0.001:
            raise ValueError(f"Batch 3 {key}: slot amounts no longer sum to {expected} kg")
        current = float(row["total_feed_kg"])
        if abs(current - expected) < 0.001:
            continue
        if abs(current - old) > 0.001:
            raise ValueError(f"Batch 3 {key}: unexpected total {current} kg")
        row["total_feed_kg"] = expected
        for field in ("quality_flags", "review"):
            if field in row and row[field]:
                flags = [part.strip() for part in str(row[field]).split(";")
                         if part.strip() and part.strip() != "slot_sum_differs_from_daily_total"]
                row[field] = "; ".join(flags)
        changed.append(key)
    return corrected, changed, seen
