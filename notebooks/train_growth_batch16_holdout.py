"""Train the website ADG model on Batches 1-15 and hold Batch 16 out.

This is a local training script. Source workbooks/CSVs must be available in
CAPSTONE2. It saves the previous all-16 model under notebooks/candidates.
"""

from __future__ import annotations

import json
import pickle
import shutil
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

from compare_feeding_growth_batches import DATASET, GROWTH_FEATURES, ROOT, load_new_sampling


def score(actual, predicted):
    return {
        'mae': round(float(mean_absolute_error(actual, predicted)), 5),
        'rmse': round(float(np.sqrt(mean_squared_error(actual, predicted))), 5),
        'r2': round(float(r2_score(actual, predicted)), 5),
        'n': len(actual),
    }


def main():
    old = pd.read_csv(DATASET / 'data/growth_sampling_training.csv')
    added, _ = load_new_sampling()
    train = pd.concat([old, added[added.batch == 'batch15']], ignore_index=True)
    test = added[added.batch == 'batch16'].copy()
    assert len(train) == 103 and train.batch.nunique() == 15
    assert sorted(test.doc.astype(int).tolist()) == [30, 37, 44, 55, 61, 72]

    model = RandomForestRegressor(
        n_estimators=800, max_depth=8, min_samples_leaf=2,
        random_state=42, n_jobs=-1)
    model.fit(train[GROWTH_FEATURES], train.adg_g)
    holdout = score(test.adg_g, model.predict(test[GROWTH_FEATURES]))
    in_sample = score(train.adg_g, model.predict(train[GROWTH_FEATURES]))

    abw_features = ['doc', 'initial_stock_pcs']
    abw_curve = GradientBoostingRegressor(
        n_estimators=800, max_depth=3, learning_rate=0.03,
        subsample=0.9, random_state=42)
    abw_curve.fit(train[abw_features], train.abw_g)

    path = ROOT / 'backend/api/ml_models/growth_predictor_v1.pkl'
    backup = ROOT / 'notebooks/candidates/growth_predictor_all16_before_batch16_holdout.pkl'
    backup.parent.mkdir(parents=True, exist_ok=True)
    if not backup.exists():
        shutil.copy2(path, backup)
    with path.open('rb') as handle:
        bundle = pickle.load(handle)
    bundle.update({
        'model': model,
        'model_kind': 'random_forest',
        'model_version': 'sampling-adg-batches-1-15-batch16-holdout-v3',
        'abw_curve_model': abw_curve,
        'abw_curve_features': abw_features,
        'abw_curve_metrics_insample': score(train.abw_g, abw_curve.predict(train[abw_features])),
        'holdout_metrics': holdout,
        'in_sample_metrics': in_sample,
        'dataset_rows': len(train),
        'batches': int(train.batch.nunique()),
        'source': 'growthRateDataset batches 1-14; SAMPLINGS.xlsx batch 15',
        'holdout_batch': 16,
        'holdout_docs': test.doc.astype(int).tolist(),
        'holdout_note': 'Batch 16 DOC 61 source date conflicts with DOC; six-sample score retains its ADG.',
        'mean_adg': float(train.adg_g.mean()),
        'median_adg': float(train.adg_g.median()),
        'mean_lwg': float(train.adg_g.mean()),
        'mean_survival': float(train.sr_pct.median()),
        'impute_medians': {feature: float(train[feature].median()) for feature in GROWTH_FEATURES},
        'trained_at': datetime.now(timezone.utc).isoformat(),
    })
    bundle['all_model_metrics'] = {'random_forest': {'holdout': holdout,
                                                      'epochs_requested': None,
                                                      'epochs_ran_approx': None}}
    with path.open('wb') as handle:
        pickle.dump(bundle, handle)
    print(json.dumps({'version': bundle['model_version'], 'train_rows': len(train),
                      'train_batches': bundle['batches'], 'test_rows': len(test),
                      'holdout': holdout, 'backup': str(backup)}, indent=2))


if __name__ == '__main__':
    main()
