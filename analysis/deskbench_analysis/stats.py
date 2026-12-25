"""Deterministic statistics for the deskbench analysis. Standard library only.

- SplitMix64: a small, fully specified PRNG, so bootstrap draws are identical on every Python version and platform
  (the stdlib `random` module is not guaranteed stable across versions).
- task_cluster_bootstrap: resamples TASKS (clusters) with replacement, stratified by task category, and keeps every
  run of a drawn task. The same drawn task list is used for both agents in a replicate, so agent differences are
  matched by task.
- percentile (type 7 linear interpolation), wilson (run-level reference interval), sign_test (exact, two-sided).
"""
import math

MASK64 = (1 << 64) - 1


class SplitMix64:
    def __init__(self, seed):
        self.state = int(seed) & MASK64

    def next64(self):
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK64
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK64
        return z ^ (z >> 31)

    def below(self, n):
        """Uniform integer in [0, n) by rejection sampling (no modulo bias)."""
        if n <= 0:
            raise ValueError("n must be positive")
        limit = (1 << 64) - ((1 << 64) % n)
        while True:
            x = self.next64()
            if x < limit:
                return x % n


def ratio(num, den):
    return None if den == 0 else num / den


def percentile(sorted_vals, p):
    """Type 7 (linear interpolation) percentile of an already sorted list; p in [0, 1]."""
    if not sorted_vals:
        return None
    h = (len(sorted_vals) - 1) * p
    lo = math.floor(h)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (h - lo) * (sorted_vals[hi] - sorted_vals[lo])


def wilson(k, n, z=1.959963984540054):
    """Wilson score interval for k of n. Reference only: it treats runs as independent (ignores task clustering)."""
    if n == 0:
        return None
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [max(0.0, centre - half), min(1.0, centre + half)]


def sign_test(diffs):
    """Exact two-sided sign test on per-task differences; zeros are dropped. Returns dict."""
    pos = sum(1 for d in diffs if d > 0)
    neg = sum(1 for d in diffs if d < 0)
    n = pos + neg
    if n == 0:
        return {"positive": 0, "negative": 0, "ties": len(diffs), "p_two_sided": None}
    k = min(pos, neg)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return {"positive": pos, "negative": neg, "ties": len(diffs) - n, "p_two_sided": min(1.0, 2 * tail)}


def task_cluster_bootstrap(counts, strata, agents, metrics, replicates, seed, ci=0.95, comparison=None):
    """counts: {task: {agent: {field: int}}}; strata: {category: [task ids]} (sorted); metrics: {name: (num, den)}.

    Each replicate draws len(stratum) tasks with replacement from every stratum (same draw for all agents), sums the
    counts of the drawn tasks, and evaluates every metric per agent, pooled over agents, and the matched difference
    comparison[0] - comparison[1]. Replicates whose denominator is 0 are undefined; they are counted and left out
    of the percentiles. Returns {metric: {scope: {"lo", "hi", "undefined", "defined"}}}.
    """
    rng = SplitMix64(seed)
    fields = sorted({f for (num, den) in metrics.values() for f in (num, den)})
    order = [(cat, list(strata[cat])) for cat in sorted(strata)]
    scopes = list(agents) + ["pooled"] + (["diff"] if comparison else [])
    vals = {m: {s: [] for s in scopes} for m in metrics}
    undefined = {m: {s: 0 for s in scopes} for m in metrics}
    for _ in range(int(replicates)):
        tot = {a: dict.fromkeys(fields, 0) for a in agents}
        for _cat, tasks in order:
            for _i in range(len(tasks)):
                t = tasks[rng.below(len(tasks))]
                for a in agents:
                    c = counts[t][a]
                    ta = tot[a]
                    for f in fields:
                        ta[f] += c.get(f, 0)
        for m, (num, den) in metrics.items():
            per = {}
            for a in agents:
                per[a] = ratio(tot[a][num], tot[a][den])
            pooled = ratio(sum(tot[a][num] for a in agents), sum(tot[a][den] for a in agents))
            per["pooled"] = pooled
            if comparison:
                x, y = per[comparison[0]], per[comparison[1]]
                per["diff"] = None if (x is None or y is None) else x - y
            for s in scopes:
                if per[s] is None:
                    undefined[m][s] += 1
                else:
                    vals[m][s].append(per[s])
    alpha = (1 - ci) / 2
    out = {}
    for m in metrics:
        out[m] = {}
        for s in scopes:
            v = sorted(vals[m][s])
            out[m][s] = {"lo": percentile(v, alpha), "hi": percentile(v, 1 - alpha),
                         "undefined": undefined[m][s], "defined": len(v)}
    return out
