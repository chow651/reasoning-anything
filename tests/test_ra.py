"""Thorough verification for reasoning-anything.

Covers: all 12 benchmarks, every CLI subcommand via subprocess, and
mathematical invariants (MUS irreducibility, MCS minimality, all-negative
zero-sum duality, MDP Bellman residual, MC reproducibility/Wilson bounds,
explorer BOUNDED truncation, different-working-directory invocation).

W5A regression tests cover the red-team P0/P1/P2 defects: unbounded and
strict-Real optimization, certificate validation gates, game shape and
degeneracy handling, zero-evidence Bayes, explorer hashability/truncation,
enrich type coercion, and CLI exit codes.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (str(ROOT), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

RA_CMD = ["uv", "run", "--project", str(SCRIPTS), "ra"]


def run_ra(args, cwd=None, timeout=120):
    r = subprocess.run(RA_CMD + list(args), cwd=str(cwd) if cwd else None,
                       capture_output=True, text=True, timeout=timeout)
    return r


def parse_json_stdout(out: str) -> dict:
    # --emit with --json prints pure JSON; non-json prints lines then JSON.
    out = out.strip()
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        i = out.index("{")
        return json.loads(out[i:])


# ---------------------------------------------------------------- fixtures / model sources
MODEL_SOLVE = textwrap.dedent('''
    META = {"engine": "z3", "primitive": "VERIFY", "timeout_s": 10}
    ASSUMPTIONS = [
        {"id": "prem", "nl": "x in range", "kind": "premise", "active": True},
        {"id": "imp_bound", "nl": "x <= 10", "kind": "C_imp", "active": True},
    ]
    C_IMP_IDS = ["imp_bound"]
    def solve(active_c_imp=None, timeout_s=10, seed=42):
        active = list(active_c_imp or [])
        xs = [x for x in range(0, 11) if ("imp_bound" not in active or x <= 10)]
        return {"verdict": "SAT", "claim_type": "FEASIBLE_ONLY",
                "witness": {"x": xs[0] if xs else 0}, "summary": "found"}
    def check_witness(wit, active_c_imp=None):
        try:
            ok = isinstance(wit, dict) and isinstance(wit.get("x"), int) and 0 <= wit["x"] <= 10
        except Exception:
            ok = False
        return (bool(ok), [] if ok else ["x out of [0,10]"])
    def non_vacuity_cases():
        return [
            {"name": "good", "witness": {"x": 5}, "expect": "pass"},
            {"name": "bad", "witness": {"x": 999}, "expect": "fail"},
        ]
    def probe_uniqueness(wit):
        return {"unique": False, "alt_witness": {"x": 3}}
''')

MODEL_DIAGNOSE = textwrap.dedent('''
    import z3
    x = z3.Int("x"); y = z3.Int("y")
    META = {"engine": "z3"}
    def build_diagnosis_spec():
        return {
            "hard": [],
            "rules": {
                "r1": ("x >= 0", x >= 0),
                "r2": ("y >= x+1", y >= x + 1),
                "r3": ("y <= 0", y <= 0),
                "r4": ("x <= 100", x <= 100),
            },
            "weights": {"r1": 10, "r2": 2, "r3": 5, "r4": 1},
        }
''')

EXPLORER_SRC = textwrap.dedent('''
    from ra_lib.explorer import TransitionSystem
    def build_system():
        def tr(s):
            a, b, flag = s
            out = []
            pcs = [a, b]
            for i in (0, 1):
                pc = pcs[i]
                if pc == 0:
                    if flag == 0:
                        out.append((f"p{i}_check", tuple(pcs[j] if j != i else 1 for j in (0,1)) + (flag,)))
                elif pc == 1:
                    out.append((f"p{i}_set_enter", tuple(pcs[j] if j != i else 2 for j in (0,1)) + (1,)))
                elif pc == 2:
                    out.append((f"p{i}_exit", tuple(pcs[j] if j != i else 3 for j in (0,1)) + (0,)))
                elif pc == 3:
                    out.append((f"p{i}_reset", tuple(pcs[j] if j != i else 0 for j in (0,1)) + (flag,)))
            return out
        return TransitionSystem(name="buggy", initial_states=lambda: [(0,0,0)],
            transitions=tr, invariants={"mutex": lambda s: not (s[0]==2 and s[1]==2)},
            is_terminal=lambda s: False)
''')

ATOMIC_SRC = EXPLORER_SRC.replace("buggy", "atomic").replace(
    'if pc == 0:\n                    if flag == 0:\n                        out.append((f"p{i}_check", tuple(pcs[j] if j != i else 1 for j in (0,1)) + (flag,)))',
    'if pc == 0:\n                    if flag == 0:\n                        out.append((f"p{i}_cas", tuple(pcs[j] if j != i else 2 for j in (0,1)) + (1,)))',
).replace(
    'elif pc == 1:\n                    out.append((f"p{i}_set_enter", tuple(pcs[j] if j != i else 2 for j in (0,1)) + (1,)))',
    'elif pc == 1:\n                    out.append((f"p{i}_noop", s))',
)


@pytest.fixture(scope="session")
def bench():
    from benchmarks.suite import run_benchmarks
    return run_benchmarks()


# ---------------------------------------------------------------- benchmarks
def test_all_12_benchmarks_pass(bench):
    assert bench["total"] == 12
    assert bench["passed"] == 12, [
        (r["id"], r["details"]) for r in bench["results"] if not r["passed"]
    ]
    assert bench["failed"] == 0
    assert bench["score_pct"] == 100.0


def test_bench_shape(bench):
    for r in bench["results"]:
        for k in ("id", "name", "domain", "engine", "passed", "verdict",
                  "claim_type", "witness_check", "time_ms", "details"):
            assert k in r, (r.get("id"), k)
        assert isinstance(r["passed"], bool)
    ids = [r["id"] for r in bench["results"]]
    assert ids == [f"B{i:02d}" for i in range(1, 13)]


def test_b12_gate2_real_strict_bound_true_behaviour():
    """Real strict bound must be BOUND_NOT_ATTAINED (fixed in W5A)."""
    import z3
    from ra_lib.engines import z3_optimize_certified
    xr = z3.Real("x")
    res = z3_optimize_certified([xr < 5], xr, direction="max")
    assert res["claim_type"] == "BOUND_NOT_ATTAINED", res


# ---------------------------------------------------------------- mathematical invariants
def test_mus_irreducibility():
    import z3
    from ra_lib.diagnose import compute_mus_z3
    from ra_lib.engines import make_z3_solver
    x = z3.Int("x"); y = z3.Int("y")
    rules = {"r1": x >= 0, "r2": y >= x + 1, "r3": y <= 0, "r4": x <= 100, "r5": y <= 1000}
    mus = sorted(compute_mus_z3([], rules)["mus"])
    assert mus == ["r1", "r2", "r3"]
    def sat(subset):
        s = make_z3_solver()
        for r in subset:
            s.add(rules[r])
        return s.check()
    assert sat(mus) == z3.unsat
    for r in mus:
        assert sat([q for q in mus if q != r]) == z3.sat, f"removing {r} must restore SAT"


def test_mcs_minimality():
    import z3
    from ra_lib.diagnose import compute_mcs_z3
    from ra_lib.engines import make_z3_solver
    x = z3.Int("x"); y = z3.Int("y")
    rules = {"r1": x >= 0, "r2": y >= x + 1, "r3": y <= 0, "r4": x <= 100, "r5": y <= 1000}
    res = compute_mcs_z3([], rules, weights={"r1": 10, "r2": 2, "r3": 5, "r4": 1, "r5": 1})
    ranked = res["mcs_ranked"]
    assert ranked and sorted(ranked[0]["mcs"]) == ["r2"]
    def sat(subset):
        s = make_z3_solver()
        for r in subset:
            s.add(rules[r])
        return s.check()
    all_ids = list(rules)
    for e in ranked:
        remaining = [r for r in all_ids if r not in e["mcs"]]
        assert sat(remaining) == z3.sat, f"MCS {e['mcs']} must restore SAT"
        # minimality: dropping any element keeps UNSAT
        for r in e["mcs"]:
            sub = [q for q in e["mcs"] if q != r]
            rem2 = [q for q in all_ids if q not in sub]
            assert sat(rem2) == z3.unsat


def test_size2_mcs_proper_subsets_stay_unsat():
    # Two independent conflicts -> MCS of size 2 needed; each singleton removal stays UNSAT overall.
    import z3
    from ra_lib.diagnose import compute_mcs_z3
    from ra_lib.engines import make_z3_solver
    a = z3.Int("a"); b = z3.Int("b")
    rules = {
        "c1a": a >= 0, "c1b": a <= -1,      # conflict 1
        "c2a": b >= 0, "c2b": b <= -1,      # conflict 2
        "free": a + b >= -100,
    }
    weights = {"c1a": 1, "c1b": 1, "c2a": 1, "c2b": 1, "free": 99}
    res = compute_mcs_z3([], rules, weights=weights)
    ranked = res["mcs_ranked"]
    assert ranked, res
    def sat(subset):
        s = make_z3_solver()
        for r in subset:
            s.add(rules[r])
        return s.check()
    has_size2 = False
    for e in ranked:
        if len(e["mcs"]) == 2:
            has_size2 = True
            for r in e["mcs"]:
                sub = [q for q in e["mcs"] if q != r]
                rem = [q for q in rules if q not in sub]
                assert sat(rem) == z3.unsat, "proper subset of size-2 MCS must stay UNSAT"
    # cheapest MCSes are size 2 (one per conflict); assert at least one exists & first is size<=2 restore SAT
    assert has_size2 or len(ranked[0]["mcs"]) <= 2


def test_all_negative_zero_sum_offset_and_duality():
    from ra_lib.game import solve_zero_sum, verify_nash
    M = [[-5, -1], [-2, -9]]
    res = solve_zero_sum(M)
    assert res["offset"] > 0
    assert abs(res["duality_gap"]) < 1e-7, res
    assert res["verified"] is True
    # plain check: value recovered must equal row·M·col with returned strategies
    import numpy as np
    A = np.asarray(M, dtype=float)
    r = np.asarray(res["row_strategy"]); c = np.asarray(res["col_strategy"])
    assert abs(float(r @ A @ c) - res["value"]) < 1e-6
    assert res["value"] < 0
    v = verify_nash(M, [[-x for x in row] for row in M], r.tolist(), c.tolist(), tol=1e-6)
    assert v["is_nash"]


def test_mdp_bellman_residual_and_mc_reproducibility_wilson():
    from ra_lib.prob import mdp_value_iteration, monte_carlo_ci
    states = ["s0", "s1"]
    actions = ["a0", "a1"]
    transitions = {
        ("s0", "a0"): [("s0", 0.5), ("s1", 0.5)],
        ("s0", "a1"): [("s1", 1.0)],
        ("s1", "a0"): [("s1", 1.0)],
        ("s1", "a1"): [("s0", 1.0)],
    }
    rewards = {("s0", "a0"): 1.0, ("s0", "a1"): 0.0, ("s1", "a0"): 2.0, ("s1", "a1"): 0.5}
    res = mdp_value_iteration(states, actions, transitions, rewards, gamma=0.9)
    assert res["converged"]
    assert res["bellman_residual"] < 1e-6
    # independent Bellman check
    V = res["values"]
    for s in states:
        best = max(sum(p * (rewards[(s, a)] + 0.9 * V[ns]) for ns, p in transitions[(s, a)]) for a in actions)
        assert abs(best - V[s]) < 1e-6

    samples = [0, 1] * 50 + [1] * 25  # 75/125 = 0.6
    c1 = monte_carlo_ci(samples, seed=7, is_binary=True)
    c2 = monte_carlo_ci(samples, seed=7, is_binary=True)
    assert c1["ci_low"] == c2["ci_low"] and c1["ci_high"] == c2["ci_high"]
    assert 0.0 <= c1["ci_low"] <= c1["p_hat"] <= c1["ci_high"] <= 1.0
    # seeded (non-binary) bootstrap reproducibility
    cont = [float(i % 7) for i in range(50)]
    b1 = monte_carlo_ci(cont, seed=123, n_boot=200)
    b2 = monte_carlo_ci(cont, seed=123, n_boot=200)
    assert b1["ci_low"] == b2["ci_low"] and b1["ci_high"] == b2["ci_high"]


def test_explorer_bounded_label_on_truncation():
    from benchmarks.suite import _buggy_mutex_system, _atomic_mutex_system
    from ra_lib.explorer import explore_system, TransitionSystem
    # counter chain: depth truncation
    counter = TransitionSystem(
        name="counter", initial_states=lambda: [0],
        transitions=lambda s: [(f"inc", s + 1)],
        invariants={"bounded_small": lambda s: s < 1000},
        is_terminal=lambda s: False,
    )
    r = explore_system(counter, max_depth=3, max_states=100000)
    assert r["claim_type"] == "BOUNDED", r
    assert r["verdict"] == "UNKNOWN"
    r2 = explore_system(counter, max_depth=50, max_states=4)
    assert r2["claim_type"] == "BOUNDED", r2
    # buggy mutex truncated by depth before violation? depth 1: no violation yet
    rb = explore_system(_buggy_mutex_system(), max_depth=1)
    assert rb["claim_type"] == "BOUNDED" and rb["verdict"] == "UNKNOWN", rb
    # atomic complete still complete with generous bounds
    ra = explore_system(_atomic_mutex_system(), max_depth=50, max_states=100000)
    assert ra["claim_type"] == "UNBOUNDED_PROOF" and ra["complete"] is True


def test_bayes_exact_fraction():
    from ra_lib.prob import bayes_posterior
    r = bayes_posterior({"disease": 0.01, "healthy": 0.99}, {"disease": 0.99, "healthy": 0.05})
    assert r["posterior_exact"]["disease"] == "1/6"
    assert Fraction(99, 594) == Fraction(1, 6)


# ---------------------------------------------------------------- CLI subprocess tests
def cli_json(args, cwd=None):
    r = run_ra(list(args) + ["--json"], cwd=cwd)
    assert r.returncode == 0, f"args={args}\nstdout={r.stdout}\nstderr={r.stderr}"
    return parse_json_stdout(r.stdout)


def test_cli_probe(tmp_path):
    d = cli_json(["probe"])
    assert "engines" in d and d["engines"]["z3"]["available"]


def test_cli_run_check_diagnose_enrich_audit(tmp_path):
    model = tmp_path / "model.py"; model.write_text(MODEL_SOLVE, encoding="utf-8")
    res = cli_json(["run", str(model)])
    assert res["verdict"] == "SAT" and res["witness_check"] == "PASS", res
    wit = tmp_path / "wit.json"; wit.write_text(json.dumps(res["witness"]), encoding="utf-8")
    chk = cli_json(["check", str(model), "--witness", str(wit)])
    assert chk["ok"] is True, chk
    # bad witness via CLI check must fail (exit 1)
    bad = tmp_path / "bad.json"; bad.write_text(json.dumps({"x": 999}), encoding="utf-8")
    rb = run_ra(["check", str(model), "--witness", str(bad), "--json"])
    assert rb.returncode == 1, rb.stdout
    assert parse_json_stdout(rb.stdout)["ok"] is False

    diag_model = tmp_path / "diag.py"; diag_model.write_text(MODEL_DIAGNOSE, encoding="utf-8")
    diag = cli_json(["diagnose", str(diag_model)])
    assert sorted(diag["diagnosis"]["mus"]) == ["r1", "r2", "r3"], diag

    enr = cli_json(["enrich", str(model)])
    assert "c_imp_matrix" in (enr.get("enrichment") or {}) or "uniqueness" in (enr.get("enrichment") or {}), enr

    # audit: valid cert ok, forged rejected with exit 1
    good = tmp_path / "good.json"; good.write_text(json.dumps(res), encoding="utf-8")
    ra = run_ra(["audit", str(good), "--json"])
    assert ra.returncode == 0, ra.stdout
    forged = dict(res); forged["claim_type"] = "UNBOUNDED_PROOF"; forged["bound_or_gap"] = "BOUNDED(k=5)"
    # ensure engine/primitive present so only the finite-bound rule fires
    fp = tmp_path / "forged.json"; fp.write_text(json.dumps(forged), encoding="utf-8")
    rf = run_ra(["audit", str(fp), "--json"])
    assert rf.returncode == 1, rf.stdout
    assert parse_json_stdout(rf.stdout)["ok"] is False


def test_cli_explore_game_bayes_causal(tmp_path):
    ex = tmp_path / "sys.py"; ex.write_text(EXPLORER_SRC, encoding="utf-8")
    # With explicit bounds the CLI works:
    r_ok = cli_json(["explore", str(ex), "--max-depth", "50", "--max-states", "100000"])
    assert r_ok["verdict"] == "COUNTEREXAMPLE" and r_ok["witness_check"] == "PASS", r_ok
    # Bare explore without flags must work (defaults 50/100000):
    r = cli_json(["explore", str(ex)])
    assert r["verdict"] == "COUNTEREXAMPLE" and r["witness_check"] == "PASS", r

    game_spec = tmp_path / "game.json"
    game_spec.write_text(json.dumps({"mode": "general_sum",
        "payoff_a": [[0, -1, 2], [2, 0, -1], [-1, 2, 0]],
        "payoff_b": [[0, 2, -1], [-2, 0, 3], [1, -3, 0]]}), encoding="utf-8")
    g = cli_json(["game", str(game_spec)])
    assert g["equilibria"], g

    zs = tmp_path / "zs.json"
    zs.write_text(json.dumps({"mode": "zero_sum", "payoff_matrix": [[-5, -1], [-2, -9]]}), encoding="utf-8")
    gz = cli_json(["game", str(zs)])
    assert gz["verified"] is True and gz["value"] < 0, gz

    bayes_spec = tmp_path / "bayes.json"
    bayes_spec.write_text(json.dumps({"mode": "bayes",
        "prior": {"disease": 0.01, "healthy": 0.99},
        "likelihood": {"disease": 0.99, "healthy": 0.05}}), encoding="utf-8")
    b = cli_json(["bayes", str(bayes_spec)])
    assert b["posterior_exact"]["disease"] == "1/6", b

    dec_spec = tmp_path / "dec.json"
    dec_spec.write_text(json.dumps({"mode": "decision",
        "priors": {"disease": 0.01, "healthy": 0.99},
        "payoffs": {"Treat": {"disease": 100, "healthy": -20}, "NoTreat": {"disease": -100, "healthy": 0}},
        "signal_likelihoods": {"disease": {"+": 0.99, "-": 0.01}, "healthy": {"+": 0.05, "-": 0.95}}}), encoding="utf-8")
    bd = cli_json(["bayes", str(dec_spec)])
    assert bd["evpi"] > 0 and 0 < bd["evsi"] <= bd["evpi"], bd

    causal_spec = tmp_path / "causal.json"
    causal_spec.write_text(json.dumps({
        "edges": [["Z", "X"], ["Z", "Y"], ["X", "M"], ["M", "Y"], ["X", "C"], ["Y", "C"]],
        "treatment": "X", "outcome": "Y"}), encoding="utf-8")
    c = cli_json(["causal", str(causal_spec)])
    assert c["identifiable"] is True and c["minimal_adjustment_sets"] == [["Z"]], c

    causalA = tmp_path / "causalA.json"
    causalA.write_text(json.dumps({
        "edges": [["U", "X"], ["U", "Y"], ["X", "M"], ["M", "Y"], ["X", "C"], ["Y", "C"]],
        "treatment": "X", "outcome": "Y", "unobserved": ["U"]}), encoding="utf-8")
    ca = cli_json(["causal", str(causalA)])
    assert ca["identifiable"] is False and ca["verdict"] == "NOT_IDENTIFIABLE", ca


def test_cli_bench_json(tmp_path):
    # bench asserts 12 passed inside suite; here just check shape via CLI.
    r = run_ra(["bench", "--json"], timeout=180)
    assert r.returncode == 0, r.stderr[-2000:]
    d = parse_json_stdout(r.stdout)
    assert d["total"] == 12 and "results" in d


def test_cli_from_different_working_directory(tmp_path):
    model = tmp_path / "model.py"; model.write_text(MODEL_SOLVE, encoding="utf-8")
    other = tmp_path / "elsewhere"; other.mkdir(exist_ok=True)
    rp = run_ra(["probe", "--json"], cwd=other)
    assert rp.returncode == 0, rp.stderr
    assert parse_json_stdout(rp.stdout)["engines"]
    rr = run_ra(["run", str(model), "--json"], cwd=other)
    assert rr.returncode == 0, rr.stderr
    assert parse_json_stdout(rr.stdout)["witness_check"] == "PASS"
    # also from a system temp dir outside the repo
    sys_temp = Path(os.environ.get("TEMP", str(tmp_path)))
    rr2 = run_ra(["run", str(model), "--json"], cwd=sys_temp)
    assert rr2.returncode == 0, rr2.stderr


def test_runner_witness_mismatch(tmp_path):
    from ra_lib.runner import run_model_file
    src = textwrap.dedent('''
        META = {"engine": "z3", "primitive": "VERIFY", "timeout_s": 5}
        ASSUMPTIONS = []
        def solve(active_c_imp=None, timeout_s=5, seed=42):
            return {"verdict": "SAT", "claim_type": "FEASIBLE_ONLY", "witness": {"x": 999}}
        def check_witness(wit, active_c_imp=None):
            ok = isinstance(wit, dict) and 0 <= wit.get("x", -1) <= 10
            return (bool(ok), [] if ok else ["bad"])
    ''')
    p = tmp_path / "buggy.py"; p.write_text(src, encoding="utf-8")
    res = run_model_file(str(p))
    assert res["verdict"] == "WITNESS_MISMATCH", res
    assert res["witness_check"].startswith("FAIL")


# ---------------------------------------------------------------- W5A regression tests
def test_unbounded_z3_objective_not_optimal_proven():
    import z3
    from ra_lib.engines import z3_optimize_certified
    x = z3.Int("x")
    res = z3_optimize_certified([x >= 0], x, direction="max")
    assert res["claim_type"] != "OPTIMAL_PROVEN", res
    assert res["verdict"] == "SAT" and res["claim_type"] == "FEASIBLE_ONLY", res
    assert res.get("bound_or_gap") == "UNBOUNDED" or res.get("reason") == "unbounded", res
    wit = res.get("witness") or {}
    assert "oo" not in wit and "epsilon" not in wit, wit
    assert str(res.get("bound")) != "oo"


def test_strict_real_bound_not_attained():
    import z3
    from ra_lib.engines import z3_optimize_certified
    y = z3.Real("y")
    res = z3_optimize_certified([y > 0, y < 5], y, direction="max")
    assert res["claim_type"] == "BOUND_NOT_ATTAINED", res
    assert "STRICT_BOUND_NOT_ATTAINED" in str(res.get("bound_or_gap")), res
    wit = res.get("witness") or {}
    assert "oo" not in wit and "epsilon" not in wit, wit


def test_validate_certificate_passes_on_real_producers():
    from ra_lib.contract import validate_certificate
    from ra_lib.prob import bayes_posterior, monte_carlo_ci, decision_analysis, mdp_value_iteration
    from ra_lib.game import solve_zero_sum, solve_general_sum, verify_nash
    from ra_lib.causal import analyze_backdoor
    from ra_lib.explorer import explore_system, TransitionSystem
    from benchmarks.suite import _atomic_mutex_system, _buggy_mutex_system

    certs = {
        "bayes": bayes_posterior({"disease": 0.01, "healthy": 0.99}, {"disease": 0.99, "healthy": 0.05}),
        "mc": monte_carlo_ci([0, 1] * 50, is_binary=True),
        "zero_sum": solve_zero_sum([[-5, -1], [-2, -9]]),
        "general_sum": solve_general_sum([[0, -1, 2], [2, 0, -1], [-1, 2, 0]], [[0, 2, -1], [-2, 0, 3], [1, -3, 0]]),
        "causal_valid": analyze_backdoor([("Z", "X"), ("Z", "Y"), ("X", "M"), ("M", "Y")], "X", "Y"),
        "causal_ni": analyze_backdoor([("U", "X"), ("U", "Y"), ("X", "M"), ("M", "Y")], "X", "Y", unobserved=["U"]),
        "explorer_complete": explore_system(_atomic_mutex_system()),
        "explorer_counter": explore_system(_buggy_mutex_system()),
        "explorer_bounded": explore_system(
            TransitionSystem(name="c", initial_states=lambda: [0],
                             transitions=lambda s: [("inc", s + 1)],
                             invariants={"b": lambda s: s < 1000}), max_depth=3),
    }
    for name, cert in certs.items():
        v = validate_certificate(cert)
        assert v["ok"], (name, v, cert)


def test_validate_certificate_rejects_garbage():
    from ra_lib.contract import validate_certificate
    base = {"engine": "z3", "primitive": "VERIFY", "verdict": "SAT",
            "claim_type": "FEASIBLE_ONLY", "witness": {"x": 1}, "witness_check": "PASS"}
    assert validate_certificate({**base, "verdict": "FROB", "claim_type": "WHATEVER"})["ok"] is False
    assert validate_certificate({**base, "claim_type": "BOUNDED", "bound_or_gap": None})["ok"] is False
    assert validate_certificate({**base, "verdict": "UNKNOWN", "claim_type": "UNBOUNDED_PROOF"})["ok"] is False
    assert validate_certificate({**base, "claim_type": "COUNTEREXAMPLE", "verdict": "SAT", "witness": None})["ok"] is False
    # prob MC claiming UNBOUNDED_PROOF rejected
    assert validate_certificate({"engine": "prob", "primitive": "PROB", "verdict": "VALID",
                                 "claim_type": "UNBOUNDED_PROOF", "bound_or_gap": "COMPLETE(x)",
                                 "witness_check": "PASS"})["ok"] is False
    # OPTIMAL_PROVEN with real gap rejected, tiny gap accepted
    assert validate_certificate({**base, "verdict": "OPTIMAL", "claim_type": "OPTIMAL_PROVEN",
                                 "bound_or_gap": "DUALITY_GAP(0.05)"})["ok"] is False
    assert validate_certificate({**base, "verdict": "OPTIMAL", "claim_type": "OPTIMAL_PROVEN",
                                 "bound_or_gap": "DUALITY_GAP(4.44e-16)"})["ok"] is True


def test_verify_nash_shape_mismatch_returns_error_cert():
    from ra_lib.game import verify_nash, solve_general_sum, solve_zero_sum
    r = verify_nash([[1, 2], [3, 4]], [[1, 2]], [0.5, 0.5], [0.5, 0.5])
    assert r["verdict"] == "ERROR" and r["claim_type"] == "UNKNOWN", r
    assert r["witness_check"].startswith("FAIL")
    r2 = solve_general_sum([[1, 2]], [[1], [2]])
    assert r2["verdict"] == "ERROR", r2
    r3 = solve_zero_sum([])
    assert r3["verdict"] == "ERROR", r3


def test_degenerate_constant_game_bounded():
    from ra_lib.game import solve_general_sum
    r = solve_general_sum([[1, 1], [1, 1]], [[2, 2], [2, 2]])
    assert r["degenerate_supports_skipped"] is True, r
    assert r["claim_type"] == "BOUNDED", r
    assert r["exhaustive"] is False, r


def test_zero_evidence_bayes_error():
    from ra_lib.prob import bayes_posterior
    r = bayes_posterior({"a": 0.5, "b": 0.5}, {"a": 0, "b": 0})
    assert r["verdict"] == "ERROR" and r["claim_type"] == "UNKNOWN", r
    assert r["witness"] is None


def test_probe_uniqueness_string_coercion():
    import z3
    from ra_lib.enrich import probe_uniqueness_z3
    xi = z3.Int("xi")
    yr = z3.Real("yr")
    # unique under string Int witness "5"
    assert probe_uniqueness_z3([xi == 5], {"xi": xi}, {"xi": "5"})["unique"] is True
    # non-unique under string Int "5" within range
    r = probe_uniqueness_z3([xi >= 0, xi <= 10], {"xi": xi}, {"xi": "5"})
    assert r["unique"] is False and r["alt_witness"]["xi"] != 5, r
    # unique Real "3/2"
    assert probe_uniqueness_z3([yr == z3.RealVal("3/2")], {"yr": yr}, {"yr": "3/2"})["unique"] is True
    r2 = probe_uniqueness_z3([yr >= 0, yr <= 10], {"yr": yr}, {"yr": "3/2"})
    assert r2["unique"] is False, r2


def test_explorer_unhashable_and_truncated_reason():
    from ra_lib.explorer import explore_system, TransitionSystem
    bad = TransitionSystem(name="bad", initial_states=lambda: [[1, 2]],
                           transitions=lambda s: [], invariants={})
    r = explore_system(bad)
    assert r["verdict"] == "ERROR", r
    counter = TransitionSystem(name="c", initial_states=lambda: [0],
                               transitions=lambda s: [("inc", s + 1)],
                               invariants={"b": lambda s: s < 1000})
    rb = explore_system(counter, max_depth=3, max_states=100000)
    assert rb["claim_type"] == "BOUNDED" and rb.get("truncated_reason"), rb
    # None coalescing
    rn = explore_system(counter, max_depth=None, max_states=None)
    assert rn["verdict"] in ("UNKNOWN", "ERROR") or rn["claim_type"] == "BOUNDED", rn


def test_diagnose_claim_alignment(tmp_path):
    from ra_lib.diagnose import diagnose_model_file
    from ra_lib.contract import validate_certificate
    # template-like: hard sat, rules conflict -> UNBOUNDED_PROOF with MUS
    src = textwrap.dedent('''
        import z3
        x = z3.Int("x"); y = z3.Int("y")
        META = {"engine": "z3"}
        def build_diagnosis_spec():
            return {"hard": [x + y == 10],
                    "rules": {"r_big_x": ("x>=20", x>=20), "r_big_y": ("y>=20", y>=20),
                              "r_nonneg_x": ("x>=0", x>=0), "r_nonneg_y": ("y>=0", y>=0)},
                    "weights": {"r_big_x": 1, "r_big_y": 1, "r_nonneg_x": 1, "r_nonneg_y": 1}}
    ''')
    p = tmp_path / "diag2.py"; p.write_text(src, encoding="utf-8")
    res = diagnose_model_file(str(p))
    assert res["diagnosis"]["mus"], res
    assert res["claim_type"] == "UNBOUNDED_PROOF", res
    assert validate_certificate(res)["ok"], (res, validate_certificate(res))
    # hard alone unsat -> INFEASIBLE_PREMISES
    src2 = textwrap.dedent('''
        import z3
        x = z3.Int("x")
        META = {"engine": "z3"}
        def build_diagnosis_spec():
            return {"hard": [x > 5, x < 3],
                    "rules": {"r1": ("x>=0", x>=0)},
                    "weights": {"r1": 1}}
    ''')
    p2 = tmp_path / "diag3.py"; p2.write_text(src2, encoding="utf-8")
    res2 = diagnose_model_file(str(p2))
    assert res2["claim_type"] == "INFEASIBLE_PREMISES", res2


def test_runner_certificate_validates(tmp_path):
    from ra_lib.contract import validate_certificate
    from ra_lib.runner import run_model_file
    model = tmp_path / "model.py"; model.write_text(MODEL_SOLVE, encoding="utf-8")
    res = run_model_file(str(model))
    assert validate_certificate(res)["ok"], (res, validate_certificate(res))


def test_cli_bayes_nonexistent_exit_nonzero(tmp_path):
    r = run_ra(["bayes", str(tmp_path / "nope.json"), "--json"])
    assert r.returncode in (1, 3), (r.returncode, r.stdout, r.stderr)


def test_cli_audit_rejected_exit_1(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"engine": "z3", "primitive": "VERIFY", "verdict": "FROB",
                               "claim_type": "WHATEVER", "witness": None, "witness_check": "N/A"}), encoding="utf-8")
    r = run_ra(["audit", str(bad), "--json"])
    assert r.returncode == 1, (r.returncode, r.stdout, r.stderr)
    payload = parse_json_stdout(r.stdout)
    assert payload["ok"] is False


def test_cli_explore_bare(tmp_path):
    ex = tmp_path / "sys.py"; ex.write_text(EXPLORER_SRC, encoding="utf-8")
    r = run_ra(["explore", str(ex), "--json"])
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    payload = parse_json_stdout(r.stdout)
    assert payload["verdict"] == "COUNTEREXAMPLE", payload
