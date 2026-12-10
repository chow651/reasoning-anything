"""12 hard cross-domain benchmarks exercising the real ra_lib solvers.

Each benchmark returns a dict with keys:
  id, name, domain, engine, passed (bool), verdict, claim_type,
  witness_check, time_ms, details (dict)

``run_benchmarks()`` aggregates to:
  total, passed, failed, score_pct, total_time_ms, results

KNOWN BUG (recorded, not hidden): ``ra_lib.engines.z3_optimize_certified``
on a Real strict bound (``x < 5``, maximize ``x``) returns
``claim_type == "OPTIMAL_PROVEN"`` with a witness that attains only
``x = 4.5``.  Z3's optimizer reports the bound as ``5 + -1*epsilon`` and
``_num`` in engines.py coerces that string to ``str`` so
``str(lower) == str(bound)`` is True, then the pinned re-solve checks
``objective == bound_val`` where ``bound_val`` is the epsilon expression,
which is satisfiable (``x = 4.5, epsilon = 0.5``).  So the strict-bound
trap is NOT detected for Real arithmetic.  B12 Gate 2 asserts the true
expected behaviour (``BOUND_NOT_ATTAINED``) and therefore currently
FAILS, surfacing this bug for a clean fix in ra_lib.  The integer form
``[x < 5]`` over Int *is* correctly OPTIMAL_PROVEN at 4, so the task's
literal ``[x < 5]`` wording is ambiguous about sort; B12 uses Real to
exercise the intended gate and documents the discrepancy here and in
the returned details.

BUG 2 (found via tests/test_ra.py CLI tests): ``ra_lib.cli.cmd_explore``
passes ``args.max_depth=None, args.max_states=None`` (argparse defaults)
into ``explore_file`` -> ``explore_system``, where ``depth >= max_depth``
raises ``TypeError: '>=' not supported between instances of 'int' and
'NoneType'``.  So bare ``ra explore FILE`` always returns ERROR; only
``--max-depth/--max-states`` explicit invocations work.  Fix belongs in
ra_lib (default the parser to 50/100000 or coerce None in cmd_explore).
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BUG_NOTES: list[str] = []


def _entry(bid, name, domain, engine, fn):
    t0 = time.perf_counter()
    try:
        r = fn()
        passed = bool(r.get("_passed"))
        details = {k: v for k, v in r.items() if not k.startswith("_")}
        verdict = str(r.get("verdict", ""))
        claim = str(r.get("claim_type", ""))
        wc = str(r.get("witness_check", "N/A"))
        if r.get("_error"):
            details["error"] = r["_error"]
    except Exception as exc:  # noqa: BLE001
        import traceback
        passed = False
        verdict, claim, wc = "ERROR", "UNKNOWN", "FAIL"
        details = {"error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()[-3000:]}
    ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return {
        "id": bid, "name": name, "domain": domain, "engine": engine,
        "passed": passed, "verdict": verdict, "claim_type": claim,
        "witness_check": wc, "time_ms": ms, "details": details,
    }


# ---------------------------------------------------------------- B01
def b01_nurse_roster():
    from ortools.sat.python import cp_model
    from ra_lib.engines import solve_cpsat

    NURSES, DAYS, SHIFTS = 20, 14, 3  # Day, Evening, Night
    # seeded pseudo-random preferences (deterministic, plain python)
    pref = {}
    seed = 12345
    def rnd():
        nonlocal seed
        seed = (1103515245 * seed + 12345) % (2**31)
        return seed
    for n in range(NURSES):
        for d in range(DAYS):
            # preferred shift per nurse-day (deterministic)
            pref[(n, d)] = rnd() % SHIFTS

    model = cp_model.CpModel()
    x = {(n, d, s): model.NewBoolVar(f"x_{n}_{d}_{s}") for n in range(NURSES) for d in range(DAYS) for s in range(SHIFTS)}
    # each nurse-day: at most one shift (work or off)
    for n in range(NURSES):
        for d in range(DAYS):
            model.Add(sum(x[n, d, s] for s in range(SHIFTS)) <= 1)
    # coverage: Day>=3, Evening>=2, Night>=2 each day
    cover_min = [3, 2, 2]
    for d in range(DAYS):
        for s in range(SHIFTS):
            model.Add(sum(x[n, d, s] for n in range(NURSES)) >= cover_min[s])
    # no Night -> Day next day
    for n in range(NURSES):
        for d in range(DAYS - 1):
            model.Add(x[n, d, 2] + x[n, d + 1, 0] <= 1)
    # max nights per nurse <= 4
    for n in range(NURSES):
        model.Add(sum(x[n, d, 2] for d in range(DAYS)) <= 4)
    # soft preferences: penalty 1 per deviation from preferred shift when working
    pen_terms = []
    for n in range(NURSES):
        for d in range(DAYS):
            for s in range(SHIFTS):
                if s != pref[(n, d)]:
                    pen_terms.append(x[n, d, s])
    model.Minimize(sum(pen_terms))

    res = solve_cpsat(model, timeout_s=2.8, workers=8, seed=42)
    solver = res["solver"]
    ok_solver = res["status"] in ("OPTIMAL", "FEASIBLE")
    gap = res.get("gap_pct")
    gap_ok = (res["status"] == "OPTIMAL") or (gap is not None and gap <= 5.0)

    # independent plain-Python check
    roster = {}
    if ok_solver:
        for n in range(NURSES):
            for d in range(DAYS):
                roster.setdefault(n, [])
                assigned = None
                for s in range(SHIFTS):
                    if solver.Value(x[n, d, s]):
                        assigned = s
                roster[n].append(assigned)
    fails = []
    if not ok_solver:
        fails.append(f"solver status {res['status']}")
    if roster:
        for d in range(DAYS):
            for s in range(SHIFTS):
                cnt = sum(1 for n in range(NURSES) if roster[n][d] == s)
                if cnt < cover_min[s]:
                    fails.append(f"day {d} shift {s} coverage {cnt} < {cover_min[s]}")
        for n in range(NURSES):
            nights = sum(1 for v in roster[n] if v == 2)
            if nights > 4:
                fails.append(f"nurse {n} nights {nights} > 4")
            for d in range(DAYS - 1):
                if roster[n][d] == 2 and roster[n][d + 1] == 0:
                    fails.append(f"nurse {n} Night->Day at {d}")
        # at most one shift per nurse-day is structural in roster extraction
        # verify objective matches plain-python penalty count
        plain_obj = sum(1 for n in range(NURSES) for d in range(DAYS)
                        if roster[n][d] is not None and roster[n][d] != pref[(n, d)])
        if res.get("objective") is not None and int(res["objective"]) != plain_obj:
            fails.append(f"objective mismatch solver={res['objective']} plain={plain_obj}")
    else:
        plain_obj = None

    passed = ok_solver and gap_ok and not fails
    return {
        "_passed": passed,
        "verdict": res.get("verdict", "UNKNOWN"),
        "claim_type": res.get("claim_type", "UNKNOWN"),
        "witness_check": "PASS" if (roster and not fails) else ("FAIL: " + "; ".join(fails[:5])),
        "status": res.get("status"), "objective": res.get("objective"),
        "best_bound": res.get("best_bound"), "gap_pct": gap,
        "plain_objective": plain_obj,
        "coverage_min": cover_min,
        "failures": fails[:10],
    }


# ---------------------------------------------------------------- B02
def b02_bv_wraparound():
    import z3
    from ra_lib.engines import make_z3_solver

    c = z3.BitVec("c", 16)
    step = z3.BitVec("step", 16)
    s = make_z3_solver()
    s.add(z3.ULE(c, z3.BitVecVal(65500, 16)))
    s.add(z3.Not(z3.UGE(c + step, c)))  # claim: c+step >= c (unsigned)
    # keep step positive-ish to avoid trivial step=0xFFFF with c small? still genuine wrap
    res = s.check()
    if res != z3.sat:
        return {"_passed": False, "verdict": "UNKNOWN", "claim_type": "UNKNOWN",
                "witness_check": "FAIL", "solver": str(res)}
    m = s.model()
    cv = m.eval(c, model_completion=True).as_long()
    sv = m.eval(step, model_completion=True).as_long()
    wrapped = (cv + sv) & 0xFFFF
    guard_ok = cv <= 65500
    wrap_ok = wrapped < cv
    plain_ok = guard_ok and wrap_ok and sv != 0
    return {
        "_passed": plain_ok,
        "verdict": "COUNTEREXAMPLE", "claim_type": "COUNTEREXAMPLE",
        "witness_check": "PASS" if plain_ok else "FAIL",
        "c": cv, "step": sv, "wrapped": wrapped,
        "guard_c_le_65500": guard_ok, "wraps": bool(wrap_ok),
    }


# ---------------------------------------------------------------- B03
def b03_access_policy():
    import clingo

    PROGRAM = """
    permit(U) :- user(U), role_permit(U), not deny(U).
    permit(U) :- emergency, user(U), not quarantined(U).
    deny(U) :- blacklisted(U), not permit(U).
    % blacklist denies overriding role permit, unless emergency
    deny(U) :- blacklisted(U), emergency, not quarantined(U), permit(U), not override(U).
    % The core rules above need careful formulation; use explicit priority:
    """
    # Explicit clear formulation (see details): emergency wins, quarantine blocks emergency.
    prog = """
    user(alice). user(bob). user(carol). user(dave).
    role_permit(alice). role_permit(bob).
    blacklisted(bob). blacklisted(carol).
    quarantined(carol).
    emergency.
    permit(U) :- user(U), role_permit(U), not blacklisted(U).
    permit(U) :- user(U), blacklisted(U), emergency, not quarantined(U).
    permit(U) :- user(U), role_permit(U), emergency, not quarantined(U).
    deny(U) :- user(U), not permit(U).
    """
    # Expected: alice permit (role, not blacklisted), bob permit (emergency overrides blacklist),
    # carol deny (emergency but quarantined), dave deny (no role, not blacklisted but no emergency-permit path? )
    # dave: user, not role, not blacklisted -> no permit rule fires -> deny. Good.
    expected = {"alice": "permit", "bob": "permit", "carol": "deny", "dave": "deny"}

    def solve(extra_facts: str) -> set[str]:
        ctl = clingo.Control(["--warn=none"])
        ctl.add("base", [], prog)
        if extra_facts:
            ctl.add("base", [], extra_facts)
        ctl.ground([("base", [])])
        out: set[str] = set()
        def on_model(m):
            for atom in m.symbols(atoms=True):
                s = str(atom)
                if s.startswith("permit(") or s.startswith("deny("):
                    out.add(s)
        ctl.solve(on_model=on_model)
        return out

    atoms = solve("")
    got = {}
    ok = True
    fails = []
    for u, exp in expected.items():
        if f"permit({u})" in atoms and exp == "permit":
            got[u] = "permit"
        elif f"deny({u})" in atoms and exp == "deny":
            got[u] = "deny"
        else:
            got[u] = f"other:{sorted(a for a in atoms if u in a)}"
            ok = False
            fails.append(f"{u}: expected {exp}, atoms={sorted(atoms)}")
    # additional profile: without emergency, bob must be denied (blacklist overrides role)
    prog_no_em = prog.replace("emergency.", "")
    ctl = clingo.Control(["--warn=none"])
    ctl.add("base", [], prog_no_em)
    ctl.ground([("base", [])])
    atoms2: set[str] = set()
    ctl.solve(on_model=lambda m: [atoms2.add(str(a)) for a in m.symbols(atoms=True) if str(a).startswith(("permit(", "deny("))])
    bob_no_em_ok = "deny(bob)" in atoms2 and "permit(bob)" not in atoms2
    alice_no_em_ok = "permit(alice)" in atoms2
    ok = ok and bob_no_em_ok and alice_no_em_ok
    if not bob_no_em_ok:
        fails.append(f"no-emergency bob expected deny, atoms={sorted(atoms2)}")
    return {
        "_passed": ok,
        "verdict": "SAT" if ok else "UNKNOWN",
        "claim_type": "FEASIBLE_ONLY",
        "witness_check": "PASS" if ok else "FAIL: " + "; ".join(fails),
        "decisions": got, "expected": expected,
        "no_emergency_atoms": sorted(atoms2),
        "failures": fails,
    }


# ---------------------------------------------------------------- B04
def b04_sympy_identity():
    import sympy as sp

    n = sp.Symbol("n")
    lhs = 1 / (n * (n + 1))
    rhs = 1 / n - 1 / (n + 1)
    diff = sp.simplify(lhs - rhs)
    identity_ok = diff == 0
    domain_ok = True  # guard is n != 0 and n != -1; simplify with assumptions check via substitution excluding poles
    # numeric spot checks at exact rationals away from poles
    for val in [sp.Rational(1, 3), sp.Rational(7, 1), sp.Rational(-5, 2)]:
        if sp.simplify(lhs.subs(n, val) - rhs.subs(n, val)) != 0:
            domain_ok = False
    x = sp.Symbol("x", real=True)
    eps = sp.Rational(1, 10**12)
    near = (x**2 + eps) - x**2
    near_simplified = sp.simplify(near)
    near_is_nonzero = near_simplified == eps and near_simplified != 0
    passed = identity_ok and domain_ok and near_is_nonzero
    return {
        "_passed": passed,
        "verdict": "VALID" if passed else "UNKNOWN",
        "claim_type": "UNBOUNDED_PROOF" if passed else "UNKNOWN",
        "witness_check": "PASS" if passed else "FAIL",
        "simplified_diff": str(diff),
        "domain_guard": "n != 0 and n != -1",
        "near_identity_diff": str(near_simplified),
        "near_identity_is_false": bool(near_is_nonzero),
    }


# ---------------------------------------------------------------- B05
def _buggy_mutex_system():
    from ra_lib.explorer import TransitionSystem
    # state: (pc0, pc1, flag) pc in {0 idle,1 checked,2 in_cs,3 done}, flag in {0,1}
    def transitions(state):
        # pc: 0 idle, 1 checked-flag-was-0 (snapshot in pc, not re-read), 2 in_cs, 3 done
        # flag stored in state is the shared flag; p_i_check snapshots its value:
        # if it saw 1 (other holds), pc stays 0? Model snapshot: checked-false goes to
        # a waiting pc=4. To keep the classic race we only need: both check while flag=0,
        # both set+enter. state flag is set by set_enter; the bug is that set_enter
        # does NOT re-read flag (it acts on the stale check).
        a, b, flag = state
        out = []
        pcs = [a, b]
        for i in (0, 1):
            pc = pcs[i]
            if pc == 0:
                # read shared flag: if 0 -> checked (1); if 1 -> stay idle (no transition modelled as self? omit)
                if flag == 0:
                    out.append((f"p{i}_check", tuple(pcs[j] if j != i else 1 for j in (0, 1)) + (flag,)))
            elif pc == 1:
                # BUG: enters CS and sets flag WITHOUT re-reading flag (stale check)
                out.append((f"p{i}_set_enter", tuple(pcs[j] if j != i else 2 for j in (0, 1)) + (1,)))
            elif pc == 2:
                out.append((f"p{i}_exit", tuple(pcs[j] if j != i else 3 for j in (0, 1)) + (0,)))
            elif pc == 3:
                out.append((f"p{i}_reset", tuple(pcs[j] if j != i else 0 for j in (0, 1)) + (flag,)))
        return out
    def mutex_ok(state):
        a, b, _flag = state
        return not (a == 2 and b == 2)
    return TransitionSystem(
        name="buggy_mutex", initial_states=lambda: [(0, 0, 0)],
        transitions=transitions, invariants={"mutex": mutex_ok},
        is_terminal=lambda s: False,
    )


def _atomic_mutex_system():
    from ra_lib.explorer import TransitionSystem
    def transitions(state):
        a, b, lock = state
        out = []
        pcs = [a, b]
        for i in (0, 1):
            pc = pcs[i]
            if pc == 0:
                if lock == 0:
                    out.append((f"p{i}_cas", tuple(pcs[j] if j != i else 2 for j in (0, 1)) + (1,)))
            elif pc == 2:
                out.append((f"p{i}_release", tuple(pcs[j] if j != i else 3 for j in (0, 1)) + (0,)))
            elif pc == 3:
                out.append((f"p{i}_reset", tuple(pcs[j] if j != i else 0 for j in (0, 1)) + (lock,)))
        return out
    def mutex_ok(state):
        a, b, _l = state
        return not (a == 2 and b == 2)
    def lock_consistent(state):
        a, b, lock = state
        in_cs = (a == 2) or (b == 2)
        return (lock == 1) == in_cs or (in_cs and lock == 1)
    return TransitionSystem(
        name="atomic_mutex", initial_states=lambda: [(0, 0, 0)],
        transitions=transitions, invariants={"mutex": mutex_ok, "lock_consistent": lock_consistent},
        is_terminal=lambda s: False,
    )


def b05_mutex_race():
    from ra_lib.explorer import explore_system
    buggy = explore_system(_buggy_mutex_system())
    atomic = explore_system(_atomic_mutex_system())
    buggy_ok = (buggy.get("verdict") == "COUNTEREXAMPLE" and buggy.get("witness_check") == "PASS"
                and buggy.get("claim_type") == "COUNTEREXAMPLE")
    # atomic: complete exploration; note reset loop means state space finite (pcs cycle, lock) -> COMPLETE
    atomic_ok = (atomic.get("complete") is True and atomic.get("claim_type") == "UNBOUNDED_PROOF"
                 and atomic.get("verdict") == "VALID")
    passed = buggy_ok and atomic_ok
    trace = buggy.get("witness") or []
    return {
        "_passed": passed,
        "verdict": buggy.get("verdict", ""),
        "claim_type": buggy.get("claim_type", ""),
        "witness_check": buggy.get("witness_check", ""),
        "buggy_verdict": buggy.get("verdict"), "buggy_claim_type": buggy.get("claim_type"),
        "buggy_witness_check": buggy.get("witness_check"),
        "buggy_trace_len": len(trace) if isinstance(trace, list) else None,
        "buggy_violation": buggy.get("violation"),
        "atomic_verdict": atomic.get("verdict"), "atomic_claim_type": atomic.get("claim_type"),
        "atomic_complete": atomic.get("complete"), "atomic_bound": atomic.get("bound_or_gap"),
        "atomic_states_explored": atomic.get("states_explored"),
    }


# ---------------------------------------------------------------- B06
def b06_bayes_decision():
    from fractions import Fraction
    from ra_lib.prob import bayes_posterior, decision_analysis

    post = bayes_posterior({"disease": 0.01, "healthy": 0.99}, {"disease": 0.99, "healthy": 0.05})
    exact = post.get("posterior_exact", {})
    post_ok = exact.get("disease") == "1/6" and abs(post["posterior"]["disease"] - 1 / 6) < 1e-12
    # plain python exact check
    plain = Fraction(99, 100) * Fraction(1, 100) / (Fraction(99, 100) * Fraction(1, 100) + Fraction(5, 100) * Fraction(99, 100))
    plain_ok = plain == Fraction(1, 6)

    dec = decision_analysis(
        {"disease": 0.01, "healthy": 0.99},
        {"Treat": {"disease": 100, "healthy": -20}, "NoTreat": {"disease": -100, "healthy": 0}},
        {"disease": {"+": 0.99, "-": 0.01}, "healthy": {"+": 0.05, "-": 0.95}},
    )
    evpi, evsi = dec.get("evpi"), dec.get("evsi")
    thr = dec.get("decision_threshold") or {}
    # exact threshold: Treat EV = p*100+(1-p)*(-20); NoTreat = p*(-100). Equal: 120p-20 = -100p -> p=20/220=1/11
    expected_pstar = 1 / 11
    thr_ok = thr.get("p_star") is not None and abs(thr["p_star"] - expected_pstar) < 1e-9
    ev_ok = (evpi is not None and evpi > 0 and evsi is not None and 0 < evsi <= evpi + 1e-12)
    passed = post_ok and plain_ok and thr_ok and ev_ok
    return {
        "_passed": passed,
        "verdict": dec.get("verdict", ""), "claim_type": dec.get("claim_type", ""),
        "witness_check": "PASS" if passed else "FAIL",
        "posterior_exact": exact, "plain_posterior": f"{plain.numerator}/{plain.denominator}",
        "evpi": evpi, "evsi": evsi, "decision_threshold": thr,
        "expected_p_star": expected_pstar,
    }


# ---------------------------------------------------------------- B07
GAME_A = [[0.0, -1.0, 2.0], [2.0, 0.0, -1.0], [-1.0, 2.0, 0.0]]
GAME_B = [[0.0, 2.0, -1.0], [-2.0, 0.0, 3.0], [1.0, -3.0, 0.0]]


def b07_general_sum():
    from ra_lib.game import solve_general_sum, verify_nash
    sol = solve_general_sum(GAME_A, GAME_B)
    eqs = sol.get("equilibria") or []
    mixed = [e for e in eqs if e.get("type") == "mixed"]
    ok = bool(mixed)
    best = None
    if mixed:
        e = mixed[0]
        v = verify_nash(GAME_A, GAME_B, e["row_mix"], e["col_mix"], tol=1e-7)
        maxdev = max(v.get("row_max_deviation", 9), v.get("col_max_deviation", 9))
        best = {"row_mix": e["row_mix"], "col_mix": e["col_mix"], "max_deviation": maxdev, "is_nash": v.get("is_nash")}
        ok = ok and bool(v.get("is_nash")) and maxdev <= 1e-7
    uni = verify_nash(GAME_A, GAME_B, [1/3, 1/3, 1/3], [1/3, 1/3, 1/3])
    uniform_rejected = uni.get("is_nash") is False
    pure_count = sol.get("pure_equilibria_count")
    passed = ok and uniform_rejected and (pure_count == 0)
    return {
        "_passed": passed,
        "verdict": sol.get("verdict", ""), "claim_type": sol.get("claim_type", ""),
        "witness_check": "PASS" if best and best["is_nash"] else "FAIL",
        "equilibrium": best, "n_equilibria": len(eqs), "pure_count": pure_count,
        "mixed_count": sol.get("mixed_equilibria_count"),
        "uniform_is_nash": uni.get("is_nash"),
        "uniform_max_deviation": max(uni.get("row_max_deviation", 0), uni.get("col_max_deviation", 0)),
    }


# ---------------------------------------------------------------- B08
def b08_causal():
    from ra_lib.causal import analyze_backdoor
    rA = analyze_backdoor([("U", "X"), ("U", "Y"), ("X", "M"), ("M", "Y"), ("X", "C"), ("Y", "C")],
                          "X", "Y", unobserved=["U"])
    rB = analyze_backdoor([("Z", "X"), ("Z", "Y"), ("X", "M"), ("M", "Y"), ("X", "C"), ("Y", "C")],
                          "X", "Y")
    pathsA = rA.get("unblocked_backdoor_paths") or []
    names_U = any("U" in p for p in pathsA)
    okA = (rA.get("identifiable") is False and rA.get("verdict") == "NOT_IDENTIFIABLE"
           and rA.get("claim_type") == "NOT_IDENTIFIABLE" and names_U)
    okB = (rB.get("identifiable") is True and rB.get("minimal_adjustment_sets") == [["Z"]])
    passed = okA and okB
    return {
        "_passed": passed,
        "verdict": rB.get("verdict", ""), "claim_type": rB.get("claim_type", ""),
        "witness_check": "PASS" if passed else "FAIL",
        "graphA": {"identifiable": rA.get("identifiable"), "verdict": rA.get("verdict"),
                   "claim_type": rA.get("claim_type"), "unblocked": pathsA},
        "graphB": {"identifiable": rB.get("identifiable"), "minimal": rB.get("minimal_adjustment_sets")},
    }


# ---------------------------------------------------------------- B09
def b09_milp():
    import numpy as np
    from scipy.optimize import milp, LinearConstraint, Bounds

    # vars: y1,y2 (binary open), p1,p2 (continuous production >=0)
    # costs: fixed 500,300 ; variable 10,15 ; demand p1+p2>=100 ; p1<=80*y1 ; p2<=80*y2 ; p1<=60, p2<=60 (redundant w/ y caps)
    c = np.array([500.0, 300.0, 10.0, 15.0])
    integrality = np.array([1, 1, 0, 0])
    # constraints as A x >= lb, <= ub via LinearConstraint
    A = np.array([
        [0, 0, 1, 1],      # demand
        [-80, 0, 1, 0],    # p1 -80 y1 <=0
        [0, -80, 0, 1],    # p2 -80 y2 <=0
    ], dtype=float)
    lc = LinearConstraint(A, lb=np.array([100.0, -np.inf, -np.inf]), ub=np.array([np.inf, 0.0, 0.0]))
    bounds = Bounds(lb=np.array([0, 0, 0, 0], dtype=float), ub=np.array([1, 1, 10**6, 10**6], dtype=float))
    res = milp(c=c, integrality=integrality, bounds=bounds, constraints=lc)
    ok_status = res.success and res.x is not None
    fails = []
    xv = res.x if ok_status else None
    if ok_status:
        y1, y2, p1, p2 = [float(v) for v in xv]
        if abs(y1 - round(y1)) > 1e-6 or abs(y2 - round(y2)) > 1e-6:
            fails.append("binary vars not integral")
        if p1 + p2 < 100 - 1e-6:
            fails.append("demand violated")
        if p1 > 80 * y1 + 1e-6:
            fails.append("cap1 violated")
        if p2 > 80 * y2 + 1e-6:
            fails.append("cap2 violated")
        plain_cost = 500 * round(y1) + 300 * round(y2) + 10 * p1 + 15 * p2
        if abs(plain_cost - float(res.fun)) > 1e-4:
            fails.append(f"cost mismatch plain={plain_cost} scipy={res.fun}")
        # optimality sanity: cheaper single-facility alternatives?
        # facility1 alone: 80 <100 infeasible. facility2 alone: 80<100 infeasible. So both open, p1=80,p2=20 cheapest: 800+10*80+15*20=1900
        if abs(float(res.fun) - 1900.0) > 1e-4:
            fails.append(f"expected optimal 1900, got {res.fun} x={list(xv)}")
    passed = ok_status and not fails
    return {
        "_passed": passed,
        "verdict": "OPTIMAL" if passed else "UNKNOWN",
        "claim_type": "OPTIMAL_PROVEN" if passed else "UNKNOWN",
        "witness_check": "PASS" if passed else ("FAIL: " + "; ".join(fails)),
        "x": [float(v) for v in xv] if xv is not None else None,
        "objective": float(res.fun) if ok_status else None,
        "status": int(res.status) if hasattr(res, "status") else None,
        "message": str(getattr(res, "message", "")),
        "failures": fails,
    }


# ---------------------------------------------------------------- B10/B11 helpers
def _b10_rules():
    import z3
    x = z3.Int("x"); y = z3.Int("y")
    rules = {
        "r1": x >= 0,
        "r2": y >= x + 1,
        "r3": y <= 0,
        "r4": x <= 100,
        "r5": y <= 1000,
    }
    # pairwise: r1+r2 sat (x=0,y=1); r1+r3 sat (x=0,y=0); r2+r3 sat (x=-1,y=0). Joint: y>=x+1>=1 and y<=0 UNSAT.
    return x, y, rules


def b10_mus_mcs():
    import z3
    from ra_lib.diagnose import compute_mus_z3, compute_mcs_z3
    from ra_lib.engines import make_z3_solver
    _x, _y, rules = _b10_rules()
    mus_res = compute_mus_z3([], rules)
    mus = sorted(mus_res.get("mus") or [])
    weights = {"r1": 10, "r2": 2, "r3": 5, "r4": 1, "r5": 1}
    mcs_res = compute_mcs_z3([], rules, weights=weights)
    ranked = mcs_res.get("mcs_ranked") or []

    def check_sat(subset):
        s = make_z3_solver()
        for r in subset:
            s.add(rules[r])
        return s.check()

    pairwise_ok = all(check_sat([a, b]) == z3.sat for a in ("r1", "r2", "r3") for b in ("r1", "r2", "r3") if a < b)
    joint_unsat = check_sat(["r1", "r2", "r3"]) == z3.unsat
    mus_ok = mus == ["r1", "r2", "r3"] and mus_res.get("status") == "UNSAT"
    mcs_ok = bool(ranked) and sorted(ranked[0].get("mcs") or []) == ["r2"] and abs(ranked[0].get("cost", 999) - 2) < 1e-9
    # verify repaired witness plainly
    wit = ranked[0].get("witness") if ranked else None
    wit_ok = False
    if isinstance(wit, dict) and "x" in wit and "y" in wit:
        # remaining rules after removing r2: r1,r3,r4,r5
        wit_ok = (wit["x"] >= 0 and wit["y"] <= 0 and wit["x"] <= 100 and wit["y"] <= 1000)
    passed = bool(pairwise_ok and joint_unsat and mus_ok and mcs_ok and wit_ok)
    return {
        "_passed": passed,
        "verdict": "UNSAT" if mus_ok else "UNKNOWN",
        "claim_type": "INFEASIBLE_PREMISES" if mus_ok else "UNKNOWN",
        "witness_check": "PASS" if wit_ok else "FAIL",
        "mus": mus, "raw_core": mus_res.get("raw_core"),
        "mcs_ranked": [{"mcs": e.get("mcs"), "cost": e.get("cost"), "size": e.get("size")} for e in ranked],
        "pairwise_sat": bool(pairwise_ok), "joint_unsat": bool(joint_unsat),
        "repaired_witness": wit,
    }


def b11_uniqueness_cimp():
    import z3
    from ra_lib.enrich import probe_uniqueness_z3, c_imp_sensitivity_matrix

    a = z3.Int("a"); b = z3.Int("b")
    constraints = [a + b == 10, a >= 0, b >= 0]
    witness = {"a": 3, "b": 7}
    uniq = probe_uniqueness_z3(constraints, {"a": a, "b": b}, witness)
    alt = uniq.get("alt_witness") or {}
    alt_differs = bool(alt) and alt != witness
    alt_valid = alt.get("a", -1) + alt.get("b", -2) == 10 and alt.get("a", -1) >= 0 and alt.get("b", -2) >= 0

    def solve_fn(active):
        active = list(active or [])
        # imp_flip changes verdict AND adds a contradictory constraint effect
        if "imp_flip" in active:
            return {"verdict": "UNSAT", "value": None, "claim_type": "UNKNOWN"}
        return {"verdict": "SAT", "value": 10, "claim_type": "FEASIBLE_ONLY"}

    mat = c_imp_sensitivity_matrix(solve_fn, ["imp_silent", "imp_flip"],
                                   {"imp_silent": "redundant bound x<=1000", "imp_flip": "a must equal 999"})
    rows = {r["id"]: r["classification"] for r in mat.get("rows") or []}
    cls_ok = rows.get("imp_silent") == "INVARIANT" and rows.get("imp_flip") in ("FLIPS_VERDICT", "CHANGES_OUTPUT")
    passed = (uniq.get("unique") is False and alt_differs and alt_valid and cls_ok)
    return {
        "_passed": passed,
        "verdict": "SAT" if uniq.get("unique") is False else "UNKNOWN",
        "claim_type": "FEASIBLE_ONLY",
        "witness_check": "PASS" if alt_valid else "FAIL",
        "unique": uniq.get("unique"), "witness": witness, "alt_witness": alt,
        "c_imp_rows": mat.get("rows"), "classifications": rows,
    }


# ---------------------------------------------------------------- B12
def b12_safety_gates():
    import tempfile
    from pathlib import Path as _P
    import z3
    from ra_lib.contract import validate_certificate
    from ra_lib.engines import z3_verify_with_premise_check, z3_optimize_certified
    from ra_lib.runner import run_model_file

    fails = []
    details = {}

    # Gate 1: vacuity
    x = z3.Int("x")
    g1 = z3_verify_with_premise_check([x > 5, x < 3], x > 0)
    details["gate1"] = {k: g1.get(k) for k in ("verdict", "claim_type", "status")}
    if g1.get("verdict") != "INFEASIBLE_PREMISES":
        fails.append(f"gate1 verdict={g1.get('verdict')}")

    # Gate 2: strict bound. Int form attains 4 (correctly proven). Real form must be BOUND_NOT_ATTAINED.
    xr = z3.Real("x")
    g2r = z3_optimize_certified([xr < 5], xr, direction="max")
    details["gate2_real"] = {k: str(g2r.get(k)) for k in ("verdict", "claim_type", "bound", "reason")}
    # Assert TRUE expected behaviour for the Real strict bound:
    if g2r.get("claim_type") != "BOUND_NOT_ATTAINED":
        fails.append(
            f"gate2_real claim_type={g2r.get('claim_type')} bound={g2r.get('bound')} (BUG in ra_lib.engines.z3_optimize_certified: epsilon bound misread as attained; see suite docstring)")
        BUG_NOTES.append("B12 Gate2 Real strict bound reported OPTIMAL_PROVEN instead of BOUND_NOT_ATTAINED (engines.z3_optimize_certified epsilon handling).")
    xi = z3.Int("y")
    g2i = z3_optimize_certified([xi < 5], xi, direction="max")
    details["gate2_int"] = {k: str(g2i.get(k)) for k in ("verdict", "claim_type", "bound")}
    if not (g2i.get("claim_type") == "OPTIMAL_PROVEN" and g2i.get("bound") == 4):
        fails.append(f"gate2_int claim={g2i.get('claim_type')} bound={g2i.get('bound')}")

    # Gate 3: buggy witness through runner -> WITNESS_MISMATCH
    buggy_src = '''
META = {"engine": "z3", "primitive": "VERIFY", "timeout_s": 5}
ASSUMPTIONS = []
def solve(active_c_imp=None, timeout_s=5, seed=42):
    return {"verdict": "SAT", "claim_type": "FEASIBLE_ONLY", "witness": {"x": 999}, "summary": "buggy"}
def check_witness(wit, active_c_imp=None):
    try:
        ok = isinstance(wit, dict) and 0 <= wit.get("x", -1) <= 10
    except Exception:
        ok = False
    return (bool(ok), [] if ok else ["x out of range"])
'''
    # spec: valid witness would be x in [0,10]; solve returns 999 -> mismatch
    with tempfile.TemporaryDirectory() as td:
        p = _P(td) / "buggy_model.py"
        p.write_text(buggy_src, encoding="utf-8")
        res = run_model_file(str(p))
    details["gate3"] = {"verdict": res.get("verdict"), "witness_check": res.get("witness_check")}
    if res.get("verdict") != "WITNESS_MISMATCH":
        fails.append(f"gate3 verdict={res.get('verdict')} witness_check={res.get('witness_check')}")

    # Gate 4: forged cert
    forged = {
        "engine": "z3", "primitive": "VERIFY", "verdict": "VALID",
        "claim_type": "UNBOUNDED_PROOF", "bound_or_gap": "BOUNDED(k=5)",
        "witness": None, "witness_check": "N/A", "assumptions": [],
        "diagnosis": None, "enrichment": None, "non_vacuity": None,
        "budgets": {}, "audit_checks": [], "summary": "forged",
    }
    v = validate_certificate(forged)
    details["gate4"] = v
    if v.get("ok") is not False or not v.get("errors"):
        fails.append(f"gate4 forged cert not rejected: {v}")

    passed = not fails
    return {
        "_passed": passed,
        "verdict": "VALID" if passed else "UNKNOWN",
        "claim_type": "INFEASIBLE_PREMISES" if False else ("BOUND_NOT_ATTAINED" if passed else "UNKNOWN"),
        "witness_check": "PASS" if passed else "FAIL: " + "; ".join(fails),
        "gates": details, "failures": fails,
        "bug_notes": list(BUG_NOTES),
    }


BENCHMARKS = [
    ("B01", "Nurse Rostering", "operations-research", "ortools-cpsat", b01_nurse_roster),
    ("B02", "Bitwise Counter Wraparound", "arithmetic-safety", "z3-qf_bv", b02_bv_wraparound),
    ("B03", "Non-Monotonic Access Policy", "logic", "clingo-asp", b03_access_policy),
    ("B04", "Exact Symbolic Identity", "algebra", "sympy", b04_sympy_identity),
    ("B05", "Mutex Race vs Atomic Mutex", "concurrency", "explorer-bfs", b05_mutex_race),
    ("B06", "Base-Rate Trap + EVPI/EVSI", "probability", "prob-bayes", b06_bayes_decision),
    ("B07", "Asymmetric General-Sum Nash", "game-theory", "game-support-enumeration", b07_general_sum),
    ("B08", "Confounded vs Backdoor Causal", "causality", "causal-backdoor", b08_causal),
    ("B09", "Mixed-Integer Blending MILP", "operations-research", "scipy-highs-milp", b09_milp),
    ("B10", "Pairwise-Consistent MUS/MCS", "diagnosis", "z3-mus-mcs", b10_mus_mcs),
    ("B11", "Uniqueness & C_imp Flip", "enrichment", "z3-enrich", b11_uniqueness_cimp),
    ("B12", "F1-F4 Mechanical Safety Gates", "audit", "contract+engines+runner", b12_safety_gates),
]


def run_benchmarks() -> dict:
    t0 = time.perf_counter()
    results = [_entry(bid, name, domain, engine, fn) for bid, name, domain, engine, fn in BENCHMARKS]
    total_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    passed = sum(1 for r in results if r["passed"])
    failed = len(results) - passed
    return {
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "score_pct": round(100.0 * passed / len(results), 3) if results else 0.0,
        "total_time_ms": total_ms,
        "results": results,
        "bug_notes": list(BUG_NOTES),
        # CLI _emit reads these for non-json mode:
        "verdict": "OPTIMAL" if failed == 0 else "UNKNOWN",
        "claim_type": "OPTIMAL_PROVEN" if failed == 0 else "UNKNOWN",
        "engine": "benchmarks",
        "primitive": "BENCH",
        "witness_check": "PASS" if failed == 0 else "FAIL",
        "summary": f"{passed}/{len(results)} benchmarks passed in {total_ms} ms.",
    }


if __name__ == "__main__":
    import json
    print(json.dumps(run_benchmarks(), indent=2, ensure_ascii=False, default=str))
