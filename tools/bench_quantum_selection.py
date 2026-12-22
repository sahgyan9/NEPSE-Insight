"""
Phase 3 benchmark: quantum vs classical solvers for constrained stock selection
==============================================================================
Implements docs/research/PHASE3_PREREGISTRATION.md. Read that first: it fixes the
formulation, instances, seeds, solver settings and metrics before any result was seen.

The question is how well and how fast each method solves the selection problem, not whether
the selected stocks earn money (Phase 2 and the forward test answer that).

Runs in .venv-quantum (see requirements-quantum.txt), not the app's .venv:

    .venv-quantum/Scripts/python.exe tools/bench_quantum_selection.py instances
    .venv-quantum/Scripts/python.exe tools/bench_quantum_selection.py classical
    .venv-quantum/Scripts/python.exe tools/bench_quantum_selection.py qaoa [--max-qubits 24]
    .venv-quantum/Scripts/python.exe tools/bench_quantum_selection.py summary

Output (all under .tmp/phase3/, disposable and regenerable):
    instances.json               instance data (scores, covariance, sectors, K)
    classical.json               exact, greedy, local search and simulated annealing results
    qaoa/<instance>_s<seed>.json one QAOA chain (p = 1, 2, 3) per file; the run resumes
    summary.json, summary.md     aggregated tables

Simulator wall time is the time of a classical computer simulating a quantum circuit. It is
not the time a quantum computer would take, and it is reported only as a cost of this study.
"""

import argparse
import json
import math
import os
import random
import statistics
import sys
import time
from datetime import date, datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tools import qubo_portfolio as QP  # noqa: E402

OUT_DIR = os.path.join(ROOT, ".tmp", "phase3")
INSTANCES_PATH = os.path.join(OUT_DIR, "instances.json")
CLASSICAL_PATH = os.path.join(OUT_DIR, "classical.json")
QAOA_DIR = os.path.join(OUT_DIR, "qaoa")

# ---- pre-registered settings (PHASE3_PREREGISTRATION.md) ----
REBALANCE = date(2026, 6, 12)    # FY 2082-83 Q3 rebalance; signal session = last on or before
LAG = 60
COV_SESSIONS = 250               # daily returns before (and including) the signal session
SIZES = (8, 12, 16, 20, 24)
INSTANCES_PER_SIZE = 5
CAP = 3
K_FULL = 20
LAM_PRIMARY = 0.5
LAM_SENSITIVITY = (0.25, 0.75)
SA_READS, SA_SWEEPS, SA_SEED = 100, 1000, 7
LS_RESTARTS, LS_SEED = 100, 11
QAOA_DEPTHS = (1, 2, 3)
QAOA_SEEDS = (0, 1, 2)
QAOA_MAXITER = 100               # COBYLA iterations per depth
QAOA_RHOBEG = 0.2
QAOA_SHOTS = 1024
QAOA_MAX_QUBITS = 24


def inst_id(n, j):
    return "full" if n == "full" else f"n{n:02d}_i{j}"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ================================================================ instances

def build_universe():
    """Eligible companies on the signal session with frozen scores, plus a 250-session
    covariance matrix of adjusted daily returns ending at the signal session."""
    import numpy as np
    from tools import backtest_sector_leaders as BT

    BT.check_frozen()
    docs = BT.load_quarterly()
    prices = BT.Prices.load(set(docs))
    dividends = BT.load_dividends()
    signal, _ = BT.signal_and_entry(REBALANCE, prices)
    _, results, _, _ = BT.score_at(date.fromisoformat(signal), LAG, prices, docs, dividends)

    i_sig = prices.calendar.index(signal)
    window = prices.calendar[i_sig - COV_SESSIONS:i_sig + 1]          # 251 closes -> 250 returns
    dropped, syms = [], []
    for s in sorted(results):
        first_date, _ = prices.last_on_or_before(s, window[0])
        (dropped if first_date is None else syms).append(s)
    closes = np.array([[prices.last_on_or_before(s, d)[1] for d in window] for s in syms])  # forward-filled
    rets = closes[:, 1:] / closes[:, :-1] - 1.0
    cov = np.cov(rets, ddof=1)
    traded = [sum(1 for d in window if d in set(prices.series[s]["dates"])) for s in syms]
    return {
        "rebalance": REBALANCE.isoformat(), "signal": signal, "lag": LAG,
        "window": [window[0], window[-1]], "n_returns": len(window) - 1,
        "frozen_hashes": BT.FROZEN, "eligible": len(results),
        "dropped_no_history": dropped,
        "symbols": syms,
        "sectors": [results[s]["sector"] for s in syms],
        "scores": [results[s]["score"] for s in syms],
        "sessions_traded": traded,
        "cov": cov.tolist(),
    }


def draw_instances(universe):
    """INSTANCES_PER_SIZE uniform random subsets per size (seeded), plus the full universe."""
    n_all = len(universe["symbols"])
    out = []
    for n in SIZES:
        for j in range(INSTANCES_PER_SIZE):
            rng = random.Random(1000 * n + j)
            idx = sorted(rng.sample(range(n_all), n))
            out.append({"id": inst_id(n, j), "n": n, "k": n // 4, "idx": idx})
    out.append({"id": "full", "n": n_all, "k": K_FULL, "idx": list(range(n_all))})
    return out


def instance_of(universe, spec, lam=LAM_PRIMARY):
    idx = spec["idx"]
    cov = universe["cov"]
    return QP.make_instance(
        [universe["symbols"][i] for i in idx], [universe["sectors"][i] for i in idx],
        [universe["scores"][i] for i in idx], [[cov[i][j] for j in idx] for i in idx],
        spec["k"], cap=CAP, lam=lam)


def cmd_instances(_args):
    universe = build_universe()
    specs = draw_instances(universe)
    rows = []
    for spec in specs:
        inst = instance_of(universe, spec)
        spec.update(n_qubits=inst.n_qubits, n_slack=inst.n_slack,
                    binding_sectors=[s for s, _, _ in inst.slack],
                    sd_s=inst.sd_s, sd_r=inst.sd_r)
        rows.append(spec)
        print(f"{spec['id']:>9}  n={spec['n']:3d}  K={spec['k']:2d}  qubits={inst.n_qubits:3d}  "
              f"binding={spec['binding_sectors']}")
    _dump(INSTANCES_PATH, {"created": _now(), "universe": universe, "instances": rows})
    print(f"universe {len(universe['symbols'])} (eligible {universe['eligible']}, "
          f"dropped {len(universe['dropped_no_history'])} without 250-session history) -> {INSTANCES_PATH}")


def load_instances():
    doc = _load(INSTANCES_PATH)
    return doc["universe"], doc["instances"]


# ================================================================ classical solvers

class FastObj:
    """numpy objective helper: f(x) = a.x - x'Bx and swap deltas."""

    def __init__(self, inst):
        import numpy as np
        self.np = np
        self.inst = inst
        self.a = np.array(inst.a)
        self.b = np.array(inst.b)
        self.sec = np.array([sorted(set(inst.sectors)).index(s) for s in inst.sectors])
        self.n_sec = int(self.sec.max()) + 1

    def f(self, on):
        on = list(on)
        return float(self.a[on].sum() - self.b[self.np.ix_(on, on)].sum())

    def local_search(self, on):
        """Best-improvement 1-swap (remove one chosen, add one unchosen) within the sector
        cap, until no swap improves f. Returns (chosen set, swaps made)."""
        np = self.np
        on = set(on)
        cap = self.inst.cap
        swaps = 0
        while True:
            x = np.zeros(len(self.a))
            x[list(on)] = 1.0
            bx = self.b @ x                                  # (Bx)_i
            counts = np.bincount(self.sec[list(on)], minlength=self.n_sec)
            # gain of adding j: a_j - B_jj - 2 (Bx)_j ; of removing i: -(a_i - 2 (Bx)_i + B_ii)
            add_gain = self.a - np.diag(self.b) - 2 * bx
            rem_gain = -(self.a - 2 * bx + np.diag(self.b))
            best, best_gain = None, 1e-12
            outs = [j for j in range(len(self.a)) if j not in on]
            for i in on:
                for j in outs:
                    if self.sec[j] != self.sec[i] and counts[self.sec[j]] >= cap:
                        continue
                    g = rem_gain[i] + add_gain[j] + 2 * self.b[i, j]
                    if g > best_gain:
                        best, best_gain = (i, j), g
            if best is None:
                return on, swaps
            on.remove(best[0])
            on.add(best[1])
            swaps += 1


def random_feasible(inst, rng):
    """Uniform random order, take a stock whenever its sector still has room."""
    order = list(range(inst.n))
    rng.shuffle(order)
    on, counts = [], {}
    for i in order:
        if counts.get(inst.sectors[i], 0) < inst.cap:
            on.append(i)
            counts[inst.sectors[i]] = counts.get(inst.sectors[i], 0) + 1
            if len(on) == inst.k:
                return on
    raise ValueError("no feasible selection")


def run_exact(inst):
    t = time.perf_counter()
    res = QP.brute_force(inst)
    return {"best_f": res["best_f"], "worst_f": res["worst_f"], "n_feasible": res["n_feasible"],
            "n_optimal": res["n_optimal"],
            "best": [inst.symbols[i] for i, v in enumerate(res["best_x"]) if v],
            "wall_s": time.perf_counter() - t}


def run_greedy(inst, fo):
    t = time.perf_counter()
    x = QP.greedy(inst)
    on = [i for i, v in enumerate(x) if v]
    t_g = time.perf_counter() - t
    ls_on, swaps = fo.local_search(on)
    t_ls = time.perf_counter() - t
    return {"greedy": {"f": fo.f(on), "chosen": sorted(on), "wall_s": t_g},
            "greedy_ls": {"f": fo.f(ls_on), "chosen": sorted(ls_on), "swaps": swaps, "wall_s": t_ls}}


def run_restart_ls(inst, fo):
    rng = random.Random(LS_SEED)
    fs, chosen = [], []
    t = time.perf_counter()
    for _ in range(LS_RESTARTS):
        on, _ = fo.local_search(random_feasible(inst, rng))
        fs.append(fo.f(on))
        chosen.append(sorted(on))
    wall = time.perf_counter() - t
    best = max(range(len(fs)), key=fs.__getitem__)
    return {"f_runs": fs, "best_f": fs[best], "best_chosen": chosen[best], "wall_s": wall,
            "restarts": LS_RESTARTS}


def run_sa(inst, qubo):
    import dimod
    from dwave.samplers import SimulatedAnnealingSampler
    bqm = dimod.BinaryQuadraticModel.from_qubo({k: v for k, v in qubo.q.items()}, offset=qubo.offset)
    t = time.perf_counter()
    ss = SimulatedAnnealingSampler().sample(bqm, num_reads=SA_READS, num_sweeps=SA_SWEEPS, seed=SA_SEED)
    wall = time.perf_counter() - t
    fs, feas, energies = [], [], []
    for rec in ss.data(["sample", "energy"], sorted_by=None):
        z = [rec.sample[v] for v in range(qubo.n_vars)]
        x, _ = QP.split(inst, z)
        ok = QP.is_feasible(inst, x)
        feas.append(ok)
        fs.append(QP.objective(inst, x) if ok else None)
        energies.append(rec.energy)
    return {"f_runs": fs, "feasible_runs": feas, "energy_runs": energies, "wall_s": wall,
            "reads": SA_READS, "sweeps": SA_SWEEPS, "n_vars": qubo.n_vars, "penalty": qubo.p}


def relaxation_bound(inst):
    """Continuous relaxation (0 <= x <= 1, sum x = K, sector sums <= cap): a convex QP when the
    covariance is PSD. Its optimum is an upper bound on the best achievable f."""
    import numpy as np
    from scipy.optimize import minimize
    a, b = np.array(inst.a), np.array(inst.b)
    eig_min = float(np.linalg.eigvalsh(b).min())
    cons = [{"type": "eq", "fun": lambda x: x.sum() - inst.k, "jac": lambda x: np.ones_like(x)}]
    for s in sorted(set(inst.sectors)):
        m = np.array([1.0 if t == s else 0.0 for t in inst.sectors])
        cons.append({"type": "ineq", "fun": lambda x, m=m: inst.cap - m @ x, "jac": lambda x, m=m: -m})
    x0 = np.full(inst.n, inst.k / inst.n)
    res = minimize(lambda x: x @ b @ x - a @ x, x0, jac=lambda x: 2 * b @ x - a, method="SLSQP",
                   bounds=[(0, 1)] * inst.n, constraints=cons, options={"maxiter": 1000, "ftol": 1e-12})
    return {"upper_bound_f": float(-res.fun), "success": bool(res.success), "min_eig_B": eig_min,
            "message": str(res.message)}


def solve_classical(inst, exact=True):
    fo = FastObj(inst)
    qubo = QP.build_qubo(inst)
    out = {"n": inst.n, "k": inst.k, "lam": inst.lam, "n_qubits": inst.n_qubits, "penalty": qubo.p}
    if exact:
        out["exact"] = run_exact(inst)
    out.update(run_greedy(inst, fo))
    out["restart_ls"] = run_restart_ls(inst, fo)
    out["sa"] = run_sa(inst, qubo)
    if not exact:
        out["relaxation"] = relaxation_bound(inst)
    return out


def cmd_classical(_args):
    universe, specs = load_instances()
    results = {}
    for lam in (LAM_PRIMARY,) + LAM_SENSITIVITY:
        for spec in specs:
            inst = instance_of(universe, spec, lam)
            key = f"{spec['id']}@{lam}"
            t = time.perf_counter()
            results[key] = dict(solve_classical(inst, exact=spec["id"] != "full"), id=spec["id"])
            print(f"{key:>14}  {time.perf_counter() - t:7.1f}s", flush=True)
    _dump(CLASSICAL_PATH, {"created": _now(), "settings": {
        "sa_reads": SA_READS, "sa_sweeps": SA_SWEEPS, "sa_seed": SA_SEED,
        "ls_restarts": LS_RESTARTS, "ls_seed": LS_SEED}, "results": results})
    print(f"-> {CLASSICAL_PATH}")


EXPLORE_SA_SWEEPS = (1000, 10000)
EXPLORE_SA_PENALTY = (1.0, 0.25)     # multiples of the pre-registered P


def cmd_explore_sa(_args):
    """EXPLORATORY, added after the classical results were seen (deviation log, 2026-11-08):
    is simulated annealing's low hit rate caused by the sweep budget or by the penalty size?
    lambda = 0.5, instances n >= 16, same reads and seed. Results do not replace the
    pre-registered ones."""
    import dimod
    from dwave.samplers import SimulatedAnnealingSampler
    universe, specs = load_instances()
    cl = _load(CLASSICAL_PATH)["results"]
    rows = []
    for spec in specs:
        if spec["id"] != "full" and spec["n"] < 16:
            continue
        inst = instance_of(universe, spec)
        r = cl[f"{spec['id']}@{LAM_PRIMARY}"]
        target = r["exact"]["best_f"] if "exact" in r else max(
            [r["greedy_ls"]["f"], r["restart_ls"]["best_f"]] + [x for x in r["sa"]["f_runs"] if x is not None])
        p0 = QP.penalty_weight(inst)
        for mult in EXPLORE_SA_PENALTY:
            qubo = QP.build_qubo(inst, p=p0 * mult)
            bqm = dimod.BinaryQuadraticModel.from_qubo(dict(qubo.q), offset=qubo.offset)
            for sweeps in EXPLORE_SA_SWEEPS:
                t = time.perf_counter()
                ss = SimulatedAnnealingSampler().sample(bqm, num_reads=SA_READS, num_sweeps=sweeps, seed=SA_SEED)
                wall = time.perf_counter() - t
                fs = []
                for rec in ss.data(["sample"], sorted_by=None):
                    x, _ = QP.split(inst, [rec.sample[v] for v in range(qubo.n_vars)])
                    fs.append(QP.objective(inst, x) if QP.is_feasible(inst, x) else None)
                row = {"id": spec["id"], "n_qubits": inst.n_qubits, "penalty_mult": mult, "sweeps": sweeps,
                       "p_valid": _mean([f is not None for f in fs]),
                       "p_hit": _mean([_hit(f, target) for f in fs]),
                       "best_f": max([f for f in fs if f is not None], default=None), "target_f": target,
                       "wall_s_per_read": wall / SA_READS}
                rows.append(row)
                print(f"{spec['id']:>7} P x{mult:<4} sweeps {sweeps:5d}  P(valid)={row['p_valid']:.2f} "
                      f"P(hit)={row['p_hit']:.2f}  {row['wall_s_per_read'] * 1000:.2f} ms/read", flush=True)
    _dump(os.path.join(OUT_DIR, "explore_sa.json"), {"created": _now(), "exploratory": True, "rows": rows})


# ================================================================ QAOA

def energy_vector(n_vars, q, offset):
    """E(z) for every bitstring z (index bit i = variable i = qubit i, Qiskit order)."""
    import numpy as np
    e = np.array([offset], dtype=np.float64)
    for k in range(n_vars):
        lin = np.zeros(1)
        for j in range(k):
            c = q.get((j, k), 0.0)
            lin = np.concatenate([lin, lin + c])
        e = np.concatenate([e, e + q.get((k, k), 0.0) + lin])
    return e


def x_tables(inst):
    """Over all 2^n stock bitstrings: feasibility and normalised approximation ratio inputs."""
    import numpy as np
    n = inst.n
    obj_q = {}
    for i in range(n):
        obj_q[(i, i)] = inst.b[i][i] - inst.a[i]
        for j in range(i + 1, n):
            obj_q[(i, j)] = 2 * inst.b[i][j]
    f = -energy_vector(n, obj_q, 0.0)                          # objective of every x
    idx = np.arange(2 ** n, dtype=np.int64)
    pop = np.zeros(2 ** n, dtype=np.int8)
    for i in range(n):
        pop += ((idx >> i) & 1).astype(np.int8)
    feas = pop == inst.k
    for s in set(inst.sectors):
        cnt = np.zeros(2 ** n, dtype=np.int8)
        for i, t in enumerate(inst.sectors):
            if t == s:
                cnt += ((idx >> i) & 1).astype(np.int8)
        feas &= cnt <= inst.cap
    return f, feas


def qaoa_circuit(qubo, norm, p, measure=False):
    """Standard QAOA: |+>^n, then p x (cost layer e^{-i g H_C}, mixer e^{-i b sum X}).
    measure=False saves the statevector (simulator); True measures every qubit (hardware)."""
    from qiskit import QuantumCircuit
    from qiskit.circuit import ParameterVector
    h, jj, _ = qubo.ising()
    g = ParameterVector("g", p)
    b = ParameterVector("b", p)
    qc = QuantumCircuit(qubo.n_vars)
    qc.h(range(qubo.n_vars))
    for l in range(p):
        for (i, j), c in sorted(jj.items()):
            qc.rzz(2 * g[l] * c / norm, i, j)
        for i, c in enumerate(h):
            if c:
                qc.rz(2 * g[l] * c / norm, i)
        qc.rx(2 * b[l], range(qubo.n_vars))
    if measure:
        qc.measure_all()
    else:
        qc.save_statevector()
    return qc, g, b


class AerQaoa:
    def __init__(self, qubo, energies, p):
        from qiskit_aer import AerSimulator
        import numpy as np
        self.np = np
        self.mu, self.sd = float(energies.mean()), float(energies.std())
        self.e_norm = (energies - self.mu) / self.sd
        self.qc, self.g, self.b = qaoa_circuit(qubo, self.sd, p)
        self.sim = AerSimulator(method="statevector")
        self.nfev = 0

    def state(self, params):
        p = len(self.g)
        bound = self.qc.assign_parameters(dict(zip(list(self.g) + list(self.b), params)))
        sv = self.sim.run(bound, shots=1).result().get_statevector()
        self.nfev += 1
        return self.np.asarray(sv)

    def expectation(self, params):
        psi = self.state(params)
        return float((self.np.abs(psi) ** 2) @ self.e_norm)


def interp(params, p):
    """INTERP initialisation (Zhou et al. 2020): depth p -> p + 1 by linear interpolation."""
    g, b = list(params[:p]), list(params[p:])

    def up(v):
        v = [0.0] + v + [0.0]
        return [((i - 1) / p) * v[i - 1] + ((p - i + 1) / p) * v[i] for i in range(1, p + 2)]
    return up(g) + up(b)


def qaoa_metrics(probs, inst, f, feas, best_f, worst_f, n_slack, shots_rng):
    import numpy as np
    px = probs.reshape(2 ** n_slack, 2 ** inst.n).sum(axis=0)       # marginal over slack bits
    ar = np.where(feas, (f - worst_f) / (best_f - worst_f) if best_f != worst_f else 1.0, 0.0)
    opt = feas & (np.abs(f - best_f) <= 1e-9)
    shots = shots_rng.choice(len(px), size=QAOA_SHOTS, p=px / px.sum())
    return {"p_feasible": float(px[feas].sum()), "p_optimal": float(px[opt].sum()),
            "expected_ar": float(px @ ar), "best_shot_ar": float(ar[shots].max()),
            "shots_feasible": int(feas[shots].sum()), "shots_optimal": int(opt[shots].sum())}


def run_qaoa_chain(inst, qubo, energies, f, feas, best_f, worst_f, seed):
    import numpy as np
    from scipy.optimize import minimize
    rng = np.random.default_rng(seed)
    params = list(np.concatenate([rng.uniform(0, 1.0, 1), rng.uniform(0, np.pi / 2, 1)]))
    rows = []
    for p in QAOA_DEPTHS:
        if p > 1:
            params = interp(params, p - 1)
        sim = AerQaoa(qubo, energies, p)
        t = time.perf_counter()
        res = minimize(sim.expectation, np.array(params), method="COBYLA",
                       options={"maxiter": QAOA_MAXITER, "rhobeg": QAOA_RHOBEG})
        wall = time.perf_counter() - t
        params = list(map(float, res.x))
        psi = sim.state(params)
        probs = np.abs(psi) ** 2
        m = qaoa_metrics(probs, inst, f, feas, best_f, worst_f, inst.n_slack,
                         np.random.default_rng(10_000 + 100 * seed + p))
        rows.append(dict(p=p, nfev=sim.nfev - 1, wall_s=wall, expectation_norm=float(res.fun),
                         params=params, **m))
        print(f"    p={p} nfev={sim.nfev - 1:3d} {wall:7.1f}s  P(feas)={m['p_feasible']:.3f} "
              f"P(opt)={m['p_optimal']:.4f} E[AR]={m['expected_ar']:.3f} best-shot AR={m['best_shot_ar']:.3f}",
              flush=True)
    return rows


def cmd_qaoa(args):
    import numpy as np
    universe, specs = load_instances()
    os.makedirs(QAOA_DIR, exist_ok=True)
    for spec in specs:
        if spec["id"] == "full" or spec["n_qubits"] > args.max_qubits:
            continue
        if args.only and spec["id"] not in args.only:
            continue
        inst = instance_of(universe, spec)
        qubo = QP.build_qubo(inst)
        todo = [s for s in QAOA_SEEDS if not os.path.exists(os.path.join(QAOA_DIR, f"{spec['id']}_s{s}.json"))]
        if not todo:
            continue
        print(f"{spec['id']}: {inst.n_qubits} qubits", flush=True)
        energies = energy_vector(qubo.n_vars, qubo.q, qubo.offset)
        f, feas = x_tables(inst)
        best_f, worst_f = float(f[feas].max()), float(f[feas].min())
        z_min = int(np.argmin(energies))
        x_min = [(z_min >> i) & 1 for i in range(inst.n)]
        ground_ok = QP.is_feasible(inst, x_min) and abs(QP.objective(inst, x_min) - best_f) < 1e-9
        if not ground_ok:
            raise SystemExit(f"{spec['id']}: QUBO ground state is not the feasible optimum")
        n_opt = int((feas & (np.abs(f - best_f) <= 1e-9)).sum())
        for seed in todo:
            print(f"  seed {seed}", flush=True)
            rows = run_qaoa_chain(inst, qubo, energies, f, feas, best_f, worst_f, seed)
            _dump(os.path.join(QAOA_DIR, f"{spec['id']}_s{seed}.json"), {
                "id": spec["id"], "seed": seed, "n": inst.n, "k": inst.k, "n_qubits": inst.n_qubits,
                "penalty": qubo.p, "ground_state_feasible_optimum": ground_ok,
                "best_f": best_f, "worst_f": worst_f,
                "random_p_feasible": float(feas.sum()) / 2 ** inst.n,
                "random_p_optimal": n_opt / 2 ** inst.n,
                "energy_mean": float(energies.mean()), "energy_sd": float(energies.std()),
                "maxiter": QAOA_MAXITER, "rhobeg": QAOA_RHOBEG, "created": _now(), "depths": rows})
        del energies, f, feas


# ================================================================ summary

def _mean(xs):
    xs = [x for x in xs if x is not None]
    return statistics.fmean(xs) if xs else None


def _median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def _ar(fv, best, worst):
    if fv is None:
        return 0.0
    return 1.0 if best == worst else (fv - worst) / (best - worst)


def _hit(fv, best):
    return fv is not None and abs(fv - best) <= 1e-9


def r99(p):
    """Attempts needed to see the optimum at least once with 99% confidence."""
    if p is None or p <= 0:
        return math.inf
    if p >= 1:
        return 1.0
    return math.log(0.01) / math.log(1 - p)


def summarize():
    universe, specs = load_instances()
    cl = _load(CLASSICAL_PATH)["results"]
    qaoa = {}
    if os.path.isdir(QAOA_DIR):
        for name in sorted(os.listdir(QAOA_DIR)):
            if name.endswith(".json"):
                d = _load(os.path.join(QAOA_DIR, name))
                qaoa.setdefault(d["id"], []).append(d)

    per_instance = []
    for lam in (LAM_PRIMARY,) + LAM_SENSITIVITY:
        for spec in specs:
            r = cl[f"{spec['id']}@{lam}"]
            if spec["id"] == "full":
                cands = [r["greedy"]["f"], r["greedy_ls"]["f"], r["restart_ls"]["best_f"]] + \
                        [x for x in r["sa"]["f_runs"] if x is not None]
                best, worst, proven = max(cands), None, False
            else:
                best, worst, proven = r["exact"]["best_f"], r["exact"]["worst_f"], True
            row = {"id": spec["id"], "n": spec["n"], "k": spec["k"], "lam": lam,
                   "n_qubits": spec["n_qubits"], "best_f": best, "optimum_proven": proven}
            if proven:
                row["exact_wall_s"] = r["exact"]["wall_s"]
                row["n_feasible"] = r["exact"]["n_feasible"]
                row["greedy_ar"] = _ar(r["greedy"]["f"], best, worst)
                row["greedy_hit"] = _hit(r["greedy"]["f"], best)
                row["greedy_ls_ar"] = _ar(r["greedy_ls"]["f"], best, worst)
                row["greedy_ls_hit"] = _hit(r["greedy_ls"]["f"], best)
                row["ls_p_hit"] = _mean([_hit(x, best) for x in r["restart_ls"]["f_runs"]])
                row["ls_mean_ar"] = _mean([_ar(x, best, worst) for x in r["restart_ls"]["f_runs"]])
                row["sa_p_feasible"] = _mean(r["sa"]["feasible_runs"])
                row["sa_p_hit"] = _mean([_hit(x, best) for x in r["sa"]["f_runs"]])
                row["sa_mean_ar"] = _mean([_ar(x, best, worst) for x in r["sa"]["f_runs"]])
                row["sa_best_hit"] = any(_hit(x, best) for x in r["sa"]["f_runs"])
                row["ls_r99"] = r99(row["ls_p_hit"])
                row["sa_r99"] = r99(row["sa_p_hit"])
            else:
                rel = r["relaxation"]
                row["relaxation_upper_bound"] = rel["upper_bound_f"]
                row["gap_to_bound"] = rel["upper_bound_f"] - best
                for name, fv in (("greedy", r["greedy"]["f"]), ("greedy_ls", r["greedy_ls"]["f"]),
                                 ("ls_best", r["restart_ls"]["best_f"])):
                    row[f"{name}_f"] = fv
                sa_f = [x for x in r["sa"]["f_runs"] if x is not None]
                row["sa_best_f"] = max(sa_f) if sa_f else None
                row["sa_p_feasible"] = _mean(r["sa"]["feasible_runs"])
                row["ls_p_best"] = _mean([_hit(x, best) for x in r["restart_ls"]["f_runs"]])
                row["sa_p_best"] = _mean([_hit(x, best) for x in r["sa"]["f_runs"]])
            row["greedy_ls_wall_s"] = r["greedy_ls"]["wall_s"]
            row["ls_wall_s_per_restart"] = r["restart_ls"]["wall_s"] / r["restart_ls"]["restarts"]
            row["sa_wall_s_per_read"] = r["sa"]["wall_s"] / r["sa"]["reads"]
            if lam == LAM_PRIMARY and spec["id"] in qaoa:
                chains = qaoa[spec["id"]]
                row["random_p_feasible"] = chains[0]["random_p_feasible"]
                row["random_p_optimal"] = chains[0]["random_p_optimal"]
                row["random_r99"] = r99(row["random_p_optimal"])
                for p in QAOA_DEPTHS:
                    ds = [d for c in chains for d in c["depths"] if d["p"] == p]
                    if not ds:
                        continue
                    row[f"qaoa_p{p}"] = {
                        "chains": len(ds),
                        "p_feasible": _mean([d["p_feasible"] for d in ds]),
                        "p_optimal": _mean([d["p_optimal"] for d in ds]),
                        "expected_ar": _mean([d["expected_ar"] for d in ds]),
                        "best_shot_ar": _mean([d["best_shot_ar"] for d in ds]),
                        "best_shot_hit_share": _mean([1.0 if d["shots_optimal"] > 0 else 0.0 for d in ds]),
                        "r99_shots": r99(_mean([d["p_optimal"] for d in ds])),
                        "nfev": _mean([d["nfev"] for d in ds]),
                        "wall_s": _mean([d["wall_s"] for d in ds]),
                    }
            per_instance.append(row)
    return per_instance


def by_size(rows, lam, keys):
    out = {}
    for n in SIZES:
        rs = [r for r in rows if r["n"] == n and r["lam"] == lam]
        out[n] = {k: (_median if k.endswith("r99") else _mean)([r.get(k) for r in rs]) for k in keys}
        out[n]["instances"] = len(rs)
        out[n]["n_qubits"] = [r["n_qubits"] for r in rs]
    return out


def _fmt(v, nd=3):
    if v is None:
        return "-"
    if isinstance(v, float):
        if v != 0 and abs(v) < 10 ** -nd:
            return f"{v:.1e}"
        return f"{v:.{nd}f}"
    return str(v)


def cmd_summary(_args):
    rows = summarize()
    md = ["# Phase 3 summary (generated by tools/bench_quantum_selection.py summary)", ""]
    keys = ["greedy_hit", "greedy_ls_hit", "ls_p_hit", "ls_r99", "sa_p_feasible", "sa_p_hit", "sa_r99",
            "sa_mean_ar", "exact_wall_s", "ls_wall_s_per_restart", "sa_wall_s_per_read"]
    for lam in (LAM_PRIMARY,) + LAM_SENSITIVITY:
        md += [f"## Classical, lambda = {lam} (mean over instances)", "",
               "| n | K | qubits | greedy hit | greedy+LS hit | LS P(hit)/restart | LS R99 (median) | "
               "SA P(valid)/read | SA P(hit)/read | SA R99 (median) | SA mean AR | exact s | LS s/restart | SA s/read |",
               "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for n, v in by_size(rows, lam, keys).items():
            md.append(f"| {n} | {n // 4} | {min(v['n_qubits'])}-{max(v['n_qubits'])} | "
                      + " | ".join(_fmt(v[k], 3 if 'wall' not in k else 4) for k in keys) + " |")
        md.append("")
    md += ["## QAOA (Aer statevector simulator), lambda = 0.5, per instance (mean over seed chains)", "",
           "| instance | qubits | p | chains | P(valid) | random P(valid) | P(optimal) | random P(optimal) | "
           "R99 shots | random R99 | E[AR] | best-of-1024 AR | optimum in 1024 shots | circuit evals | sim wall s |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["lam"] != LAM_PRIMARY:
            continue
        for p in QAOA_DEPTHS:
            q = r.get(f"qaoa_p{p}")
            if q:
                md.append(f"| {r['id']} | {r['n_qubits']} | {p} | {q['chains']} | {_fmt(q['p_feasible'])} | "
                          f"{_fmt(r['random_p_feasible'])} | {_fmt(q['p_optimal'], 4)} | {_fmt(r['random_p_optimal'], 4)} | "
                          f"{_fmt(q['r99_shots'], 0)} | {_fmt(r['random_r99'], 0)} | "
                          f"{_fmt(q['expected_ar'])} | {_fmt(q['best_shot_ar'])} | {_fmt(q['best_shot_hit_share'], 2)} | "
                          f"{_fmt(q['nfev'], 0)} | {_fmt(q['wall_s'], 1)} |")
    md += ["", "## Full universe (classical only; best found, see bound)", "",
           "| lambda | n | K | qubits | best found f | relaxation bound f | gap | greedy f | greedy+LS f | "
           "LS best f | SA best f | SA P(feasible) | LS P(best)/restart | SA P(best)/read |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["id"] == "full":
            md.append(f"| {r['lam']} | {r['n']} | {r['k']} | {r['n_qubits']} | {_fmt(r['best_f'], 4)} | "
                      f"{_fmt(r['relaxation_upper_bound'], 4)} | {_fmt(r['gap_to_bound'], 4)} | "
                      f"{_fmt(r['greedy_f'], 4)} | {_fmt(r['greedy_ls_f'], 4)} | {_fmt(r['ls_best_f'], 4)} | "
                      f"{_fmt(r['sa_best_f'], 4)} | {_fmt(r['sa_p_feasible'])} | {_fmt(r['ls_p_best'])} | "
                      f"{_fmt(r['sa_p_best'])} |")
    _dump(os.path.join(OUT_DIR, "summary.json"), {"created": _now(), "rows": rows})
    with open(os.path.join(OUT_DIR, "summary.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("instances")
    sub.add_parser("classical")
    q = sub.add_parser("qaoa")
    q.add_argument("--max-qubits", type=int, default=QAOA_MAX_QUBITS)
    q.add_argument("--only", nargs="*", help="instance ids to run (default: all within the qubit limit)")
    sub.add_parser("summary")
    sub.add_parser("explore-sa", help="exploratory, not pre-registered: SA sweeps and penalty size")
    args = ap.parse_args()
    {"instances": cmd_instances, "classical": cmd_classical, "qaoa": cmd_qaoa, "summary": cmd_summary,
     "explore-sa": cmd_explore_sa}[args.cmd](args)


if __name__ == "__main__":
    main()
