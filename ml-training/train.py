"""Train and evaluate the anomaly detector, then write a versioned artifact the backend loads.

    python ml-training/train.py               # trains, evaluates, writes backend/app/ml/artifacts/<version>/
    python ml-training/train.py --activate    # also makes it the version the backend serves

All metrics are measured on held-out SYNTHETIC data (see synthetic.py). They show the detector separates
the injected anomaly shapes from simulator-like noise; they are not a claim about real production traffic.
"""

import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.metrics import precision_recall_fscore_support, roc_auc_score

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

from app.ml.detectors import statistical_flags  # noqa: E402
from app.ml.features import FEATURES, Baseline, featurize  # noqa: E402

from synthetic import KINDS, generate  # noqa: E402

ARTIFACTS = ROOT / "backend" / "app" / "ml" / "artifacts"
BASELINE_SAMPLES = 150  # first five minutes of each series; anomalies never start before sample 200
TARGET_FALSE_POSITIVE_RATE = 0.005


def matrix(series_list) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Features, labels and the statistical rules' verdicts, excluding each series' baseline window."""
    features, labels, rules = [], [], []
    for s in series_list:
        baseline = Baseline.from_samples(s.rows[:BASELINE_SAMPLES])
        features.append(featurize(s.rows, baseline)[BASELINE_SAMPLES:])
        labels.append(s.labels[BASELINE_SAMPLES:])
        flags = statistical_flags(s.rows, baseline)
        rules.append(np.any(np.column_stack(list(flags.values())), axis=1)[BASELINE_SAMPLES:])
    return np.vstack(features), np.concatenate(labels), np.concatenate(rules)


def score(truth: np.ndarray, predicted: np.ndarray, labels: np.ndarray) -> dict:
    precision, recall, f1, _ = precision_recall_fscore_support(truth, predicted, average="binary", zero_division=0)
    return {
        "precision": round(float(precision), 4), "recall": round(float(recall), 4), "f1": round(float(f1), 4),
        "false_positive_rate": round(float(predicted[~truth].mean()), 4),
        "recall_by_kind": {k: round(float(predicted[labels == k].mean()), 4) for k in KINDS if (labels == k).any()},
    }


def detection_delay(series_list, model, threshold) -> dict[str, float]:
    """Median seconds from the start of each anomaly segment to the combined detector's first flag."""
    delays: dict[str, list[int]] = {k: [] for k in KINDS}
    for s in series_list:
        baseline = Baseline.from_samples(s.rows[:BASELINE_SAMPLES])
        rules = np.any(np.column_stack(list(statistical_flags(s.rows, baseline).values())), axis=1)
        flagged = (-model.score_samples(featurize(s.rows, baseline)) > threshold) | rules
        i = BASELINE_SAMPLES
        while i < len(s.labels):
            kind = s.labels[i]
            if not kind:
                i += 1
                continue
            j = i
            while j < len(s.labels) and s.labels[j] == kind:
                j += 1
            hits = np.flatnonzero(flagged[i:j])
            delays[kind].append(int(hits[0]) if len(hits) else j - i)
            i = j
    return {k: float(np.median(v)) * 2 for k, v in delays.items() if v}  # seconds at 2 s sampling


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--activate", action="store_true")
    args = parser.parse_args()

    train = generate(args.seed, services=40, samples=1800, anomalies_per_service=0)
    test = generate(args.seed + 1000, services=40, samples=1800, anomalies_per_service=6)
    x_train, _, rules_train = matrix(train)
    x_test, y_test, rules_test = matrix(test)

    params = {"n_estimators": 200, "max_samples": 4096, "random_state": args.seed}
    model = IsolationForest(**params).fit(x_train)
    threshold = float(np.quantile(-model.score_samples(x_train), 1 - TARGET_FALSE_POSITIVE_RATE))

    scores = -model.score_samples(x_test)
    truth = y_test != ""
    forest = scores > threshold
    metrics = {
        "dataset": "synthetic (held out, different seed from training)",
        "test_samples": int(len(truth)), "anomalous_samples": int(truth.sum()),
        "isolation_forest": {**score(truth, forest, y_test), "roc_auc": round(float(roc_auc_score(truth, scores)), 4)},
        "statistical_rules": score(truth, rules_test, y_test),
        "combined": score(truth, forest | rules_test, y_test),
        "training_false_positive_rate_combined": round(float(
            ((-model.score_samples(x_train) > threshold) | rules_train).mean()), 4),
        "median_detection_delay_s": detection_delay(test, model, threshold),
    }

    version = f"iforest-{datetime.now(UTC):%Y%m%d}-s{args.seed}"
    out = ARTIFACTS / version
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, out / "model.joblib", compress=3)
    digest = hashlib.sha256((out / "model.joblib").read_bytes()).hexdigest()
    metadata = {
        "version": version, "algorithm": "IsolationForest", "params": params, "features": FEATURES,
        "threshold": threshold, "target_false_positive_rate": TARGET_FALSE_POSITIVE_RATE,
        "trained_at": datetime.now(UTC).isoformat(), "sklearn_version": sklearn.__version__,
        "training": {"series": len(train), "samples": int(len(x_train)), "seed": args.seed, "labels": "normal only"},
        "metrics": metrics, "sha256": digest,
    }
    (out / "metadata.json").write_text(json.dumps(metadata, indent=2))
    if args.activate:
        (ARTIFACTS / "ACTIVE").write_text(version + "\n")
    print(json.dumps({"version": version, **metrics}, indent=2))


if __name__ == "__main__":
    main()
