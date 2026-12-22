"""Tests for tools/qubo_portfolio.py (Phase 3 problem builder).

Pure standard library, so they run in the app's .venv and in .venv-quantum. They only build
synthetic instances in memory: nothing here reads or writes db/."""

import itertools
import os
import random
import sys

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools import qubo_portfolio as QP


def _random_instance(n, k, sectors, cap=3, lam=0.5, seed=0):
    rng = random.Random(seed)
    m = n + 3
    f = [[rng.gauss(0, 1) for _ in range(m)] for _ in range(n)]
    cov = [[sum(f[i][t] * f[j][t] for t in range(m)) / m for j in range(n)] for i in range(n)]  # PSD
    scores = [rng.uniform(20, 80) for _ in range(n)]
    return QP.make_instance([f"S{i}" for i in range(n)], sectors, scores, cov, k, cap=cap, lam=lam)


def _all_bits(q):
    return itertools.product((0, 1), repeat=q)


# Instances where the sector constraints can bind, so slack bits are present.
CASES = [
    # n, k, cap, sectors
    (8, 4, 2, ["A"] * 5 + ["B"] * 3),
    (9, 4, 3, ["A"] * 6 + ["B"] * 2 + ["C"]),
    (8, 2, 3, ["A"] * 4 + ["B"] * 4),            # k <= cap: no slack needed
]


def test_slack_weights_sum_to_cap():
    assert QP.slack_weights(1) == [1]
    assert QP.slack_weights(2) == [1, 1]
    assert QP.slack_weights(3) == [1, 2]
    assert QP.slack_weights(4) == [1, 2, 1]
    assert QP.slack_weights(7) == [1, 2, 4]


def test_slack_only_for_binding_sectors():
    inst = _random_instance(9, 4, ["A"] * 6 + ["B"] * 2 + ["C"], cap=3)
    assert [s for s, _, _ in inst.slack] == ["A"]
    assert inst.n_qubits == 9 + 2
    assert _random_instance(8, 2, ["A"] * 4 + ["B"] * 4, cap=3).n_slack == 0


@pytest.mark.parametrize("n,k,cap,sectors", CASES)
def test_qubo_energy_equals_objective_plus_penalty(n, k, cap, sectors):
    inst = _random_instance(n, k, sectors, cap=cap, seed=n * 7 + k)
    qubo = QP.build_qubo(inst)
    seen_feasible = seen_infeasible = 0
    for z in _all_bits(inst.n_qubits):
        x, y = QP.split(inst, z)
        expected = QP.obj_energy(inst, x) + qubo.p * QP.penalty(inst, x, y)
        assert qubo.energy(z) == pytest.approx(expected, abs=1e-9)
        if QP.is_feasible(inst, x) and QP.penalty(inst, x, y) == 0:
            seen_feasible += 1
            assert qubo.energy(z) == pytest.approx(QP.obj_energy(inst, x), abs=1e-9)
        else:
            seen_infeasible += 1
    assert seen_feasible > 0 and seen_infeasible > 0


@pytest.mark.parametrize("n,k,cap,sectors", CASES)
def test_penalty_zero_iff_feasible_with_best_slack(n, k, cap, sectors):
    inst = _random_instance(n, k, sectors, cap=cap)
    for x in _all_bits(n):
        pen = QP.penalty(inst, x, QP.best_slack(inst, x))
        assert (pen == 0) == QP.is_feasible(inst, x)
        # no slack setting rescues an infeasible x
        if not QP.is_feasible(inst, x):
            assert all(QP.penalty(inst, x, y) >= 1 for y in _all_bits(inst.n_slack))


@pytest.mark.parametrize("n,k,cap,sectors", CASES)
def test_brute_force_qubo_minimum_is_feasible_and_optimal(n, k, cap, sectors):
    inst = _random_instance(n, k, sectors, cap=cap, seed=3)
    qubo = QP.build_qubo(inst)
    z_min = min(_all_bits(inst.n_qubits), key=qubo.energy)
    x, y = QP.split(inst, z_min)
    assert QP.is_feasible(inst, x)
    assert QP.penalty(inst, x, y) == 0
    exact = QP.brute_force(inst)
    assert QP.objective(inst, x) == pytest.approx(exact["best_f"], abs=1e-9)
    assert qubo.energy(z_min) == pytest.approx(-exact["best_f"], abs=1e-9)


def test_penalty_weight_is_needed():
    """With P = 0 the unconstrained minimum is not a valid portfolio (picks too many stocks)."""
    inst = _random_instance(8, 2, ["A"] * 4 + ["B"] * 4, lam=0.9, seed=5)
    qubo = QP.build_qubo(inst, p=0.0)
    z_min = min(_all_bits(inst.n_qubits), key=qubo.energy)
    assert not QP.is_feasible(inst, QP.split(inst, z_min)[0])
    assert QP.penalty_weight(inst) > 0


def test_lower_bound_is_valid():
    inst = _random_instance(9, 4, ["A"] * 6 + ["B"] * 2 + ["C"], seed=11)
    lb = QP.objective_lower_bound(inst)
    assert all(QP.obj_energy(inst, x) >= lb - 1e-12 for x in _all_bits(inst.n))


def test_ising_form_matches_qubo():
    inst = _random_instance(9, 4, ["A"] * 6 + ["B"] * 2 + ["C"], seed=2)
    qubo = QP.build_qubo(inst)
    h, jj, const = qubo.ising()
    rng = random.Random(0)
    for _ in range(200):
        z = [rng.randint(0, 1) for _ in range(inst.n_qubits)]
        s = [1 - 2 * v for v in z]
        e = const + sum(h[i] * s[i] for i in range(len(s))) + sum(c * s[i] * s[j] for (i, j), c in jj.items())
        assert e == pytest.approx(qubo.energy(z), abs=1e-9)


def test_greedy_is_feasible_and_ratio_bounds():
    for seed in range(5):
        inst = _random_instance(10, 5, ["A"] * 5 + ["B"] * 3 + ["C"] * 2, seed=seed)
        x = QP.greedy(inst)
        assert QP.is_feasible(inst, x)
        exact = QP.brute_force(inst)
        assert QP.objective(inst, x) <= exact["best_f"] + 1e-12
        assert QP.approx_ratio(inst, exact["best_x"], exact["best_f"], exact["worst_f"]) == pytest.approx(1.0)
        assert 0.0 <= QP.approx_ratio(inst, x, exact["best_f"], exact["worst_f"]) <= 1.0 + 1e-12
        assert QP.approx_ratio(inst, [1] * 10, exact["best_f"], exact["worst_f"]) == 0.0


def _toy(lam, cap, variances=(1.0, 1.0, 1.0, 1.0)):
    """4 stocks: A = {0, 1}, B = {2, 3}; uncorrelated; scale fixed at 1 so f is hand-checkable."""
    cov = [[variances[i] if i == j else 0.0 for j in range(4)] for i in range(4)]
    return QP.make_instance(["W", "X", "Y", "Z"], ["A", "A", "B", "B"], [10.0, 9.0, 8.0, 1.0], cov,
                            k=2, cap=cap, lam=lam, sd_s=1.0, sd_r=1.0)


def test_toy_known_answers():
    # Equal risk everywhere: the best two scores win (W, X) ...
    assert QP.brute_force(_toy(0.5, cap=2))["best_x"] == [1, 1, 0, 0]
    # ... unless at most one per sector is allowed: best of each sector (W, Y).
    toy = _toy(0.5, cap=1)
    res = QP.brute_force(toy)
    assert res["best_x"] == [1, 0, 1, 0]
    # f = lam * (10 + 8) / K - (1 - lam) * (1 + 1) / K^2 = 0.5 * 9 - 0.5 * 0.5 = 4.25
    assert res["best_f"] == pytest.approx(4.25)
    assert res["n_feasible"] == 4
    # Pure risk minimisation (lam = 0) picks the two low-variance stocks, one per sector (X, Y).
    assert QP.brute_force(_toy(0.0, cap=1, variances=(4.0, 1.0, 1.0, 4.0)))["best_x"] == [0, 1, 1, 0]
    # The QUBO agrees: 2 sectors x 1 slack bit each = 6 qubits.
    assert toy.n_qubits == 6
    qubo = QP.build_qubo(toy)
    z_min = min(_all_bits(6), key=qubo.energy)
    assert QP.split(toy, z_min)[0] == [1, 0, 1, 0]


def test_make_instance_rejects_bad_input():
    with pytest.raises(ValueError):
        QP.make_instance(["a", "b"], ["A", "A"], [1.0, 2.0], [[1.0, 0.0], [0.0, 1.0]], k=2)
    with pytest.raises(ValueError):
        QP.make_instance(["a", "b"], ["A"], [1.0, 2.0], [[1.0, 0.0], [0.0, 1.0]], k=1)
    with pytest.raises(ValueError):
        QP.greedy(QP.make_instance(["a", "b", "c"], ["A"] * 3, [1.0, 2.0, 3.0],
                                   [[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]], k=2, cap=1,
                                   sd_s=1.0, sd_r=1.0))


def test_scale_is_deterministic():
    a = _random_instance(10, 3, ["A"] * 10, seed=4)
    b = _random_instance(10, 3, ["A"] * 10, seed=4)
    assert (a.sd_s, a.sd_r) == (b.sd_s, b.sd_r)
