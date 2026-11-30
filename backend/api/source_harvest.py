"""Read verified total harvests from the imported batch source summaries."""

import re


def source_harvest_kg(cost_rows):
    for row in cost_rows or []:
        if row.get('record_type') != 'Production summary':
            continue
        if str(row.get('cost_item', '')).strip().lower() != 'actual harvest':
            continue
        quantity = str(row.get('cost_quantity') or '')
        match = re.search(r'\b([\d,]+(?:\.\d+)?)\s*(?:kgs?|kilograms?)\b', quantity, re.IGNORECASE)
        if match:
            return float(match.group(1).replace(',', ''))
    return None
