"""Paired, counterfactual simulations for item choice and review order only."""

import math
import random
from collections import Counter, defaultdict

import numpy as np
from knowtrace.adaptive import choose
from knowtrace.bkt import update_mastery
from knowtrace.learning_insights import review_order


def aggregate(values):
    out = {}
    for policy, rows in values.items():
        out[policy] = {}
        for key in rows[0]:
            samples = np.array([r[key] for r in rows])
            mean = samples.mean()
            delta = 1.96 * samples.std(ddof=1) / math.sqrt(len(samples))
            out[policy][key] = [float(v) for v in (mean, mean - delta, mean + delta)]
    return out


def simulate(n=1000, seed=20271219, length=15, depth=3):
    selection, review = defaultdict(list), defaultdict(list)
    for rep in range(n):
        rng = random.Random(seed + rep)
        points = list(range(12))
        ability = rng.gauss(0.25, 0.95)
        theta = {k: ability + rng.gauss(0, 0.75) for k in points}
        # Responses and noise are fixed BEFORE policy choice. No learning gain is
        # assumed. Difficulty levels have Rasch locations -1, 0 and +1.
        bank = []
        for k in points:
            for d in (1, 2, 3):
                for _ in range(2):
                    p = 1 / (1 + math.exp((d - 2) - theta[k]))
                    bank.append(
                        {
                            "knowledge_point_id": k,
                            "difficulty": d,
                            "attempts": 0,
                            "chance": p,
                            "outcome": int(rng.random() < p),
                        }
                    )
        order = rng.sample(bank, len(bank))
        firsts = sorted(order, key=lambda r: r["difficulty"])
        # Emulate the initial breadth pass on equally unobserved skills.
        first = {k: next(r for r in firsts if r["knowledge_point_id"] == k) for k in points}
        start = sorted(first.values(), key=order.index)
        pool = start + [r for r in firsts if not any(r is x for x in start)]
        for name, items in [
            ("fixed", bank[:]),
            ("random", order[:]),
            ("adaptive", pool[:]),
            ("balanced", pool[:]),
        ]:
            last = None
            chosen = []
            visits = Counter()
            for _ in range(length):
                row = (
                    choose(items, last, visits=visits if name == "balanced" else None)[0]
                    if name in ("adaptive", "balanced")
                    else items[0]
                )
                visits[row["knowledge_point_id"]] += 1
                items.remove(row)
                chosen.append(row)
                last = {
                    "primary_knowledge_point_id": row["knowledge_point_id"],
                    "difficulty": row["difficulty"],
                    "is_correct": row["outcome"],
                }
            selection[name].append(
                {
                    "skills": len({r["knowledge_point_id"] for r in chosen}),
                    "information": sum(r["chance"] * (1 - r["chance"]) for r in chosen)
                    / len(chosen),
                    "accuracy": sum(r["outcome"] for r in chosen) / len(chosen),
                }
            )
        # A separate prior assessment with 6 distinct tasks per concept. Its
        # unseen next assessment is generated once, identically for all policies.
        parents = defaultdict(list)
        errors, counts = Counter(), Counter()
        points_by_id, post = {}, {}
        for k in points:
            if k % depth:
                parents[k].append(k - 1)
            mastery = 0.2
            for row in bank[k * 6 : k * 6 + 6]:
                mastery = update_mastery(mastery, row["outcome"])[1]
                errors[k] += 1 - row["outcome"]
            counts[k] = 6
            points_by_id[k] = {
                "display_mastery": mastery,
                "observations": 6,
                "canonical_name": str(k),
            }
            post[k] = int(rng.random() > 1 / (1 + math.exp(-theta[k])))
        priority, path = review_order(points_by_id, errors, counts, parents)
        weakest = set(sorted(points, key=theta.get)[:4])
        for name, seq in [
            ("fixed", points[:6]),
            ("random", rng.sample(points, 6)),
            ("priority", priority[:6]),
            ("path", [k for k, _ in path]),
        ]:
            review[name].append(
                {
                    "weak_recall": len(set(seq) & weakest) / 4,
                    "future_error_rate": sum(post[k] for k in seq) / 6,
                    "violations": sum(
                        a not in seq[:j] for j, k in enumerate(seq) for a in parents[k]
                    ),
                }
            )
    return {"n": n, "seed": seed, "selection": aggregate(selection), "review": aggregate(review)}

if __name__ == "__main__":
    import json
    result = {}
    for length, depth in [(15,3), (5,2), (10,4), (20,6), (30,12)]:
        data = simulate(length=length, depth=depth)
        result[str(length)] = dict(depth=depth, **data)
        print(length,depth,*[(round(d['skills'][0],3),round(d['information'][0],5)) for d in data['selection'].values()], round(data['review']['path']['weak_recall'][0],4), data['review']['path']['violations'][0],flush=True)
    with open('sensitivity.json','w') as file:
        json.dump(result,file,indent=2)
