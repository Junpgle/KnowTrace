"""Within-course features available before a response, independent of the gate."""

from collections import deque
from dataclasses import dataclass, field


@dataclass(slots=True)
class _Series:
    n: int = 0
    hits: int = 0
    last: int = -1
    run: int = 0
    first: int = 0
    start: int = 0
    end: int = 0
    gap: int = 0
    weighted: float = 0.5
    recent: deque = field(default_factory=lambda: deque(maxlen=8))

    def add(self, y, position):
        if not self.n:
            self.start = position
            self.first = y
        self.n += 1
        self.hits += y
        self.run = self.run + 1 if self.last == y else 1
        self.last = y
        self.gap = position - self.end
        self.end = position
        self.weighted = 0.70 * self.weighted + 0.30 * y
        self.recent.append(y)

    def probability(self, prior):
        return (self.hits + 4 * prior) / (self.n + 4)


class PracticeHistory:
    """One instance per student and course, reset between courses.

    Track the learner's own success rates after similar practice patterns.
    A skill identifier is only a lookup key, never a training input. Memory
    grows with the number of distinct skills, not the number of attempts.
    """

    def __init__(self):
        self.course = _Series()
        self.points = {}
        self.previous = None
        self.transitions = {}
        self.window = deque(maxlen=25)
        self.last_size = 0
        self.last_accuracy = 0.5

    def _keys(self, skill, point):
        course = self.course
        repeat = skill == self.previous
        return (
            ("repeat", repeat),
            ("next", repeat, course.last),
            ("return", point.last),
            ("stage", min(5, point.n)),
            ("depth", min(4, point.run), point.last),
            ("prior", min(5, course.run), course.last),
        )

    def observe_batch(self, rows):
        """Called once after predicting the whole batch. Each row is (skill, y)."""
        if not rows:
            return
        self.last_size = len(rows)
        self.last_accuracy = sum(y for _, y in rows) / self.last_size
        course = self.course
        for skill, y in rows:
            point = self.points.get(skill)
            if point is None:
                point = self.points[skill] = _Series()
            if course.n:
                for key in self._keys(skill, point):
                    counts = self.transitions.get(key)
                    if counts is None:
                        counts = self.transitions[key] = [0, 0]
                    counts[0] += y
                    counts[1] += 1
            point.add(y, course.n)
            self.previous = skill
            self.window.append(y)
            course.add(y, course.n)

    def features(self, skill, base, raw):
        course = self.course
        if not course.n:
            raise ValueError("Practice features require an observed course history")
        point = self.points.get(skill)
        if point is None:
            point = _Series()
        previous = self.points[self.previous]
        direction = 1.0 if raw > base else -1.0
        rate = (course.hits + 1) / (course.n + 2)
        local = point.probability(rate)

        def relative(probability):
            return direction * (probability - base)

        features = {
            "trace_last": course.last,
            "trace_skill": point.last,
            "trace_skill_run": point.run,
            "trace_skill_first": point.first if point.n else -1,
            "trace_correct": point.hits,
            "trace_missed": point.n - point.hits,
            "trace_frame": course.run,
            "trace_gap": course.n - point.end if point.n else 0,
            "trace_prior_gap": point.gap if point.n > 1 else 0,
            "trace_age": course.n - point.start if point.n else 0,
            "trace_wave": relative(course.weighted),
            "trace_local": relative(point.weighted) if point.n else 0,
            "trace_prior_fraction": relative(self.last_accuracy),
            "trace_prior_batch": self.last_size,
            "trace_frame_rate": relative((sum(self.window) + rate * 3) / (len(self.window) + 3)),
            "trace_last_skill": relative(previous.probability(rate)),
            "trace_old_n": previous.n,
            "trace_old_run": previous.run,
            "trace_streak": direction * (2 * point.last - 1) * point.run,
            "trace_after": direction * (2 * course.last - 1) * course.run,
            "trace_trend": direction * (point.weighted - local) if point.n else 0.0,
            "trace_adv": direction * (local - rate),
            "trace_rate": direction * (rate - 0.5),
            "trace_recent": relative((sum(point.recent) + 4 * rate) / (len(point.recent) + 4)),
            "trace_prior_new": relative((course.hits - point.hits + 1) / (course.n - point.n + 2)),
        }
        for key in self._keys(skill, point):
            hits, n = self.transitions.get(key, (0, 0))
            features["trace_" + key[0] + "_rate"] = relative((hits + rate * 6) / (n + 6))
            features["trace_" + key[0] + "_freq"] = n / course.n
        return features
