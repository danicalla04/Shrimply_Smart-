"""Audit Batch 1–16 records and test whether newer batches help the models.

Run from CAPSTONE2: py -3 notebooks/compare_feeding_growth_batches.py
This is an isolated comparison. It never overwrites website model files.
"""

from __future__ import annotations

import json
import re
import pickle
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd
import requests
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error
from sklearn.multioutput import MultiOutputRegressor


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "capstone/Shrimply_Smart/dataset"
WORKBOOK = ROOT / "data of shrimp/all data/All_Batches_Complete_Data.xlsx"
SAMPLING = ROOT / "data of shrimp/SAMPLINGS.xlsx"
FEED_SLOTS = ["06:00_kg", "09:30_kg", "13:00_kg", "16:30_kg", "19:00_kg"]
GROWTH_FEATURES = ["doc", "abw_g", "lf_kg", "initial_stock_pcs", "sr_pct"]


def first_number(value):
    if value is None:
        return None
    cleaned = re.sub(r"(?<=\d),\s*(?=\d)", "", str(value))
    match = re.search(r"-?(?:\d+(?:\.\d*)?|\.\d+)", cleaned)
    return float(match.group()) if match else None


def load_new_sampling():
    book = openpyxl.load_workbook(SAMPLING, read_only=True, data_only=True)
    rows = []
    counts = {}
    for batch in (15, 16):
        sheet = list(book[f"BATCH {batch}"].values)
        counts[batch] = {"sampling_slots": 0, "usable_growth": 0, "excluded": []}
        for col in range(0, len(sheet[0]), 2):
            if not any(row[col] is not None for row in sheet):
                continue
            counts[batch]["sampling_slots"] += 1
            doc = first_number(sheet[0][col])
            stocks = first_number(sheet[2][col])
            abw = first_number(sheet[6][col])
            adg = first_number(sheet[9][col])
            lf = first_number(sheet[12][col])
            sr = first_number(sheet[15][col])
            reason = None
            if None in (doc, stocks, abw, adg, lf, sr):
                reason = "missing model field"
            elif not (1 <= doc <= 200 and stocks > 0 and abw > 0 and
                      0.05 <= adg <= 1.2 and lf >= 0 and 0 < sr <= 100):
                reason = "implausible model value"
            if reason:
                counts[batch]["excluded"].append({"column": col + 1, "doc": doc,
                                                    "adg": adg, "reason": reason})
                continue
            rows.append({"batch": f"batch{batch}", "doc": doc, "abw_g": abw,
                         "lf_kg": lf, "initial_stock_pcs": stocks,
                         "sr_pct": sr, "adg_g": adg})
            counts[batch]["usable_growth"] += 1
    return pd.DataFrame(rows), counts


def load_feeding(stock_by_batch):
    book = openpyxl.load_workbook(WORKBOOK, read_only=True, data_only=True)
    records = []
    counts = {}
    for batch in range(1, 17):
        values = book[f"Batch {batch}"].values
        headers = next(values)
        ix = {name: headers.index(name) for name in
              ["record_type", "doc", "date", "source_file", "total_feed_kg", *FEED_SLOTS]}
        counts[batch] = {"daily_rows": 0, "complete_slot_rows": 0,
                         "usable_feed": 0, "incomplete_slots": 0,
                         "slot_total_conflicts": 0, "sources": []}
        for row in values:
            if row[ix["record_type"]] != "Daily":
                continue
            c = counts[batch]
            c["daily_rows"] += 1
            for source in str(row[ix["source_file"]] or "").split(";"):
                source = source.strip()
                if source and source not in c["sources"]:
                    c["sources"].append(source)
            slots = [first_number(row[ix[name]]) for name in FEED_SLOTS]
            if any(x is None for x in slots):
                c["incomplete_slots"] += 1
                continue
            c["complete_slot_rows"] += 1
            total = first_number(row[ix["total_feed_kg"]])
            if total is not None and abs(sum(slots) - total) > 0.02:
                c["slot_total_conflicts"] += 1
                continue
            doc = first_number(row[ix["doc"]])
            if doc is None or doc < 1 or not 0 <= min(slots) <= max(slots) <= 100:
                continue
            stock = stock_by_batch.get(batch)
            if stock is None:
                continue
            c["usable_feed"] += 1
            records.append({"batch": batch, "doc": doc, "stocks": stock,
                            "source_date": pd.to_datetime(row[ix["date"]], errors="coerce"),
                            "total_feed_kg": sum(slots),
                            **{f"feed_{i}": amount for i, amount in enumerate(slots)}})
    return pd.DataFrame(records), counts


WEATHER_FEATURES = ["temp_mean", "temp_max", "temp_min", "humidity_mean",
                    "rain_sum", "precip_sum", "pressure_mean", "cloud_mean", "wind_mean"]


def load_archive_weather():
    cache = ROOT / "data of shrimp/unprocess/weather/calapan_feed_training_weather_2022_2026.csv"
    if cache.exists():
        return pd.read_csv(cache, parse_dates=["date"])
    url = "https://archive-api.open-meteo.com/v1/archive"
    params = {
        "latitude": 13.3216, "longitude": 121.1507,
        "start_date": "2022-03-01", "end_date": "2026-11-30",
        "daily": "temperature_2m_mean,temperature_2m_max,temperature_2m_min,"
                 "relative_humidity_2m_mean,rain_sum,precipitation_sum,"
                 "surface_pressure_mean,cloud_cover_mean,wind_speed_10m_mean",
        "timezone": "Asia/Manila",
    }
    response = requests.get(url, params=params, timeout=60)
    response.raise_for_status()
    daily = response.json()["daily"]
    renamed = {
        "time": "date", "temperature_2m_mean": "temp_mean",
        "temperature_2m_max": "temp_max", "temperature_2m_min": "temp_min",
        "relative_humidity_2m_mean": "humidity_mean",
        "rain_sum": "rain_sum", "precipitation_sum": "precip_sum",
        "surface_pressure_mean": "pressure_mean", "cloud_cover_mean": "cloud_mean",
        "wind_speed_10m_mean": "wind_mean",
    }
    weather = pd.DataFrame(daily).rename(columns=renamed)
    weather["date"] = pd.to_datetime(weather["date"])
    cache.parent.mkdir(parents=True, exist_ok=True)
    weather.to_csv(cache, index=False)
    return weather


def align_feed_dates(feed):
    result = feed.copy()
    start_date = (result.assign(start=result.source_date -
                                pd.to_timedelta(result.doc - 1, unit="D"))
                  .groupby("batch")["start"].agg(lambda x: x.mode().iloc[0]))
    result["date"] = result.apply(
        lambda row: start_date.loc[row.batch] + pd.Timedelta(days=row.doc - 1), axis=1)
    corrections = int((result.date != result.source_date).sum())
    return result, corrections


def weather_feeding_comparison(feed, old_batch_ids):
    weather = load_archive_weather()
    feed, corrected = align_feed_dates(feed)
    dataset = feed.merge(weather, on="date", how="left", validate="many_to_one")
    missing = int(dataset[WEATHER_FEATURES].isna().any(axis=1).sum())
    dataset = dataset.dropna(subset=WEATHER_FEATURES)
    train_old = dataset[dataset.batch.isin(old_batch_ids)]
    train_more = dataset[dataset.batch != 16]
    test = dataset[dataset.batch == 16]
    features = ["doc", *WEATHER_FEATURES, "stocks", "density"]
    targets = [f"feed_{i}" for i in range(5)]
    for subset in (train_old, train_more, test):
        subset.loc[:, "density"] = 0.0
    result = {"weather_days": len(weather), "date_corrections": corrected,
              "rows_missing_weather": missing}

    def measured(actual, predicted, train=None):
        predicted = np.maximum(predicted, 0)
        return {"train_batches": int(train.batch.nunique()) if train is not None else 9,
                "train_rows": len(train) if train is not None else 747,
                "test_rows": len(test),
                "mean_slot_mae_kg": round(float(np.mean(np.abs(actual-predicted))), 3),
                "daily_total_mae_kg": round(float(mean_absolute_error(
                    actual.sum(axis=1), predicted.sum(axis=1))), 3)}

    actual = test[targets].to_numpy()
    old_bundle = pickle.load(open(ROOT / "backend/api/ml_models/feed_recommender_v1.pkl", "rb"))
    result["current_live_model"] = measured(actual, old_bundle["model"].predict(
        test[old_bundle["feature_cols"]]))
    for name, train in (("nine_batch_retrain", train_old),
                        ("thirteen_batch_retrain", train_more)):
        model = MultiOutputRegressor(RandomForestRegressor(
            n_estimators=400, max_depth=14, min_samples_leaf=2,
            random_state=42, n_jobs=-1))
        model.fit(train[features], train[targets])
        result[name] = measured(actual, model.predict(test[features]), train)
    return result


def feeding_comparison(df, old_batch_ids):
    train_old = df[df.batch.isin(old_batch_ids)]
    train_more = df[(df.batch != 16)]
    test = df[df.batch == 16]
    features = ["doc", "stocks"]
    targets = [f"feed_{i}" for i in range(5)]
    result = {}
    for name, train in (("old_nine_batches", train_old), ("expanded_thirteen_batches", train_more)):
        model = MultiOutputRegressor(RandomForestRegressor(
            n_estimators=400, max_depth=14, min_samples_leaf=2,
            random_state=42, n_jobs=-1))
        model.fit(train[features], train[targets])
        predicted = np.maximum(model.predict(test[features]), 0)
        actual = test[targets].to_numpy()
        result[name] = {"train_batches": int(train.batch.nunique()),
                        "train_rows": len(train), "test_batch": 16,
                        "test_rows": len(test),
                        "mean_slot_mae_kg": round(float(np.mean(np.abs(actual-predicted))), 3),
                        "daily_total_mae_kg": round(float(mean_absolute_error(
                            actual.sum(axis=1), predicted.sum(axis=1))), 3)}
    return result


def growth_comparison(old, new):
    test = new[new.batch == "batch16"]
    result = {}
    for name, train in (("old_fourteen_batches", old),
                        ("expanded_fifteen_batches", pd.concat(
                            [old, new[new.batch == "batch15"]], ignore_index=True))):
        model = RandomForestRegressor(n_estimators=800, max_depth=8,
                                      min_samples_leaf=2, random_state=42, n_jobs=-1)
        model.fit(train[GROWTH_FEATURES], train.adg_g)
        predicted = model.predict(test[GROWTH_FEATURES])
        result[name] = {"train_batches": int(train.batch.nunique()),
                        "train_rows": len(train), "test_batch": 16,
                        "test_rows": len(test),
                        "adg_mae_g_per_day": round(float(mean_absolute_error(test.adg_g, predicted)), 4)}
    combined = pd.concat([old, new], ignore_index=True)
    out_of_batch = np.full(len(combined), np.nan)
    for batch in combined.batch.unique():
        holdout = combined.batch == batch
        model = RandomForestRegressor(n_estimators=800, max_depth=8,
                                      min_samples_leaf=2, random_state=42, n_jobs=-1)
        model.fit(combined.loc[~holdout, GROWTH_FEATURES], combined.loc[~holdout, "adg_g"])
        out_of_batch[holdout] = model.predict(combined.loc[holdout, GROWTH_FEATURES])
    result["all_sixteen_leave_one_batch_out"] = {
        "batches": int(combined.batch.nunique()), "rows": len(combined),
        "adg_mae_g_per_day": round(float(mean_absolute_error(combined.adg_g,
                                                               out_of_batch)), 4)}
    return result


def main():
    old_growth = pd.read_csv(DATASET / "data/growth_sampling_training.csv")
    new_growth, sampling_counts = load_new_sampling()
    stocks = (old_growth.groupby("batch").initial_stock_pcs.first()
              .rename_axis("batch").to_dict())
    stock_by_batch = {int(re.search(r"\d+", k).group()): float(v)
                      for k, v in stocks.items()}
    stock_by_batch.update({15: 304000.0, 16: 489000.0})
    feed, feed_counts = load_feeding(stock_by_batch)

    old_metrics = json.loads((DATASET / "models/feed_weather_metrics.json").read_text())
    old_sources = set(old_metrics["train_seasons"] + old_metrics["holdout_seasons"])
    old_ids = [batch for batch, info in feed_counts.items()
               if any(old_source in source.lower()
                      for source in info["sources"] for old_source in old_sources)]

    report = {"old_feeding_model": {"dated_seasons": 9, "rows": old_metrics["rows"],
                                    "mapped_batches": old_ids},
              "expanded_feeding": {"batches_with_daily_feed": sorted(feed.batch.unique().tolist()),
                                   "rows_usable_for_five_slot_model": len(feed),
                                   "by_batch": feed_counts,
                                   "test_against_batch16": feeding_comparison(feed, old_ids),
                                   "weather_aware_test": weather_feeding_comparison(feed, old_ids)},
              "old_growth_model": {"batches": int(old_growth.batch.nunique()), "rows": len(old_growth)},
              "expanded_growth": {"batches": int(pd.concat([old_growth, new_growth]).batch.nunique()),
                                  "rows_usable": len(old_growth) + len(new_growth),
                                  "new_sampling": sampling_counts,
                                  "test_against_batch16": growth_comparison(old_growth, new_growth)}}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
