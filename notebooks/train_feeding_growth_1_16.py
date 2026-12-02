"""Train the locally verified Batch 1–16 candidate models.

Run from CAPSTONE2: py -3 notebooks/train_feeding_growth_1_16.py
The growth model replaces the local backend model; the feed model stays in
notebooks/candidates until its separate website biomass scaling is recalibrated.
"""

from __future__ import annotations

import json
import pickle
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.multioutput import MultiOutputRegressor

from compare_feeding_growth_batches import (
    ROOT, DATASET, GROWTH_FEATURES, WEATHER_FEATURES,
    load_new_sampling, load_feeding, align_feed_dates, load_archive_weather,
)


def score(actual, predicted):
    return {"mae": round(float(mean_absolute_error(actual, predicted)), 5),
            "rmse": round(float(np.sqrt(mean_squared_error(actual, predicted))), 5),
            "r2": round(float(r2_score(actual, predicted)), 5),
            "n": len(actual)}


def train_growth():
    old = pd.read_csv(DATASET / "data/growth_sampling_training.csv")
    added, counts = load_new_sampling()
    all_rows = pd.concat([old, added], ignore_index=True)
    X, y = all_rows[GROWTH_FEATURES].astype(float), all_rows.adg_g.astype(float)
    predictions = np.full(len(all_rows), np.nan)
    for batch in all_rows.batch.unique():
        held = all_rows.batch == batch
        model = RandomForestRegressor(n_estimators=800, max_depth=8,
                                      min_samples_leaf=2, random_state=42, n_jobs=-1)
        model.fit(X.loc[~held], y.loc[~held])
        predictions[held] = model.predict(X.loc[held])
    holdout = score(y, predictions)

    final = RandomForestRegressor(n_estimators=800, max_depth=8,
                                  min_samples_leaf=2, random_state=42, n_jobs=-1)
    final.fit(X, y)
    abw_curve = GradientBoostingRegressor(
        n_estimators=800, max_depth=3, learning_rate=0.03,
        subsample=0.9, random_state=42)
    abw_features = ["doc", "initial_stock_pcs"]
    abw_curve.fit(all_rows[abw_features], all_rows.abw_g)

    live_path = ROOT / "backend/api/ml_models/growth_predictor_v1.pkl"
    with live_path.open("rb") as handle:
        bundle = pickle.load(handle)
    bundle.update({
        "model": final, "model_kind": "random_forest",
        "model_version": "sampling-adg-batches-1-16-v2",
        "abw_curve_model": abw_curve,
        "abw_curve_features": abw_features,
        "abw_curve_metrics_insample": score(all_rows.abw_g,
                                            abw_curve.predict(all_rows[abw_features])),
        "holdout_metrics": holdout,
        "in_sample_metrics": score(y, final.predict(X)),
        "dataset_rows": len(all_rows), "batches": int(all_rows.batch.nunique()),
        "source": "growthRateDataset batches 1-14; SAMPLINGS.xlsx batches 15-16",
        "mean_adg": float(y.mean()), "median_adg": float(y.median()),
        "mean_lwg": float(y.mean()),
        "mean_survival": float(all_rows.sr_pct.median()),
        "impute_medians": {col: float(X[col].median()) for col in GROWTH_FEATURES},
        "trained_at": datetime.now(timezone.utc).isoformat(),
    })
    bundle["all_model_metrics"] = {"random_forest": {"holdout": holdout,
                                                       "epochs_requested": None,
                                                       "epochs_ran_approx": None}}
    with live_path.open("wb") as handle:
        pickle.dump(bundle, handle)
    # Keep the archived project model and its metrics in sync with the local site.
    archived_path = DATASET.parent / "backend/api/ml_models/growth_predictor_v1.pkl"
    with archived_path.open("wb") as handle:
        pickle.dump(bundle, handle)
    joblib.dump(final, DATASET / "models/growth_sampling_best_model.joblib")
    metrics_path = DATASET / "models/growth_sampling_metrics.json"
    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics.update({"rows": len(all_rows), "batches": int(all_rows.batch.nunique()),
                    "best_model": "random_forest",
                    "models": bundle["all_model_metrics"],
                    "abw_curve_insample": bundle["abw_curve_metrics_insample"],
                    "trained_at": bundle["trained_at"],
                    "source": bundle["source"],
                    "exclusions": counts,
                    "note": "Leave-one-batch-out evaluation; B15 missing DOC and B16 ADG 17g/day excluded."})
    metrics_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    output_csv = ROOT / "notebooks/candidates/growth_sampling_1_16_training.csv"
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    all_rows.to_csv(output_csv, index=False)
    return {"rows": len(all_rows), "batches": int(all_rows.batch.nunique()),
            "holdout": holdout, "live_model_path": str(live_path),
            "training_csv": str(output_csv)}


def train_feed_candidate():
    growth = pd.read_csv(DATASET / "data/growth_sampling_training.csv")
    stocks = {int(batch.removeprefix("batch")): float(value) for batch, value in
              growth.groupby("batch").initial_stock_pcs.first().items()}
    stocks.update({15: 304000.0, 16: 489000.0})
    feed, _ = load_feeding(stocks)
    feed, _ = align_feed_dates(feed)
    feed = feed.merge(load_archive_weather(), on="date", how="left",
                      validate="many_to_one").dropna(subset=WEATHER_FEATURES)
    feed["density"] = 0.0  # Not verified consistently for all 14 batches.
    features = ["doc", *WEATHER_FEATURES, "stocks", "density"]
    targets = [f"feed_{i}" for i in range(5)]
    model = MultiOutputRegressor(RandomForestRegressor(
        n_estimators=400, max_depth=14, min_samples_leaf=2,
        random_state=42, n_jobs=-1))
    model.fit(feed[features], feed[targets])
    bundle = {"model": model, "model_name": "random_forest_all_available_batches",
              "feature_cols": features, "target_cols": targets,
              "time_slots": ["06:00", "09:30", "13:00", "16:30", "19:00"],
              "unit": "kg", "rows": len(feed),
              "batches": sorted(feed.batch.unique().tolist()),
              "source": "All_Batches_Complete_Data.xlsx + Open-Meteo historical archive",
              "trained_at": datetime.now(timezone.utc).isoformat(),
              "status": "candidate; website biomass scaling requires recalibration before use"}
    output = ROOT / "notebooks/candidates/feed_recommender_all_batches_candidate.pkl"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as handle:
        pickle.dump(bundle, handle)
    return {"rows": len(feed), "batches": len(bundle["batches"]),
            "model_path": str(output), "status": bundle["status"]}


if __name__ == "__main__":
    print(json.dumps({"growth": train_growth(), "feeding": train_feed_candidate()}, indent=2))
