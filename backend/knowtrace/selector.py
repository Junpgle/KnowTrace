"""Online choice among the four forecasts available for every diagnosis.

One instance per (user, course, BKT version). Always choose before observing.
See experiments.selection for the validation-only search and external evaluation.
"""

POLICY = "brier_prefix_v1"
WARMUP = 10
# Additive costs on the SUM of squared errors. Their per-answer effect is cost / n.
# Insertion order gives the smaller-cost model precedence on exact ties.
COST = {"v2": 0.0, "pooled": 0.2, "history": 3.2, "fixed": 6.2}
MODELS = tuple(COST)


class Selector:
    def __init__(self):
        self.n = 0
        self.errors = dict.fromkeys(MODELS, 0.0)

    def pick(self):
        if self.n < WARMUP:
            return "v2"
        return min(MODELS, key=lambda m: self.errors[m] + COST[m])

    def observe(self, probabilities, correct):
        # Score all candidates, including ones not served, on exactly the same answers.
        errors = {m: (probabilities[m] - correct) ** 2 for m in MODELS}
        for model, loss in errors.items():
            self.errors[model] += loss
        self.n += 1

    def decision(self):
        """Explanation at a single time point, before any subsequent observations."""
        selected = self.pick()
        leader = min(MODELS, key=self.errors.get) if self.n else None
        reason = "warmup" if self.n < WARMUP else "leader" if selected == leader else "guard"
        return {
            "policy": POLICY,
            "model": selected,
            "warmup": WARMUP,
            "leader": leader,
            "reason": reason,
            "criteria": {
                m: {
                    "brier": self.errors[m] / self.n if self.n else None,
                    "cost": COST[m],
                    "adjusted": (self.errors[m] + COST[m]) / self.n if self.n else None,
                }
                for m in MODELS
            },
        }
