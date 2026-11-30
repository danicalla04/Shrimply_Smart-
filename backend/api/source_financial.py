"""Read monetary totals from source-backed production summaries."""

import re


SUMMARY_ITEMS = {
    'actual sales': 'sales_php',
    'actual cost': 'cost_php',
    'profit': 'profit_php',
}


def source_financial_summary(cost_rows):
    result = {field: None for field in SUMMARY_ITEMS.values()}
    for row in cost_rows or []:
        if row.get('record_type') != 'Production summary':
            continue
        field = SUMMARY_ITEMS.get(str(row.get('cost_item') or '').strip().lower())
        if not field:
            continue
        raw = row.get('cost_amount_php')
        if raw is None:
            raw = row.get('cost_quantity')
        match = re.fullmatch(r'\s*₱?\s*(-?[\d,]+(?:\.\d+)?)\s*', str(raw if raw is not None else ''))
        if match:
            result[field] = float(match.group(1).replace(',', ''))
    return result
