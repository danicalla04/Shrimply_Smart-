"""Audit DOC/date conflicts and compare models without changing deployed files.

Run from CAPSTONE2: py -3 notebooks/test_doc_date_conflicts.py
The same clean rows are used for each pair of evaluation scores.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.multioutput import MultiOutputRegressor

from compare_feeding_growth_batches import (
    ROOT, DATASET, GROWTH_FEATURES, WEATHER_FEATURES,
    align_feed_dates, load_archive_weather, load_feeding, load_new_sampling,
)

OUTPUT = ROOT / 'notebooks/candidates'


def metrics(actual, predicted):
    return {
        'mae': round(float(mean_absolute_error(actual, predicted)), 5),
        'r2': round(float(r2_score(actual, predicted)), 5),
        'test_rows': len(actual),
    }


def growth_conflicts(growth):
    source = json.loads((ROOT / 'backend/api/data/season_records.json').read_text(encoding='utf-8'))
    flagged = set()
    for batch, data in source.items():
        for row in data.get('sampling_rows', []):
            status = str(row.get('date_status') or '').lower()
            flags = str(row.get('quality_flags') or '').lower()
            if 'conflict' in status or 'date_conflicts_with_doc' in flags:
                try:
                    flagged.add((f'batch{batch}', int(float(row['doc']))))
                except (TypeError, ValueError, KeyError):
                    pass

    result = growth.copy()
    result['source_date'] = pd.to_datetime(result.date, errors='coerce')
    implied = result.source_date - pd.to_timedelta(result.doc - 1, unit='D')
    result['implied_start'] = implied
    mode_starts = implied.groupby(result.batch).agg(lambda dates: dates.mode().iloc[0] if not dates.mode().empty else pd.NaT)
    result['expected_date'] = result.apply(
        lambda row: mode_starts[row.batch] + pd.Timedelta(days=row.doc - 1), axis=1)
    result['source_flag'] = result.apply(
        lambda row: (row.batch, int(row.doc)) in flagged, axis=1)
    result['calendar_conflict'] = result.source_date.notna() & (result.source_date != result.expected_date)
    result['doc_date_conflict'] = result.source_flag | result.calendar_conflict
    return result


def compare_growth(growth):
    clean = growth[~growth.doc_date_conflict]
    predictions = {'before_filter': [], 'after_filter': []}
    actual = []
    for batch in clean.batch.unique():
        test = clean[clean.batch == batch]
        actual.extend(test.adg_g.tolist())
        for name, training in (
            ('before_filter', growth[growth.batch != batch]),
            ('after_filter', clean[clean.batch != batch]),
        ):
            model = RandomForestRegressor(
                n_estimators=800, max_depth=8, min_samples_leaf=2,
                random_state=42, n_jobs=-1)
            model.fit(training[GROWTH_FEATURES], training.adg_g)
            predictions[name].extend(model.predict(test[GROWTH_FEATURES]).tolist())
    return {
        'all_rows': len(growth), 'excluded_rows': int(growth.doc_date_conflict.sum()),
        'clean_rows': len(clean), 'batches_evaluated': int(clean.batch.nunique()),
        'same_clean_test_rows': {name: metrics(actual, pred) for name, pred in predictions.items()},
    }


def compare_feeding(feed):
    feed['doc_date_conflict'] = feed.source_date.isna() | (feed.source_date != feed.date)
    clean = feed[~feed.doc_date_conflict]
    test = clean[clean.batch == 16]
    features = ['doc', *WEATHER_FEATURES, 'stocks', 'density']
    targets = [f'feed_{i}' for i in range(5)]
    actual = test[targets].to_numpy().sum(axis=1)
    scores = {}
    for name, train in (
        ('before_filter', feed[feed.batch != 16]),
        ('after_filter', clean[clean.batch != 16]),
    ):
        model = MultiOutputRegressor(RandomForestRegressor(
            n_estimators=400, max_depth=14, min_samples_leaf=2,
            random_state=42, n_jobs=-1))
        model.fit(train[features], train[targets])
        predicted = np.maximum(model.predict(test[features]), 0).sum(axis=1)
        scores[name] = {'train_rows': len(train), **metrics(actual, predicted)}
    return {
        'all_rows': len(feed), 'excluded_rows': int(feed.doc_date_conflict.sum()),
        'clean_rows': len(clean), 'test_batch': 16,
        'same_clean_test_rows': scores,
    }


def main():
    old_growth = pd.read_csv(DATASET / 'data/growth_sampling_training.csv')
    new_growth, _ = load_new_sampling()
    growth = growth_conflicts(pd.concat([old_growth, new_growth], ignore_index=True))
    stocks = {int(re.search(r'\d+', batch).group()): float(value)
              for batch, value in old_growth.groupby('batch').initial_stock_pcs.first().items()}
    stocks.update({15: 304000.0, 16: 489000.0})
    feed, _ = load_feeding(stocks)
    feed, _ = align_feed_dates(feed)
    feed = feed.merge(load_archive_weather(), on='date', how='left', validate='many_to_one')
    feed = feed.dropna(subset=WEATHER_FEATURES).copy()
    feed['density'] = 0.0

    output = {
        'growth': compare_growth(growth),
        'feeding': compare_feeding(feed),
        'scope': 'Local experiment only; no website model or source data changed',
    }
    audit_growth = growth[growth.doc_date_conflict][
        ['batch', 'doc', 'source_date', 'expected_date', 'source_flag', 'calendar_conflict']].copy()
    audit_growth.insert(0, 'model', 'growth')
    audit_feed = feed[feed.doc_date_conflict][
        ['batch', 'doc', 'source_date', 'date']].rename(columns={'date': 'expected_date'}).copy()
    audit_feed.insert(0, 'model', 'feeding')
    audit_feed['source_flag'] = False
    audit_feed['calendar_conflict'] = True
    audit = pd.concat([audit_growth, audit_feed], ignore_index=True)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    audit.to_csv(OUTPUT / 'doc_date_conflict_audit.csv', index=False)
    (OUTPUT / 'doc_date_conflict_comparison.json').write_text(json.dumps(output, indent=2), encoding='utf-8')
    print(json.dumps(output, indent=2))
    print('Audit:', OUTPUT / 'doc_date_conflict_audit.csv')


if __name__ == '__main__':
    main()
