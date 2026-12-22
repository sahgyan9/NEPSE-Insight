"""
Phase 3 hardware addendum: run simulator-optimised QAOA circuits on real QPUs via Open Quantum
==========================================================================================
Implements the "Hardware addendum" in docs/research/PHASE3_PREREGISTRATION.md.

No angle is tuned on hardware. Each job runs the final circuit of one instance with the angles
the exact simulator found (best of the three seed chains at that depth) and returns 1,024
measured portfolios, which are scored exactly like the simulator's shots.

Spending is in two separate steps, so credits are never spent by accident:
  quote   uploads the circuits and asks the platform for a price. Costs nothing.
  submit  creates the quoted jobs. Only with --approve, only if the summed quote is at most
          --max-credits, and never above HARD_CAP_CREDITS in total. The SDK's backend.run()
          auto-approves quotes, so it is not used.

Credentials: OPENQUANTUM_CLIENT_ID and OPENQUANTUM_CLIENT_SECRET, entered by the user in a
.env file. Only those two keys are read from it; they are never printed or written anywhere.

Runs in .venv-quantum:
    .venv-quantum/Scripts/python.exe tools/hw_openquantum_qaoa.py backends --env-file <path>
    .venv-quantum/Scripts/python.exe tools/hw_openquantum_qaoa.py quote --env-file <path> --plan <name>
    .venv-quantum/Scripts/python.exe tools/hw_openquantum_qaoa.py submit --env-file <path> --plan <name> --approve --max-credits N
    .venv-quantum/Scripts/python.exe tools/hw_openquantum_qaoa.py analyze

Output: .tmp/phase3/hardware/ (quotes, raw counts, analysis).
"""

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tools import bench_quantum_selection as BQ  # noqa: E402
from tools import qubo_portfolio as QP  # noqa: E402

HW_DIR = os.path.join(BQ.OUT_DIR, "hardware")
SHOTS = 1024
HARD_CAP_CREDITS = 25          # the free Spark balance on 2026-11-08; never spend more in total
ENV_KEYS = ("OPENQUANTUM_CLIENT_ID", "OPENQUANTUM_CLIENT_SECRET")
# Exact statevector on the platform's Aer simulator (its schema default adds an MPS-only key).
CONFIG_OVERRIDES = {"ibm:qiskit": {"shots": SHOTS, "engine": "AER_STATEVECTOR_CPU"}}

# Pre-registered job plans (addendum). Each job: (instance id, depth p).
N8 = [f"n08_i{j}" for j in range(5)]
PLANS = {
    "simcheck": {"jobs": [("n08_i0", 1), ("n08_i0", 2)]},     # free simulator: pipeline + bit order
    "primary": {"jobs": [(i, 1) for i in N8] + [(i, 2) for i in N8]},
    "trapped_ion": {"jobs": [("n08_i0", 1)]},
}


# ---------------------------------------------------------------- credentials

def load_env(path):
    """Put the two Open Quantum keys from a .env file into os.environ. Nothing else is read."""
    if not path or not os.path.exists(path):
        raise SystemExit(f"env file not found: {path}")
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k in ENV_KEYS:
                os.environ[k] = v.strip().strip('"').strip("'")
    missing = [k for k in ENV_KEYS if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"missing in env file: {missing}")
    os.environ["OPENQUANTUM_NO_AUTOLOAD"] = "1"      # use only these keys, no saved account


def service():
    from openquantum_sdk_qiskit import OpenQuantumService
    return OpenQuantumService(auto_load=False)


# ---------------------------------------------------------------- circuits

def best_params(inst_id, p):
    """Angles of the seed chain with the lowest optimised energy at depth p."""
    best = None
    for name in sorted(os.listdir(BQ.QAOA_DIR)):
        if not name.startswith(inst_id + "_s"):
            continue
        d = BQ._load(os.path.join(BQ.QAOA_DIR, name))
        row = next(r for r in d["depths"] if r["p"] == p)
        if best is None or row["expectation_norm"] < best[0]:
            best = (row["expectation_norm"], row["params"], d["seed"], row)
    if best is None:
        raise SystemExit(f"no simulator result for {inst_id} p={p}; run the qaoa step first")
    return best


def measured_circuit(inst_id, p):
    universe, specs = BQ.load_instances()
    spec = next(s for s in specs if s["id"] == inst_id)
    inst = BQ.instance_of(universe, spec)
    qubo = QP.build_qubo(inst)
    energies = BQ.energy_vector(qubo.n_vars, qubo.q, qubo.offset)
    qc, g, b = BQ.qaoa_circuit(qubo, float(energies.std()), p, measure=True)
    _, params, seed, sim_row = best_params(inst_id, p)
    bound = qc.assign_parameters(dict(zip(list(g) + list(b), params)))
    return inst, bound, {"seed": seed, "params": params, "sim": sim_row}


# ---------------------------------------------------------------- commands

def cmd_backends(args):
    """Read-only: organizations, credit balance and the backends the account can see."""
    load_env(args.env_file)
    with service() as svc:
        for o in svc.management.list_user_organizations().organizations:
            print(f"organization {o.name!r}")
            try:
                bal = svc.management.get_credit_balance(o.id)
                print(f"  balance: spark {bal.spark_credits}, full {bal.full_credits}")
            except Exception as e:                       # informative only
                print(f"  balance unavailable: {e}")
        cursor = None
        while True:
            page = svc.management.list_backend_classes(cursor=cursor)
            for bc in page.backend_classes:
                print(f"{bc.short_code or bc.id:<32} {bc.type:<10} status={bc.status} "
                      f"accepting={bc.accepting_jobs} spark={bc.spark_available} queue={bc.queue_depth}  {bc.name}")
            cursor = getattr(page.pagination, "next_cursor", None)
            if not cursor:
                break


def _prepare(svc, backend_name, qc, name):
    """Upload one circuit and fetch its price. Creates no job and spends nothing."""
    from openquantum_sdk.clients import select_plan_and_priority
    from openquantum_sdk.models import JobPreparationCreate
    from openquantum_sdk_qiskit import export_circuit_to_qasm
    backend = svc.return_backend(backend_name)
    tqc = backend.transpile(qc, optimization_level=3, seed_transpiler=1)
    qasm = export_circuit_to_qasm(tqc, "qasm3", backend=backend)
    upload_id = svc.scheduler.upload_job_input(file_content=qasm.encode() if isinstance(qasm, str) else qasm)
    org_id = svc.scheduler._resolve_organization_id(None)
    prep = svc.scheduler.prepare_job(JobPreparationCreate(
        organization_id=org_id, backend_class_id=backend_name, name=name, upload_endpoint_id=upload_id,
        job_subcategory_id="oth:oth", shots=SHOTS, submitted_with="qiskit",
        configuration_data=CONFIG_OVERRIDES.get(backend_name) or backend.job_configuration_data(
            configuration_data={}, run_options={}, shots=SHOTS)))
    res = svc.scheduler.wait_for_preparation(prep.id)
    if res.status != "Completed":
        raise SystemExit(f"preparation failed for {name}: {res.status} {res.message}")
    sel = select_plan_and_priority(res.quote, "auto", "auto", prefer_public=True)
    return {"name": name, "backend": backend_name, "preparation_id": prep.id,
            "execution_plan_id": sel.execution_plan_id, "queue_priority_id": sel.queue_priority_id,
            "plan": sel.plan_name, "priority": sel.priority_name, "credits": sel.total_cost,
            "quote_options": [{"plan": q.name, "price": q.price,
                               "priorities": [(x.name, x.price_increase) for x in q.queue_priorities]}
                              for q in res.quote],
            "depth": tqc.depth(),
            "two_qubit_gates": sum(1 for ins in tqc.data if ins.operation.num_qubits == 2)}


def cmd_quote(args):
    load_env(args.env_file)
    plan = PLANS[args.plan]
    quotes = []
    with service() as svc:
        for inst_id, p in plan["jobs"]:
            inst, qc, meta = measured_circuit(inst_id, p)
            q = _prepare(svc, args.backend, qc, f"phase3-{inst_id}-p{p}")
            q.update(instance=inst_id, p=p, angles_seed=meta["seed"], params=meta["params"])
            quotes.append(q)
            print(f"{inst_id} p={p} on {args.backend}: {q['credits']} credits ({q['plan']}, {q['priority']}), "
                  f"transpiled depth {q['depth']}, {q['two_qubit_gates']} two-qubit gates", flush=True)
    total = sum(q["credits"] for q in quotes)
    path = os.path.join(HW_DIR, f"quote_{args.plan}_{args.backend.replace(':', '_')}.json")
    BQ._dump(path, {"created": BQ._now(), "plan": args.plan, "backend": args.backend, "shots": SHOTS,
                    "total_credits": total, "quotes": quotes})
    print(f"total {total} credits -> {path}  (nothing was spent)")


def _spent_or_committed():
    """Credits of every job already created (pending or finished), from local records."""
    if not os.path.isdir(HW_DIR):
        return 0
    return sum(BQ._load(os.path.join(HW_DIR, f))["credits"] for f in os.listdir(HW_DIR)
               if f.startswith(("result_", "pending_")))


def cmd_submit(args):
    from openquantum_sdk.models import JobCreate
    load_env(args.env_file)
    tag = args.backend.replace(":", "_")
    doc = BQ._load(os.path.join(HW_DIR, f"quote_{args.plan}_{tag}.json"))
    todo = [q for q in doc["quotes"]
            if not os.path.exists(os.path.join(HW_DIR, f"result_{q['instance']}_p{q['p']}_{tag}.json"))
            and not os.path.exists(os.path.join(HW_DIR, f"pending_{q['instance']}_p{q['p']}_{tag}.json"))]
    total = sum(q["credits"] for q in todo)
    committed = _spent_or_committed()
    if total and not args.approve:
        raise SystemExit(f"quote is {total} credits; re-run with --approve --max-credits {total} to spend it")
    if total > args.max_credits:
        raise SystemExit(f"quote {total} exceeds --max-credits {args.max_credits}; nothing submitted")
    if committed + total > HARD_CAP_CREDITS:
        raise SystemExit(f"would bring total spend to {committed + total} > hard cap {HARD_CAP_CREDITS}")
    with service() as svc:
        for q in todo:
            job = svc.scheduler.create_job(JobCreate(
                job_preparation_id=q["preparation_id"], execution_plan_id=q["execution_plan_id"],
                queue_priority_id=q["queue_priority_id"]))
            # recorded before waiting, so a re-run never submits the same job twice
            BQ._dump(os.path.join(HW_DIR, f"pending_{q['instance']}_p{q['p']}_{tag}.json"),
                     dict(q, job_id=job.id, submitted=BQ._now()))
            print(f"submitted {q['name']}: {q['credits']} credits", flush=True)
    collect(args)


def collect(args):
    """Fetch results of created jobs. Safe to re-run; it never creates a job."""
    tag = args.backend.replace(":", "_")
    with service() as svc:
        for name in sorted(os.listdir(HW_DIR)):
            if not (name.startswith("pending_") and name.endswith(f"_{tag}.json")):
                continue
            q = BQ._load(os.path.join(HW_DIR, name))
            job = svc.scheduler.wait_for_job(q["job_id"], timeout=args.wait, interval=15,
                                             raise_on_failure=False, raise_on_timeout=False)
            status = str(getattr(job, "status", ""))
            if "Canceled" in status or "Failed" in status:
                # terminal without output: keep the record, stop counting it as committed spend
                BQ._dump(os.path.join(HW_DIR, name.replace("pending_", f"canceled_{q['job_id'][:8]}_", 1)),
                         dict(q, status=status, message=getattr(job, "message", None), checked=BQ._now()))
                os.remove(os.path.join(HW_DIR, name))
                print(f"{q['name']}: {status}: {getattr(job, 'message', '')}")
                continue
            if "Completed" not in status:
                print(f"{q['name']}: {status} (not finished; re-run collect later)")
                continue
            counts = svc.scheduler.download_job_output(job)
            BQ._dump(os.path.join(HW_DIR, name.replace("pending_", "result_", 1)),
                     dict(q, status=status, completed=BQ._now(), counts=counts))
            os.remove(os.path.join(HW_DIR, name))
            print(f"{q['name']}: done, {sum(counts.values())} shots")


def cmd_collect(args):
    load_env(args.env_file)
    collect(args)


def _bits_to_x(key, n_qubits, n, order):
    """Measured bitstring -> stock bits x. order 'qiskit': rightmost char is qubit 0."""
    key = key.replace(" ", "")
    if key.startswith("0x"):
        v = int(key, 16)
        bits = [(v >> i) & 1 for i in range(n_qubits)]
    else:
        key = key.zfill(n_qubits)
        bits = [int(c) for c in (reversed(key) if order == "qiskit" else key)]
    return bits[:n]


def score_counts(inst, counts, best_f, worst_f, order):
    total = sum(counts.values())
    p_valid = p_opt = 0.0
    best_ar = 0.0
    for key, c in counts.items():
        x = _bits_to_x(key, inst.n_qubits, inst.n, order)
        ar = QP.approx_ratio(inst, x, best_f, worst_f)
        if QP.is_feasible(inst, x):
            p_valid += c / total
            if abs(QP.objective(inst, x) - best_f) <= 1e-9:
                p_opt += c / total
        best_ar = max(best_ar, ar)
    return {"shots": total, "p_valid": p_valid, "p_optimal": p_opt, "best_shot_ar": best_ar}


def cmd_analyze(args):
    import numpy as np
    universe, specs = BQ.load_instances()
    rows = []
    for name in sorted(os.listdir(HW_DIR)):
        if not name.startswith("result_"):
            continue
        r = BQ._load(os.path.join(HW_DIR, name))
        spec = next(s for s in specs if s["id"] == r["instance"])
        inst = BQ.instance_of(universe, spec)
        f, feas = BQ.x_tables(inst)
        best_f, worst_f = float(f[feas].max()), float(f[feas].min())
        _, _, _, sim = best_params(r["instance"], r["p"])
        m = score_counts(inst, r["counts"], best_f, worst_f, args.order)
        rows.append(dict(instance=r["instance"], p=r["p"], backend=r["backend"], credits=r["credits"],
                         two_qubit_gates=r.get("two_qubit_gates"), depth=r.get("depth"),
                         sim_p_valid=sim["p_feasible"], sim_p_optimal=sim["p_optimal"],
                         random_p_valid=float(feas.sum()) / 2 ** inst.n, random_p_optimal=1 / 2 ** inst.n, **m))
        print(json.dumps(rows[-1]))
    BQ._dump(os.path.join(HW_DIR, "analysis.json"), {"created": BQ._now(), "bit_order": args.order, "rows": rows})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("backends", "quote", "submit", "collect"):
        s = sub.add_parser(name)
        s.add_argument("--env-file", default=os.path.join(ROOT, ".env"))
        if name in ("quote", "submit"):
            s.add_argument("--plan", choices=sorted(PLANS), required=True)
        if name != "backends":
            s.add_argument("--backend", required=True)
        if name in ("submit", "collect"):
            s.add_argument("--wait", type=float, default=600, help="seconds to wait per job")
        if name == "submit":
            s.add_argument("--approve", action="store_true")
            s.add_argument("--max-credits", type=int, default=0)
    a = sub.add_parser("analyze")
    a.add_argument("--order", choices=("qiskit", "msb_first"), default="qiskit")
    args = ap.parse_args()
    {"backends": cmd_backends, "quote": cmd_quote, "submit": cmd_submit, "collect": cmd_collect,
     "analyze": cmd_analyze}[args.cmd](args)


if __name__ == "__main__":
    main()
