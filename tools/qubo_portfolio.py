"""
Phase 3 problem builder: cardinality- and sector-constrained stock selection as a QUBO
====================================================================================
Implements the formulation fixed in docs/research/PHASE3_PREREGISTRATION.md.

Pure Python (standard library only), so the main test suite can run it in the app's .venv,
which has no numpy. The benchmark (tools/bench_quantum_selection.py) uses numpy on top.

Problem. Choose exactly K of n stocks (binary x_i, equal weight 1/K), at most `cap` per sector,
maximising

    f(x) = lam * S(x) / sd_S  -  (1 - lam) * R(x) / sd_R

    S(x) = (1/K)   * sum_i score_i x_i         average frozen Sector Leaders score
    R(x) = (1/K^2) * x' Sigma x                variance of the equal-weight portfolio

sd_S and sd_R are the standard deviations of S and R over `n_samples` uniformly random
K-subsets of the instance (seeded, sector cap ignored). One unit of either term is therefore
"one standard deviation across random portfolios", which makes lam = 0.5 an even trade-off.

Written as an energy to minimise:  E_obj(x) = -f(x) = x' B x - a . x
with a_i = lam * score_i / (K sd_S) and B = (1 - lam) * Sigma / (K^2 sd_R).

QUBO. Constraints become quadratic penalties, weighted by P:

    pen(x, y) = (sum_i x_i - K)^2 + sum_{binding sectors s} (sum_{i in s} x_i + sum_b w_b y_b - cap)^2

A sector is "binding" only when it has more than `cap` members and K > cap; otherwise its cap
cannot be broken by a point with exactly K stocks, and it needs no penalty. Each binding sector
gets slack bits y_b with weights w_b (1, 2, ... clipped so they sum to `cap`), so
`count + slack = cap` is solvable exactly when count <= cap.

    E(z) = E_obj(x) + P * pen(x, y),   z = (x, y)

Penalty weight (proof). pen is a sum of squares of integers, so pen = 0 at a feasible x with the
right slack and pen >= 1 at every infeasible x, whatever the slack. Let LB be a lower bound of
E_obj over all of {0,1}^n and x0 any feasible point. If P > E_obj(x0) - LB, every infeasible z has
E(z) >= LB + P > E_obj(x0) >= min over feasible points, so the minimum-energy point is feasible.
We use LB = sum_i min(0, B_ii - a_i) + sum_{i<j} min(0, 2 B_ij) (valid for any B), x0 = the
greedy solution, and P = PENALTY_SAFETY * (E_obj(x0) - LB).
"""

import itertools
import math
import random
from dataclasses import dataclass, field

PENALTY_SAFETY = 1.05
SCALE_SAMPLES = 2000
SCALE_SEED = 20261108


# ---------------------------------------------------------------- instance

@dataclass
class Instance:
    symbols: list
    sectors: list
    scores: list
    cov: list               # n x n covariance (list of lists)
    k: int
    cap: int = 3
    lam: float = 0.5
    sd_s: float = 1.0
    sd_r: float = 1.0
    a: list = field(default_factory=list)     # linear reward
    b: list = field(default_factory=list)     # quadratic risk, n x n
    slack: list = field(default_factory=list)  # [(sector, [member idx], [bit weights])]

    @property
    def n(self):
        return len(self.symbols)

    @property
    def n_slack(self):
        return sum(len(w) for _, _, w in self.slack)

    @property
    def n_qubits(self):
        return self.n + self.n_slack


def slack_weights(cap: int):
    """Bit weights 1, 2, 4, ... with the last one clipped so they sum to exactly `cap`."""
    ws, total, w = [], 0, 1
    while total < cap:
        w_eff = min(w, cap - total)
        ws.append(w_eff)
        total += w_eff
        w *= 2
    return ws


def _portfolio_s_r(scores, cov, idx, k):
    s = sum(scores[i] for i in idx) / k
    r = sum(cov[i][j] for i in idx for j in idx) / (k * k)
    return s, r


def _sd(xs):
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def make_instance(symbols, sectors, scores, cov, k, cap=3, lam=0.5,
                  n_samples=SCALE_SAMPLES, seed=SCALE_SEED, sd_s=None, sd_r=None):
    """Build an Instance with normalised coefficients. sd_s / sd_r can be passed in to reuse
    a scale (the lam sensitivity runs share the scale of the primary run)."""
    n = len(symbols)
    if not (len(sectors) == len(scores) == len(cov) == n) or any(len(row) != n for row in cov):
        raise ValueError("symbols, sectors, scores and cov must all have length n")
    if not 1 <= k < n:
        raise ValueError(f"need 1 <= k < n, got k={k}, n={n}")
    if not 0.0 <= lam <= 1.0:
        raise ValueError("lam must be in [0, 1]")
    if sd_s is None or sd_r is None:
        rng = random.Random(seed)
        ss, rr = [], []
        for _ in range(n_samples):
            s, r = _portfolio_s_r(scores, cov, rng.sample(range(n), k), k)
            ss.append(s)
            rr.append(r)
        sd_s = sd_s if sd_s is not None else _sd(ss)
        sd_r = sd_r if sd_r is not None else _sd(rr)
    if sd_s <= 0 or sd_r <= 0:
        raise ValueError("degenerate instance: zero spread in score or risk")
    a = [lam * scores[i] / (k * sd_s) for i in range(n)]
    b = [[(1.0 - lam) * cov[i][j] / (k * k * sd_r) for j in range(n)] for i in range(n)]

    members = {}
    for i, s in enumerate(sectors):
        members.setdefault(s, []).append(i)
    slack = []
    if k > cap:
        for s in sorted(members):
            if len(members[s]) > cap:
                slack.append((s, members[s], slack_weights(cap)))
    return Instance(list(symbols), list(sectors), list(scores), [list(r) for r in cov], k, cap,
                    lam, sd_s, sd_r, a, b, slack)


# ---------------------------------------------------------------- objective and constraints

def objective(inst: Instance, x) -> float:
    """f(x), to maximise (normalised score reward minus normalised risk)."""
    on = [i for i, v in enumerate(x) if v]
    return sum(inst.a[i] for i in on) - sum(inst.b[i][j] for i in on for j in on)


def obj_energy(inst: Instance, x) -> float:
    return -objective(inst, x)


def is_feasible(inst: Instance, x) -> bool:
    if sum(x) != inst.k:
        return False
    counts = {}
    for i, v in enumerate(x):
        if v:
            counts[inst.sectors[i]] = counts.get(inst.sectors[i], 0) + 1
    return all(c <= inst.cap for c in counts.values())


def penalty(inst: Instance, x, y) -> int:
    """Integer penalty pen(x, y); y lists the slack bits in the order of inst.slack."""
    pen = (sum(x) - inst.k) ** 2
    pos = 0
    for _, idx, ws in inst.slack:
        tot = sum(x[i] for i in idx) + sum(w * y[pos + b] for b, w in enumerate(ws))
        pen += (tot - inst.cap) ** 2
        pos += len(ws)
    return pen


def best_slack(inst: Instance, x):
    """Slack bits that minimise each sector's penalty term (exact zero when x is feasible)."""
    y = []
    for _, idx, ws in inst.slack:
        need = inst.cap - sum(x[i] for i in idx)
        best = min(itertools.product((0, 1), repeat=len(ws)),
                   key=lambda bits: abs(sum(w * v for w, v in zip(ws, bits)) - need))
        y.extend(best)
    return y


def split(inst: Instance, z):
    """QUBO variables -> (stock bits x, slack bits y)."""
    return list(z[:inst.n]), list(z[inst.n:])


def join(inst: Instance, x, y=None):
    return list(x) + list(best_slack(inst, x) if y is None else y)


# ---------------------------------------------------------------- QUBO

@dataclass
class Qubo:
    n_vars: int
    q: dict                 # {(i, j): coef} with i <= j; (i, i) is the linear term
    offset: float
    p: float                # penalty weight used

    def energy(self, z) -> float:
        e = self.offset
        for (i, j), c in self.q.items():
            if z[i] and z[j]:
                e += c
        return e

    def ising(self):
        """(h, J, const) with z_i = (1 - s_i)/2, s_i in {+1, -1}:
        E = const + sum_i h_i s_i + sum_{i<j} J_ij s_i s_j."""
        h = [0.0] * self.n_vars
        jj, const = {}, self.offset
        for (i, j), c in self.q.items():
            if i == j:
                const += c / 2
                h[i] -= c / 2
            else:
                const += c / 4
                h[i] -= c / 4
                h[j] -= c / 4
                jj[(i, j)] = jj.get((i, j), 0.0) + c / 4
        return h, jj, const


def _add(q, i, j, c):
    if c == 0:
        return
    key = (i, j) if i <= j else (j, i)
    q[key] = q.get(key, 0.0) + c


def objective_lower_bound(inst: Instance) -> float:
    """Valid lower bound of E_obj over all of {0,1}^n (no assumption on B)."""
    n = inst.n
    lb = sum(min(0.0, inst.b[i][i] - inst.a[i]) for i in range(n))
    lb += sum(min(0.0, 2 * inst.b[i][j]) for i in range(n) for j in range(i + 1, n))
    return lb


def penalty_weight(inst: Instance, safety=PENALTY_SAFETY) -> float:
    x0 = greedy(inst)
    return safety * (obj_energy(inst, x0) - objective_lower_bound(inst))


def build_qubo(inst: Instance, p=None) -> Qubo:
    n, k, cap = inst.n, inst.k, inst.cap
    p = penalty_weight(inst) if p is None else p
    q, offset = {}, 0.0
    # objective: x'Bx - a.x
    for i in range(n):
        _add(q, i, i, inst.b[i][i] - inst.a[i])
        for j in range(i + 1, n):
            _add(q, i, j, 2 * inst.b[i][j])
    # cardinality: (sum x - K)^2
    for i in range(n):
        _add(q, i, i, p * (1 - 2 * k))
        for j in range(i + 1, n):
            _add(q, i, j, 2 * p)
    offset += p * k * k
    # binding sectors: (sum_{i in s} x_i + sum w_b y_b - cap)^2
    pos = n
    for _, idx, ws in inst.slack:
        terms = [(i, 1) for i in idx] + [(pos + b, w) for b, w in enumerate(ws)]
        for t, (u, cu) in enumerate(terms):
            _add(q, u, u, p * (cu * cu - 2 * cap * cu))
            for v, cv in terms[t + 1:]:
                _add(q, u, v, 2 * p * cu * cv)
        offset += p * cap * cap
        pos += len(ws)
    return Qubo(inst.n_qubits, q, offset, p)


# ---------------------------------------------------------------- reference solutions

def _can_add(inst, counts, i):
    return counts.get(inst.sectors[i], 0) < inst.cap


def greedy(inst: Instance):
    """Add the stock with the largest gain in f, respecting the sector cap, until K are chosen.
    Ties go to the lower index. Always returns a feasible point when one exists."""
    x, counts, on = [0] * inst.n, {}, []
    for _ in range(inst.k):
        best, best_gain = None, None
        for i in range(inst.n):
            if x[i] or not _can_add(inst, counts, i):
                continue
            gain = inst.a[i] - inst.b[i][i] - 2 * sum(inst.b[i][j] for j in on)
            if best_gain is None or gain > best_gain:
                best, best_gain = i, gain
        if best is None:
            raise ValueError("no feasible selection: K exceeds what the sector caps allow")
        x[best] = 1
        on.append(best)
        counts[inst.sectors[best]] = counts.get(inst.sectors[best], 0) + 1
    return x


def feasible_subsets(inst: Instance):
    """Every feasible selection, as a tuple of chosen indices."""
    for idx in itertools.combinations(range(inst.n), inst.k):
        counts = {}
        ok = True
        for i in idx:
            c = counts.get(inst.sectors[i], 0) + 1
            if c > inst.cap:
                ok = False
                break
            counts[inst.sectors[i]] = c
        if ok:
            yield idx


def brute_force(inst: Instance):
    """Exact optimum over all feasible K-subsets.
    Returns {best_x, best_f, worst_f, n_feasible, n_optimal}."""
    best_f = worst_f = None
    best_idx, n_feas, n_opt = None, 0, 0
    a, b = inst.a, inst.b
    for idx in feasible_subsets(inst):
        f = sum(a[i] for i in idx) - sum(b[i][j] for i in idx for j in idx)
        n_feas += 1
        if best_f is None or f > best_f + 1e-12:
            best_f, best_idx, n_opt = f, idx, 1
        elif abs(f - best_f) <= 1e-12:
            n_opt += 1
        if worst_f is None or f < worst_f:
            worst_f = f
    if best_idx is None:
        raise ValueError("instance has no feasible selection")
    x = [0] * inst.n
    for i in best_idx:
        x[i] = 1
    return {"best_x": x, "best_f": best_f, "worst_f": worst_f,
            "n_feasible": n_feas, "n_optimal": n_opt}


def approx_ratio(inst: Instance, x, best_f, worst_f) -> float:
    """Normalised approximation ratio: 1 at the optimum, 0 at the worst feasible point,
    0 for any infeasible point."""
    if not is_feasible(inst, x):
        return 0.0
    if best_f == worst_f:
        return 1.0
    return (objective(inst, x) - worst_f) / (best_f - worst_f)
