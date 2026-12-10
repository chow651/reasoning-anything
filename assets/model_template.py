"""Model template: copy, rename, then fill in the four blocks.

A model file is a plain Python module the runner executes. It must expose:

- META:           {name, primitive, engine, timeout_s, seed}
- VARS:           variable table (name / type / domain / source)
- ASSUMPTIONS:    [{id, nl, kind, active}]   kind in C_exp | C_imp | premise | invariant
- solve(...):     -> {verdict, claim_type, witness, bound, reason, ...}
- check_witness(witness, active_c_imp=None) -> (bool, [failures])
                  PLAIN PYTHON ONLY. This is the independent dual encoding
                  of the constraints; it must not trust any solver.
- non_vacuity_cases(): known pass/fail vectors fed through check_witness
                  by the runner (catches vacuous or inverted checkers).
- build_diagnosis_spec(): {hard, rules: {id: (nl, z3_expr)}, weights}
                  used by `ra diagnose`.

Optional hooks: C_IMP_IDS (ids for the flip matrix), enrich(result),
probe_uniqueness(witness), solve_with_params(params), solve_with_bound(x),
PARAM_SWEEP / PARETO dicts.

Runnable example below: pick integers x, y with x + y == S, maximize x.
Two implicit assumptions (C_imp) are declared:
- "nonneg":       x >= 0 and y >= 0
- "x_at_least_y": x >= y
The verdict flips when both are off (x unbounded), which the flip matrix shows.
"""

from __future__ import annotations

META = {
    "name": "template_pick",
    "primitive": "OPTIMIZE",
    "engine": "z3",
    "timeout_s": 10.0,
    "seed": 42,
}

VARS = [
    {"name": "x", "type": "Int", "domain": "0..S (when nonneg) else unbounded", "source": "user"},
    {"name": "y", "type": "Int", "domain": "0..S (when nonneg) else unbounded", "source": "derived: y = S - x"},
]

ASSUMPTIONS = [
    {"id": "premise_sum", "nl": "x + y == S", "kind": "premise", "active": True},
    {"id": "inv_bound", "nl": "objective attainable, x <= S when nonneg", "kind": "invariant", "active": True},
    {"id": "c_nonneg", "nl": "x >= 0 and y >= 0 (implicit; not stated in the prompt)", "kind": "C_imp", "active": True},
    {"id": "c_xgey", "nl": "x >= y (implicit preference, not stated)", "kind": "C_imp", "active": False},
]

C_IMP_IDS = ["c_nonneg", "c_xgey"]

S = 10


def solve(active_c_imp: list[str] | None = None, timeout_s: float = 10.0, seed: int = 42) -> dict:
    import z3

    from ra_lib.engines import z3_optimize_certified

    active = set(active_c_imp or [])
    x, y = z3.Int("x"), z3.Int("y")
    constraints = [x + y == S]
    if "c_nonneg" in active:
        constraints += [x >= 0, y >= 0]
    if "c_xgey" in active:
        constraints += [x >= y]

    res = z3_optimize_certified(constraints, x, direction="max",
                                timeout_ms=int(timeout_s * 1000), seed=seed)
    verdict = res["verdict"]
    out = {
        "verdict": verdict,
        "claim_type": res["claim_type"],
        "witness": res.get("witness"),
        "bound": res.get("bound"),
        "bound_or_gap": (res.get("bound_or_gap") if res.get("bound_or_gap")
                         else (f"bound={res.get('bound')} lower={res.get('lower')} upper={res.get('upper')}"
                               if res.get("bound") is not None else ("UNBOUNDED" if res.get("reason") == "unbounded" else None))),
        "reason": res.get("reason", ""),
        "summary": f"max x s.t. x+y={S}, active C_imp={sorted(active)}: {verdict} bound={res.get('bound')}",
    }
    if res["claim_type"] == "BOUND_NOT_ATTAINED":
        out["claim_type"] = "BOUND_NOT_ATTAINED"
    return out


def check_witness(witness: dict, active_c_imp: list[str] | None = None) -> tuple[bool, list[str]]:
    """Plain-Python dual encoding. No solver calls, no z3 import."""
    failures: list[str] = []
    if not isinstance(witness, dict):
        return False, ["witness is not a dict"]
    x = witness.get("x")
    y = witness.get("y")
    if not isinstance(x, int) or isinstance(x, bool):
        failures.append("x missing or not an int")
    if not isinstance(y, int) or isinstance(y, bool):
        failures.append("y missing or not an int")
    if failures:
        return False, failures
    if x + y != S:
        failures.append(f"x + y = {x + y} != {S}")
    active = set(active_c_imp or [])
    if "c_nonneg" in active:
        if x < 0:
            failures.append(f"c_nonneg violated: x = {x} < 0")
        if y < 0:
            failures.append(f"c_nonneg violated: y = {y} < 0")
    if "c_xgey" in active and x < y:
        failures.append(f"c_xgey violated: x = {x} < y = {y}")
    return (not failures), failures


def non_vacuity_cases() -> list[dict]:
    return [
        {"name": "feasible_mid", "expect": "pass", "witness": {"x": 5, "y": 5}},
        {"name": "feasible_edge", "expect": "pass", "witness": {"x": 10, "y": 0}},
        {"name": "wrong_sum", "expect": "fail", "witness": {"x": 5, "y": 6}},
        {"name": "non_int", "expect": "fail", "witness": {"x": "5", "y": 5}},
        {"name": "missing_var", "expect": "fail", "witness": {"x": 5}},
    ]


def build_diagnosis_spec() -> dict:
    """Four rules over x, y; jointly conflicting, so MUS/MCS are meaningful."""
    import z3

    x, y = z3.Int("x"), z3.Int("y")
    hard = [x + y == S]
    rules = {
        "r_nonneg_x": ("x >= 0", x >= 0),
        "r_nonneg_y": ("y >= 0", y >= 0),
        "r_big_x": ("x >= 20", x >= 20),
        "r_big_y": ("y >= 20", y >= 20),
    }
    weights = {rid: 1.0 for rid in rules}
    return {"hard": hard, "rules": rules, "weights": weights}


def probe_uniqueness(witness: dict | None = None) -> dict:
    """Optional enrichment hook used by `ra enrich`."""
    import z3

    from ra_lib.enrich import probe_uniqueness_z3

    x, y = z3.Int("x"), z3.Int("y")
    constraints = [x + y == S, x >= 0, y >= 0, x >= y]
    canonical = witness or {"x": 10, "y": 0}
    names = {"x": x, "y": y}
    return probe_uniqueness_z3(constraints, names, canonical)
