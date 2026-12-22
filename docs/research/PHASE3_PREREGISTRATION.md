# Phase 3 pre-registration: quantum vs classical solvers for stock selection

Written 2026-11-08, **before** any benchmark result was computed. The instance data (which
stocks, their sectors, how many qubits each instance needs) was built first, because the qubit
counts decide which instances a quantum simulator can handle; no solver had been run on it.
Simulator speed was timed on random synthetic problems only. Changing a rule below after seeing
results must be recorded in the deviation log at the end, with the reason.

## Question

How well and how fast do quantum and classical methods solve one fixed stock-selection problem
built from real NEPSE data? Specifically: does QAOA (the standard gate-based quantum
optimisation algorithm), run on an exact quantum simulator, find the best portfolio as often and
as cheaply as exact enumeration, simulated annealing and greedy/local search?

This phase does **not** ask whether the chosen stocks make money. Phase 2
([PHASE2_RESULTS.md](PHASE2_RESULTS.md)) and the forward test
([FORWARD_TEST_PROTOCOL.md](FORWARD_TEST_PROTOCOL.md)) cover that.

**Expectation, stated in advance.** At these sizes (at most 24 qubits) classical methods are
expected to win clearly on both quality and time. Exact enumeration of every valid portfolio
takes seconds for 24 stocks. Published QAOA results with penalty-encoded constraints and depth
p <= 3 usually put most probability on infeasible or sub-optimal answers. The contribution is a
fair, reproducible comparison on frontier-market data, not a claim of quantum advantage. A
claim of advantage would need the data to show it, and is not expected.

## Instance data

| Item | Rule |
|---|---|
| Date | rebalance 2026-06-12 (FY 2082-83 Q3), signal session 2026-06-12, lag 60 days |
| Scores | frozen Sector Leaders v2 `score` (0 to 100) of every eligible company, rebuilt point-in-time with `score_at()` from `tools/backtest_sector_leaders.py`, which calls `check_frozen()` |
| Universe | the 178 eligible companies, minus 11 with no trade on or before the first session of the covariance window (listed too recently): **167 companies** in 12 sectors |
| Covariance | sample covariance (ddof 1) of 250 daily simple returns of adjusted closes, sessions 2025-04-30 to 2026-06-12 (only data up to the signal date). A stock that did not trade on a session keeps its last close (zero return). Every one of the 167 traded on at least 200 of the 251 sessions |
| Sectors | from the scorer's records (`normalize_sector`), as used by Sector Leaders |

Frozen hashes as in `FROZEN` (`tools/score_sector_leaders.py` `ece6ac96...7c58`,
`quarterly_db.py` `14c723ec...a2`). Command: `bench_quantum_selection.py instances`, output
`.tmp/phase3/instances.json`.

## Problem

Choose exactly **K** stocks, equal weight 1/K, at most **3 per sector**, maximising

    f(x) = lambda * S(x) / sd_S  -  (1 - lambda) * R(x) / sd_R

- `x_i` = 1 if stock i is chosen, else 0.
- `S(x)` = average frozen score of the chosen stocks.
- `R(x)` = `x' Sigma x / K^2`, the daily variance of the equal-weight portfolio.
- `sd_S`, `sd_R` = standard deviations of S and R over 2,000 uniformly random K-subsets of the
  instance (seed 20261108, sector cap ignored). One unit of either term is "one standard
  deviation across random portfolios", so lambda = 0.5 weights quality and risk evenly.
- **lambda = 0.5** primary. **0.25 and 0.75** as sensitivity runs for the classical methods only.

### QUBO (the form a quantum optimiser takes)

Energy to minimise: `E(z) = -f(x) + P * pen(x, y)`, with

    pen(x, y) = (sum_i x_i - K)^2 + sum over binding sectors s of (sum_{i in s} x_i + y_s1 + 2 y_s2 - 3)^2

A sector is **binding** when it has more than 3 members in the instance and K > 3; otherwise a
portfolio of exactly K stocks cannot break its cap, and it gets no term. Each binding sector
needs 2 extra "slack" qubits (`y_s1 + 2 y_s2` can be 0 to 3, so `count + slack = 3` has a
solution exactly when count <= 3). Qubits = n + 2 x (binding sectors).

**Penalty weight P (with proof).** `pen` is a sum of squared integers, so it is 0 at a valid
portfolio (with the right slack) and at least 1 at every invalid one, whatever the slack. Let
LB = `sum_i min(0, B_ii - a_i) + sum_{i<j} min(0, 2 B_ij)`, a lower bound of `-f` over all of
{0,1}^n, and x0 the greedy solution (valid). If `P > -f(x0) - LB`, every invalid point has
energy at least `LB + P > -f(x0) >=` the best valid energy, so the lowest-energy point is
always a valid portfolio. We use **P = 1.05 x (-f(x0) - LB)**. Tested by brute force over all
2^q bitstrings in `tools/test_qubo_portfolio.py`, and re-checked on every QAOA instance (the
benchmark stops if the lowest-energy bitstring is not the best valid portfolio).

Code: `tools/qubo_portfolio.py` (pure Python, tested in both environments).

## Instances

Five uniformly random subsets of the 167 per size (seed `1000 * n + j`, j = 0..4), K = n / 4,
plus the full universe:

| Size n | K | Qubits per instance (j = 0..4) | Binding sectors | QAOA? |
|---|---|---|---|---|
| 8 | 2 | 8, 8, 8, 8, 8 | none (K <= 3) | yes |
| 12 | 3 | 12, 12, 12, 12, 12 | none (K <= 3) | yes |
| 16 | 4 | 18, 20, 18, 20, 18 | Hydropower; 2 instances also Life Insurance or Commercial Bank | yes |
| 20 | 5 | 22, 22, 22, 24, 24 | Hydropower; 2 instances also one more | yes |
| 24 | 6 | 28, 26, 30, 28, 28 | 1 to 3 sectors | **no** (over 24 qubits) |
| 167 (full) | 20 | 185 | 9 sectors | no |

The QAOA limit is **24 qubits**. A dense 24-qubit circuit took 2.3 s per evaluation per layer
on this machine (Intel Core i7-1165G7, 4 cores / 8 threads, 16 GB) in a synthetic timing test, and 26 qubits would need
roughly 4 times longer and 1 GB per statevector. The n = 24 instances therefore show what the
slack qubits cost: 24 stocks need 26 to 30 qubits.

## Solvers and settings

All settings are fixed here and are the same for every instance. None will be tuned after
seeing results.

1. **Exact enumeration** (n <= 24): every K-subset that respects the sector cap. Gives the true
   optimum, the worst valid portfolio, and the number of optimal and valid portfolios. For the
   full universe (C(167, 20) is about 10^25) this is impossible; instead the best value found by
   any classical method is reported as **"best found, not proven optimal"**, next to an upper
   bound from the continuous relaxation (0 <= x_i <= 1, same sum and sector constraints; a
   convex problem because the covariance is positive semi-definite, solved with SLSQP).
2. **Greedy**: add the stock with the largest gain in f, within the cap, until K are chosen.
   **Greedy + local search**: then repeat the best single swap (drop one chosen stock, add one
   unchosen, within the cap) until no swap improves f.
   **Random-restart local search**: 100 random valid starts (seed 11), each run to a swap optimum.
3. **Simulated annealing** on the same QUBO as QAOA (including penalties and slack bits):
   `dwave-samplers` 1.8.0 `SimulatedAnnealingSampler`, 100 reads, 1,000 sweeps per read, default
   temperature schedule, seed 7.
4. **QAOA** (Qiskit 2.6.2 circuit, Qiskit Aer 0.18.2 exact statevector simulator):
   - Standard ansatz: Hadamard on every qubit, then p rounds of the cost layer
     `exp(-i gamma H_C)` (RZZ and RZ gates from the Ising form of the QUBO) and the mixer
     `exp(-i beta sum X)` (RX gates). Energies are standardised (minus the mean, divided by the
     standard deviation over all 2^q bitstrings) so one angle range suits every instance.
   - Depths p = 1, 2, 3. Three seed chains per instance (seeds 0, 1, 2): p = 1 starts from
     gamma ~ U(0, 1), beta ~ U(0, pi/2); p = 2 and 3 start from the previous depth's optimum by
     INTERP interpolation (Zhou et al., 2020).
   - Classical optimiser: COBYLA (SciPy), at most 100 iterations per depth, initial step 0.2,
     minimising the exact expected energy from the statevector.
   - After optimisation: exact output probabilities from the statevector, plus 1,024 simulated
     measurement shots (seeded) to mimic what hardware returns.

## Fair-budget rule

Methods do different kinds of work, so no single "equal budget" exists. The rule is:

1. Each method runs with the fixed settings above, chosen before results, on identical
   instances. No method gets extra runs because it did badly.
2. Quality is compared **per attempt**: one simulated-annealing read, one local-search restart,
   or one measurement shot from the optimised QAOA state, each returning one portfolio.
   For each, the probability that one attempt returns the exact optimum, and the number of
   attempts needed to reach it with 99% confidence: `R99 = ln(0.01) / ln(1 - p)`.
   The same is computed for **uniform random guessing** (a random bitstring), as the floor any
   method must beat.
3. Cost is reported in each method's own unit (enumerated portfolios, swaps, sweeps, circuit
   evaluations) and as wall time on this machine. QAOA's cost includes its optimisation loop
   (the circuit evaluations), not just the final shots.
4. **Simulator time is not quantum hardware time.** Simulating n qubits on a classical computer
   costs time that grows like 2^n; a quantum processor would run the same circuit in
   microseconds per shot, but would need many shots for each of the circuit evaluations, which
   this study computes exactly (an advantage hardware does not have). Simulator wall time is
   reported as a cost of the study, never as a quantum speed.

## Metrics

- **Normalised approximation ratio (AR)** of a portfolio: `(f(x) - f_worst) / (f_best - f_worst)`
  over valid portfolios; 1 = optimal, 0 = worst valid; an invalid portfolio scores 0.
- **P(valid)**, **P(optimal)**: share of attempts (or QAOA probability mass) that is a valid
  portfolio / the optimum. For QAOA, only the stock qubits decide validity; slack qubits are
  bookkeeping.
- QAOA: expected AR over its output distribution, AR of the best of 1,024 shots, whether the
  1,024 shots contain the optimum, circuit evaluations, simulator wall time.
- Classical: hit rates, mean AR, wall time per attempt, time for exact enumeration.
- Full universe: best value found by each method, gap to the relaxation bound.

## Hardware (optional, not part of this run)

Running on a real quantum computer needs the user's own account and is optional. The user
decides; any token goes in `.env`, entered by the user. Nothing is paid for. If it is done, it
is added as a separate, dated section with its own settings, written down before that run
(see "Hardware addendum" below).

## Hardware addendum (written 2026-11-08, before any paid hardware job)

The user chose to run on real quantum processors through Open Quantum, with their own account
and free Spark credits only (balance 25, no card saved, no paid credits). The user entered the
credentials in `.env`; the code reads only the two `OPENQUANTUM_*` keys and never prints them.
Code: `tools/hw_openquantum_qaoa.py`. At this point the simulator QAOA results for n = 8 and
n = 12 existed; no hardware result existed.

- **What runs.** No angle is tuned on hardware (each tuning step would be a paid job, and noise
  makes it unreliable). For each job the circuit is the simulator's best (lowest optimised energy
  of the three seed chains) at that depth, with every qubit measured, 1,024 shots.
- **Instances.** The five n = 8 instances (8 qubits, K = 2, no slack bits), depth p = 1 and 2.
- **Machines and order.**
  1. Rigetti Cepheus-1-108Q (superconducting): all 10 jobs, quoted at 1 credit each (10).
  2. AQT IBEX Q1 (trapped ion, all qubits connected): `n08_i0` at p = 1, quoted 15 credits.
  The machines are fixed here; a job is not moved to another machine because of its result.
  IQM Garnet (quoted 2 credits per job) is the fall-back for step 1 only if Rigetti does not
  accept jobs; IonQ Forte-1 (50 credits for one job) is over the balance and is not used.
- **Spending guard.** Quotes are fetched first (free). A job is created only after the user
  approves that quote, only if the summed quote is at most `--max-credits`, and never if the
  total across all jobs would pass 25 credits. The SDK's `backend.run()` approves quotes
  automatically and is not used.
- **Pipeline check (free, done).** The same two circuits for `n08_i0` (p = 1, 2) ran on Open
  Quantum's free Qiskit Aer simulator (0 credits). P(valid) 0.468 and 0.577 against the exact
  0.474 and 0.559. Qiskit bit order (rightmost character = qubit 0) is favoured over the reverse
  order by a log-likelihood margin of 10 and 12 (about 20,000 to 1), so results are read in
  Qiskit order.
- **Metrics.** As for the simulator: P(valid), P(optimal), AR of the best of the 1,024 shots,
  each compared with the exact simulator at the same angles and with uniform random guessing.
  The transpiled circuit depth and two-qubit gate count on each machine are reported.
- **Expectation.** After transpilation the p = 1 circuits have about 68 two-qubit gates on
  Rigetti and 56 on AQT (p = 2: about 137). At current error rates, results close to random
  guessing are expected, more so at p = 2. That would be reported as found.
- **First submission (2026-11-08, approved by the user: Rigetti, 10 credits).** All 10 jobs
  were canceled by the platform at once with the message "Insufficient credits", although the
  balance showed 25 Spark credits before and after; nothing was charged and no job ran.
  Rigetti was listed as online but not accepting jobs at the time, and the portal's backend
  page showed "Not Accepting Jobs"; the platform reports that state as "Insufficient credits".
  Rigetti, IQM Garnet and AQT were all closed to jobs that day; only IonQ Forte-1 (50 credits)
  was open. The retry waits until Rigetti accepts jobs, re-fetches quotes and follows the same
  rules; the canceled job records are kept in `.tmp/phase3/hardware/`.
- **Retry check (2026-11-15).** Rigetti Cepheus-1-108Q was online and accepting jobs, but the
  account balance read 0 Spark and 0 full credits (it read 25 Spark on 2026-11-08). The
  platform's job list shows 12 jobs in total (2 free simulator jobs completed, 10 Rigetti jobs
  canceled), each with 0 credits used, so no job consumed the credits; why the balance fell is
  not known. No quote was fetched and nothing was submitted. Hardware remains optional: it
  runs only if free credits are restored or another free route is pre-registered here first.
- **Attribution.** Jobs run on Open Quantum's Public plan; any publication must credit Open
  Quantum (www.openquantum.com/citation).

## Known limitations, stated in advance

- **Small sizes.** 24 qubits is far below where any quantum speed-up could matter; the answer
  here is about how today's algorithms behave, not about future machines.
- **Exact simulator.** No noise and exact expectation values. Real hardware would do worse.
- **Penalty encoding.** Constraints enter QAOA as penalties, which flattens the useful part of
  the energy landscape; constraint-preserving mixers (for example the XY mixer, which keeps
  exactly K stocks chosen) are known to help and are out of scope.
- **Slack qubits.** The "at most 3 per sector" rule costs 2 qubits per binding sector, which is
  why 24 stocks do not fit in 24 qubits.
- **Limited optimiser budget.** 100 COBYLA iterations and 3 seeds per depth may not find the
  best angles, especially at p = 3; this is a property of the fixed budget, reported as such.
- **One date.** All instances come from one rebalance date. Results describe solver behaviour
  on this kind of data, not across market regimes.
- **Classical baselines are simple.** A commercial MIQP solver (Gurobi, CPLEX) would likely prove
  optimality on the full universe; none is used here.

## Reproduce

    py -3.12 -m venv .venv-quantum
    .venv-quantum\Scripts\pip install -r requirements-quantum.txt
    .venv-quantum\Scripts\python tools\bench_quantum_selection.py instances
    .venv-quantum\Scripts\python tools\bench_quantum_selection.py classical
    .venv-quantum\Scripts\python tools\bench_quantum_selection.py qaoa
    .venv-quantum\Scripts\python tools\bench_quantum_selection.py summary

## Deviation log

### 2026-11-08: exploratory simulated-annealing check added after the classical results

**What was seen.** With the pre-registered settings, simulated annealing almost never returned
the optimum for n >= 16 (on the full universe its best read scored f = 6.40 against 9.26 for
local search, at lambda = 0.5), while greedy and local search found it every time. The SA
energies were checked against the optimum's energy: every SA read is above it, so this is SA
failing to reach the optimum, not a decoding error.

**What was added.** `bench_quantum_selection.py explore-sa`: the same SA on the lambda = 0.5
instances with n >= 16 and the full universe, with 1,000 and 10,000 sweeps, at the
pre-registered penalty weight P and at P / 4. P / 4 no longer carries the proof that the
lowest-energy point is valid. It runs after the QAOA run, so it does not affect QAOA timings.

**Status.** Exploratory only. The pre-registered SA results are reported unchanged and remain
the primary SA results; the check is reported separately and labelled as added after the
results were seen.
