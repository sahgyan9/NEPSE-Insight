"""Tests for tools/bench_quantum_selection.py (Phase 3 benchmark).

Need numpy, scipy and qiskit-aer, so they run in .venv-quantum and are skipped in the app's
.venv. They use synthetic in-memory instances only: nothing here reads or writes db/."""

import itertools
import os
import random
import sys

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("qiskit_aer")

from tools import bench_quantum_selection as BQ  # noqa: E402
from tools import qubo_portfolio as QP  # noqa: E402


def _inst(n=7, k=4, sectors=None, cap=3, seed=0):
    rng = random.Random(seed)
    m = n + 4
    f = [[rng.gauss(0, 1) for _ in range(m)] for _ in range(n)]
    cov = [[sum(f[i][t] * f[j][t] for t in range(m)) / m for j in range(n)] for i in range(n)]
    sectors = sectors or (["A"] * 5 + ["B"] * (n - 5))
    return QP.make_instance([f"S{i}" for i in range(n)], sectors, [rng.uniform(20, 80) for _ in range(n)],
                            cov, k, cap=cap)


def test_energy_vector_matches_qubo_energy():
    inst = _inst()
    qubo = QP.build_qubo(inst)
    e = BQ.energy_vector(qubo.n_vars, qubo.q, qubo.offset)
    assert len(e) == 2 ** qubo.n_vars
    for idx in range(len(e)):
        z = [(idx >> i) & 1 for i in range(qubo.n_vars)]
        assert e[idx] == pytest.approx(qubo.energy(z), abs=1e-9)


def test_x_tables_match_brute_force():
    inst = _inst(n=8, k=4, sectors=["A"] * 5 + ["B"] * 3)
    f, feas = BQ.x_tables(inst)
    exact = QP.brute_force(inst)
    assert int(feas.sum()) == exact["n_feasible"]
    assert float(f[feas].max()) == pytest.approx(exact["best_f"])
    assert float(f[feas].min()) == pytest.approx(exact["worst_f"])
    for idx in range(2 ** inst.n):
        x = [(idx >> i) & 1 for i in range(inst.n)]
        assert bool(feas[idx]) == QP.is_feasible(inst, x)


def _numpy_qaoa_state(energies, gammas, betas, n):
    """Independent reference: diagonal cost phase and RX mixer applied to the statevector."""
    psi = np.full(2 ** n, 2 ** (-n / 2), dtype=complex)
    for g, b in zip(gammas, betas):
        psi = psi * np.exp(-1j * g * energies)
        c, s = np.cos(b), -1j * np.sin(b)
        for q in range(n):
            psi = psi.reshape(-1, 2, 2 ** q)
            a0, a1 = psi[:, 0, :].copy(), psi[:, 1, :].copy()
            psi[:, 0, :] = c * a0 + s * a1
            psi[:, 1, :] = s * a0 + c * a1
            psi = psi.reshape(-1)
    return psi


@pytest.mark.parametrize("p", [1, 2])
def test_aer_circuit_matches_reference_simulator(p):
    """The Qiskit circuit (Ising mapping, angles, qubit order) equals e^{-i g E} and e^{-i b X}
    applied directly: probabilities and expectation agree to numerical precision."""
    inst = _inst()
    qubo = QP.build_qubo(inst)
    e = BQ.energy_vector(qubo.n_vars, qubo.q, qubo.offset)
    sim = BQ.AerQaoa(qubo, e, p)
    rng = np.random.default_rng(p)
    params = list(rng.uniform(0, 1, 2 * p))
    psi_aer = sim.state(params)
    psi_ref = _numpy_qaoa_state(sim.e_norm, params[:p], params[p:], qubo.n_vars)
    assert np.allclose(np.abs(psi_aer) ** 2, np.abs(psi_ref) ** 2, atol=1e-10)
    assert sim.expectation(params) == pytest.approx(float(np.abs(psi_ref) ** 2 @ sim.e_norm), abs=1e-9)


def test_interp_keeps_endpoints_and_grows():
    out = BQ.interp([0.4, 0.7], 1)
    assert len(out) == 4
    assert out[:2] == pytest.approx([0.4, 0.4])
    assert out[2:] == pytest.approx([0.7, 0.7])
    assert len(BQ.interp([0.1, 0.2, 0.3, 0.4], 2)) == 6


def test_qaoa_metrics_uniform_state_equals_random_baseline():
    inst = _inst(n=8, k=4, sectors=["A"] * 5 + ["B"] * 3)
    f, feas = BQ.x_tables(inst)
    q = inst.n_qubits
    probs = np.full(2 ** q, 1 / 2 ** q)
    best, worst = float(f[feas].max()), float(f[feas].min())
    m = BQ.qaoa_metrics(probs, inst, f, feas, best, worst, inst.n_slack, np.random.default_rng(0))
    assert m["p_feasible"] == pytest.approx(feas.sum() / 2 ** inst.n)
    assert m["p_optimal"] == pytest.approx(1 / 2 ** inst.n)


def test_local_search_reaches_a_feasible_swap_optimum():
    inst = _inst(n=10, k=5, sectors=["A"] * 6 + ["B"] * 2 + ["C"] * 2, seed=3)
    fo = BQ.FastObj(inst)
    rng = random.Random(0)
    for _ in range(10):
        on, _ = fo.local_search(BQ.random_feasible(inst, rng))
        x = [1 if i in on else 0 for i in range(inst.n)]
        assert QP.is_feasible(inst, x)
        assert fo.f(on) == pytest.approx(QP.objective(inst, x))
        # no single feasible swap improves it
        for i, j in itertools.product(sorted(on), [j for j in range(inst.n) if j not in on]):
            y = list(x)
            y[i], y[j] = 0, 1
            if QP.is_feasible(inst, y):
                assert QP.objective(inst, y) <= QP.objective(inst, x) + 1e-9


def test_sa_and_relaxation_on_small_instance():
    inst = _inst(n=9, k=4, sectors=["A"] * 6 + ["B"] * 3, seed=1)
    res = BQ.solve_classical(inst, exact=True)
    best = res["exact"]["best_f"]
    assert any(fv is not None and abs(fv - best) < 1e-9 for fv in res["sa"]["f_runs"])
    assert res["greedy_ls"]["f"] <= best + 1e-9
    rel = BQ.relaxation_bound(inst)
    assert rel["upper_bound_f"] >= best - 1e-6


def test_hardware_counts_scoring_uses_qiskit_bit_order():
    """Qiskit keys put qubit 0 rightmost; the hardware scorer must read them that way."""
    from tools import hw_openquantum_qaoa as HW
    inst = _inst(n=8, k=2, sectors=["A"] * 4 + ["B"] * 4)
    exact = QP.brute_force(inst)
    x = exact["best_x"]
    key = "".join(str(b) for b in reversed(x))           # qubit 0 is the last character
    assert HW._bits_to_x(key, inst.n_qubits, inst.n, "qiskit") == x
    m = HW.score_counts(inst, {key: 3, "11111111": 1}, exact["best_f"], exact["worst_f"], "qiskit")
    assert m["shots"] == 4
    assert m["p_optimal"] == pytest.approx(0.75)
    assert m["p_valid"] == pytest.approx(0.75)
    assert m["best_shot_ar"] == pytest.approx(1.0)
