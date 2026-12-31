"""Bounded single-burst enumeration and reproducible multi-burst testing."""
from dataclasses import replace
from itertools import product
import random

from engine import Case, capture, execute, load_receiver, pattern, require


def variants(n, limit, max_delay, trials, seed):
    for size in range(1, limit + 1):
        for tc, ht in product(range(max_delay + 1), repeat=2):
            yield Case(n, (size,), tc, ht)
    if limit < 2:
        return
    rng = random.Random(seed)
    edges = sorted({2, limit} | {j * (n // 2) + k for k in (-1, 0, 1)
                                 for j in range(1, 5) if 2 <= j * (n // 2) + k <= limit})
    for i in range(trials):
        total = rng.randint(2, limit) if i % 2 else rng.choice(edges)
        parts = rng.randint(2, min(8, total))
        cuts = [0] + sorted(rng.sample(range(1, total), parts - 1)) + [total]
        bursts = tuple(b - a for a, b in zip(cuts, cuts[1:]))
        yield Case(n, bursts, rng.randint(0, max_delay), rng.randint(0, max_delay))


def rank(case):
    return (sum(case.bursts), len(case.bursts), case.delay + case.ht_delay,
            case.delay, case.bursts)


def reductions(case):
    """Try removing bursts, merging adjacent bursts and reducing sizes or delays."""
    b = case.bursts
    if len(b) > 1:
        for i in range(len(b)):
            yield replace(case, bursts=b[:i] + b[i + 1:])
        for i in range(len(b) - 1):
            yield replace(case, bursts=b[:i] + (b[i] + b[i+1],) + b[i+2:])
    for i, size in enumerate(b):
        for size2 in range(1, size):
            yield replace(case, bursts=b[:i] + (size2,) + b[i+1:])
    for d in range(case.delay):
        yield replace(case, delay=d)
    for h in range(case.ht_delay):
        yield replace(case, ht_delay=h)


def minimize(case, same_failure, budget=5000):
    """Every accepted replacement decreases rank. No monotonicity assumed."""
    tried = 0
    while True:
        for candidate in reductions(case):
            if tried >= budget:
                return case, tried, False
            tried += 1
            if same_failure(candidate):
                case = candidate
                break
        else:
            return case, tried, True


def search(n, limit, max_delay, trials, seed, adapter, label):
    require(1 <= limit <= 2048 and 0 <= trials <= 20000, "invalid scan budget")
    require(0 <= max_delay <= min(8, n // 2 - 1), "delay grid must be 0..8 and < ring/2")
    app = load_receiver(adapter)
    data = pattern(limit, n)

    def test(case):
        return execute(app, n, data[:sum(case.bursts)], capture(case, label))[0]["kind"]

    counts = {"single": 0, "multi": 0, "failed_single": 0, "failed_multi": 0}
    best = None
    seen = set()
    for case in variants(n, limit, max_delay, trials, seed):
        if case in seen:
            continue
        seen.add(case)
        group = "single" if len(case.bursts) == 1 else "multi"
        counts[group] += 1
        kind = test(case)
        if kind != "pass":
            counts["failed_" + group] += 1
            if best is None or rank(case) < rank(best):
                best = case
    if best is not None:
        kind = test(best)
        counts["original_bursts"] = list(best.bursts)
        best, attempts, complete = minimize(best, lambda c: test(c) == kind)
        counts.update(reduction_checks=attempts, reduction_complete=complete)
    return best, counts
