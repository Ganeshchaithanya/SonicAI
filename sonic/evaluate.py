"""Compare next-day work-count forecasts on an observed, complete calendar series."""
import argparse
import csv
from datetime import date, timedelta
from statistics import mean


def load_counts(path):
    with open(path, encoding="utf-8", newline="") as handle:
        rows = [(date.fromisoformat(row["day"]), int(row["verified_work_records"]))
                for row in csv.DictReader(handle)]
    if len(rows) < 28 or any(count < 0 for _, count in rows):
        raise ValueError("Supply at least 28 complete days of nonnegative observed counts")
    if any(current[0] - previous[0] != timedelta(days=1) for previous, current in zip(rows, rows[1:])):
        raise ValueError("Dates must be consecutive and sorted")
    return rows


def evaluate(rows, catboost=False):
    counts = [count for _, count in rows]
    features = [[counts[i - 1], mean(counts[i - 7:i]), rows[i][0].weekday()]
                for i in range(7, len(rows))]
    labels = counts[7:]
    split = max(1, int(len(labels) * 0.75))
    holdout = features[split:]
    predictions = {"persistence": [row[0] for row in holdout],
                   "trailing_week_mean": [row[1] for row in holdout]}
    if catboost:
        from catboost import CatBoostRegressor

        model = CatBoostRegressor(iterations=200, depth=3, random_seed=42,
                                  verbose=False, allow_writing_files=False, thread_count=1)
        model.fit(features[:split], labels[:split])
        predictions["catboost"] = [max(0.0, float(value)) for value in model.predict(holdout)]
    actual = labels[split:]
    return {
        "holdout_days": len(actual),
        "metric": "next_day_mean_absolute_error",
        "errors": {name: mean(abs(y - predicted) for y, predicted in zip(actual, values, strict=True))
                   for name, values in predictions.items()},
    }


if __name__ == "__main__":
    import json

    parser = argparse.ArgumentParser()
    parser.add_argument("csv", help="Columns: day,verified_work_records")
    parser.add_argument("--catboost", action="store_true")
    args = parser.parse_args()
    print(json.dumps(evaluate(load_counts(args.csv), args.catboost), indent=2))
