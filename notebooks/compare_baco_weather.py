"""Compare Calapan-only and Calapan+Baco next-day weather models.

Run from the CAPSTONE2 directory: py -3 notebooks/compare_baco_weather.py
The source Baco CSV contains two tables. Only comparable daily means for
temperature, humidity, and pressure are used. Models are not deployed.
"""

from pathlib import Path
import json

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, r2_score


ROOT = Path(__file__).resolve().parents[1]
BACO_FILE = ROOT / "data of shrimp/unprocess/weather/open-meteo-13.39N121.10E11m (1).csv"
CALAPAN_FILE = ROOT / "capstone/Shrimply_Smart/dataset/data/calapan_daily_features.csv"
TARGETS = ("temperature", "humidity", "pressure")


def load_baco():
    with BACO_FILE.open(encoding="utf-8-sig", errors="replace") as handle:
        headers = [i for i, line in enumerate(handle) if line.startswith("time,")]
    if len(headers) != 2:
        raise ValueError(f"Expected two weather tables; found {len(headers)}")
    hourly = pd.read_csv(BACO_FILE, skiprows=headers[0], nrows=headers[1] - headers[0] - 2)
    hourly["date"] = pd.to_datetime(hourly["time"]).dt.normalize()
    hourly = hourly.groupby("date", as_index=False).agg(
        humidity=("relative_humidity_2m (%)", "mean"),
        pressure=("surface_pressure (hPa)", "mean"),
    )
    daily = pd.read_csv(BACO_FILE, skiprows=headers[1])
    daily["date"] = pd.to_datetime(daily["time"]).dt.normalize()
    temp_col = next(col for col in daily if col.startswith("temperature_2m_mean"))
    daily = daily[["date", temp_col]].rename(columns={temp_col: "temperature"})
    return hourly.merge(daily, on="date", validate="one_to_one")


def make_features(frame, target):
    df = frame[["date", target]].dropna().sort_values("date").copy()
    # A gap must never be treated as the previous calendar day.
    df = df.set_index("date").asfreq("D")
    df["month"] = df.index.month
    df["doy_sin"] = np.sin(2 * np.pi * df.index.dayofyear / 365.25)
    df["doy_cos"] = np.cos(2 * np.pi * df.index.dayofyear / 365.25)
    for lag in range(1, 8):
        df[f"lag{lag}"] = df[target].shift(lag)
    df["roll3"] = df[target].shift(1).rolling(3).mean()
    df["roll7"] = df[target].shift(1).rolling(7).mean()
    df["next_day"] = df[target].shift(-1)
    return df.dropna().reset_index()


def score(train, test, features):
    model = HistGradientBoostingRegressor(
        max_iter=250, max_depth=6, learning_rate=0.05,
        early_stopping=True, random_state=42,
    )
    model.fit(train[features], train["next_day"])
    pred = model.predict(test[features])
    return {
        "train_rows": len(train), "test_rows": len(test),
        "mae": round(float(mean_absolute_error(test["next_day"], pred)), 4),
        "r2": round(float(r2_score(test["next_day"], pred)), 4),
    }


def main():
    calapan = pd.read_csv(CALAPAN_FILE, parse_dates=["date"])
    baco = load_baco()
    results = []
    for target in TARGETS:
        c = make_features(calapan, target)
        b = make_features(baco, target)
        for year in (2025, 2026):
            cutoff = pd.Timestamp(f"{year}-01-01")
            end = pd.Timestamp(f"{year + 1}-01-01")
            # Input rows dated before cutoff but targeting the test year are
            # excluded from training, preventing boundary target leakage.
            ctrain = c[c["date"] < cutoff - pd.Timedelta(days=1)].copy()
            btrain = b[(b["date"] >= pd.Timestamp("2016-01-01")) &
                       (b["date"] < cutoff - pd.Timedelta(days=1))].copy()
            test = c[(c["date"] >= cutoff) & (c["date"] < end)].copy()
            if test.empty:
                continue
            cols = [x for x in c if x not in ("date", "next_day", target)] + [target]
            baseline = score(ctrain, test, cols)
            combined = score(pd.concat([ctrain, btrain], ignore_index=True), test, cols)
            results.append({"target": target, "test_year": year,
                            "baco_train_rows": len(btrain),
                            "calapan_only": baseline, "with_baco": combined})
    print(json.dumps({"baco_date_range": [str(baco.date.min().date()),
                                         str(baco.date.max().date())],
                      "comparison": results}, indent=2))


if __name__ == "__main__":
    main()
