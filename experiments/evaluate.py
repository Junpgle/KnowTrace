"""Held-out evaluation, including cold starts and paired learner bootstrap."""

from collections import defaultdict

import numpy as np
from knowtrace.predictor import metrics


def summarize(rows):
    out = {}
    for segment in ("all", "cold", "repeat"):
        group = [r for r in rows if segment == "all" or r[1] == (segment == "cold")]
        if not group:
            continue
        by_model = {}
        for model in group[0][4]:
            pairs = [(r[4][model], r[3]) for r in group]
            values = metrics(pairs)
            user_loss = defaultdict(list)
            for user, _, _, y, pred in group:
                user_loss[user].append((pred[model] - y) ** 2)
            values["macro_brier"] = sum(sum(v) / len(v) for v in user_loss.values()) / len(
                user_loss
            )
            by_model[model] = values
        out[segment] = {
            "n": len(group),
            "users": len(user_loss),
            "correct": sum(r[3] for r in group),
            "models": by_model,
        }
    return out


def calibration(rows):
    result = []
    for model in ("history", "fixed", "pooled", "v2"):
        for j in range(10):
            pairs = [(r[4][model], r[3]) for r in rows if min(9, int(r[4][model] * 10)) == j]
            if pairs:
                result.append(
                    {
                        "model": model,
                        "bin": j,
                        "n": len(pairs),
                        "predicted": sum(p for p, y in pairs) / len(pairs),
                        "observed": sum(y for p, y in pairs) / len(pairs),
                    }
                )
    return result


def bootstrap(rows, iterations=2000, target="v2", refs=None):
    """Resample users (not answers); paired differences for micro-averaged losses."""
    users = list(dict.fromkeys(r[0] for r in rows))
    if len(users) < 2:
        return {}
    uid = {u: i for i, u in enumerate(users)}
    if refs is None:
        refs = ["history", "fixed", "pooled", "fit_global", "fit_skill"]
    sums = np.zeros((len(users), 1 + 2 * len(refs)))
    for user, _, _, y, pred in rows:
        s = sums[uid[user]]
        s[0] += 1
        for j, model in enumerate(refs):
            s[1 + 2 * j] += (pred[target] - y) ** 2 - (pred[model] - y) ** 2
            s[2 + 2 * j] += np.log(
                (pred[model] if y else 1 - pred[model]) / (pred[target] if y else 1 - pred[target])
            )
    rng = np.random.default_rng(20261219)
    samples = []
    for _ in range(iterations):
        agg = sums[rng.integers(len(users), size=len(users))].sum(axis=0)
        samples.append(agg[1:] / agg[0])
    lows, highs = np.percentile(samples, [2.5, 97.5], axis=0)
    mean = sums[:, 1:].sum(axis=0) / len(rows)
    return {
        m: {
            metric: [float(a[2 * j + k]) for a in (mean, lows, highs)]
            for k, metric in enumerate(("brier", "logloss"))
        }
        for j, m in enumerate(refs)
    }
