"""Engine wiring: environment probe plus solver helpers with pinned budgets/seeds."""

from __future__ import annotations

import platform
import sys
import time
from typing import Any, Callable

CP_SAT_STATUS_NAMES = {
    0: "UNKNOWN",
    1: "MODEL_INVALID",
    2: "FEASIBLE",
    3: "INFEASIBLE",
    4: "OPTIMAL",
}


def _version_of(module_name: str, attr: str = "__version__") -> str:
    try:
        mod = __import__(module_name)
        return str(getattr(mod, attr, "unknown"))
    except Exception:
        return "unknown"


def probe_environment() -> dict:
    """Probe Python/platform plus every engine's availability, version, import time."""
    engines: dict[str, dict[str, Any]] = {}

    def timed(name: str, import_fn: Callable, version_fn: Callable[[], str]) -> None:
        t0 = time.perf_counter()
        try:
            import_fn()
            ok = True
            err = ""
        except Exception as exc:  # noqa: BLE001
            ok = False
            err = f"{type(exc).__name__}: {exc}"
        ms = (time.perf_counter() - t0) * 1000.0
        version = ""
        if ok:
            try:
                version = version_fn()
            except Exception as exc:  # noqa: BLE001
                version = f"unknown ({type(exc).__name__}: {exc})"
        engines[name] = {
            "available": ok,
            "version": version,
            "import_ms": round(ms, 3),
            "error": err or None,
        }

    def import_z3():
        import z3  # noqa: F401
        return z3

    def import_ortools():
        from ortools.sat.python import cp_model  # noqa: F401
        return cp_model

    def import_scipy():
        import scipy  # noqa: F401
        return scipy

    def import_clingo():
        import clingo  # noqa: F401
        return clingo

    def import_sympy():
        import sympy  # noqa: F401
        return sympy

    def import_networkx():
        import networkx  # noqa: F401
        return networkx

    def import_numpy():
        import numpy  # noqa: F401
        return numpy

    def z3_version() -> str:
        import z3
        v = getattr(z3, "get_version_string", lambda: None)()
        return str(v) if v else _version_of("z3")
    timed("z3", import_z3, z3_version)
    timed("ortools", import_ortools, lambda: _version_of("ortools"))
    timed("cp-sat", import_ortools, lambda: _version_of("ortools"))
    timed("scipy", import_scipy, lambda: _version_of("scipy"))
    timed("highs", import_scipy, lambda: _version_of("scipy"))
    timed("clingo", import_clingo, lambda: _version_of("clingo"))
    timed("sympy", import_sympy, lambda: _version_of("sympy"))
    timed("networkx", import_networkx, lambda: _version_of("networkx"))
    timed("numpy", import_numpy, lambda: _version_of("numpy"))

    def _builtin(name: str):
        def probe():
            # Availability is "importable without error OR sibling module present".
            # Sibling modules may be written in parallel; treat package import as OK
            # and record the submodule file existence.
            import importlib.util
            spec = importlib.util.find_spec(f"ra_lib.{name}")
            if spec is not None:
                return spec
            # Fall back: try importing the module directly.
            return __import__(f"ra_lib.{name}", fromlist=[name])
        return probe

    for name in ("explorer", "prob", "game", "causal"):
        t0 = time.perf_counter()
        try:
            _builtin(name)()
            ok = True
            err = None
            version = "builtin"
        except Exception as exc:  # noqa: BLE001
            ok = False
            version = ""
            err = f"{type(exc).__name__}: {exc}"
        ms = (time.perf_counter() - t0) * 1000.0
        engines[name] = {
            "available": ok,
            "version": version,
            "import_ms": round(ms, 3),
            "error": err,
        }

    return {
        "python_version": sys.version.split()[0],
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "system": platform.system(),
        "engines": engines,
    }


# ---------------------------------------------------------------- solver helpers


def make_z3_solver(
    timeout_ms: int = 10000,
    seed: int = 42,
    unsat_core: bool = False,
    logic: str | None = None,
):
    import z3
    if logic:
        solver = z3.SolverFor(logic)
    else:
        solver = z3.Solver()
    solver.set(timeout=timeout_ms)
    solver.set("random_seed", seed)
    solver.set("smt.random_seed", seed)
    if unsat_core:
        solver.set(unsat_core=True)
    return solver


def make_z3_optimizer(timeout_ms: int = 10000, seed: int = 42):
    import z3
    opt = z3.Optimize()
    opt.set(timeout=timeout_ms)
    opt.set("random_seed", seed)
    opt.set("smt.random_seed", seed)
    return opt


def _z3_status_name(result) -> str:
    import z3
    if result == z3.sat:
        return "SAT"
    if result == z3.unsat:
        return "UNSAT"
    return "UNKNOWN"


def _z3_model_to_dict(model, vars_by_id: dict[int, str] | None = None) -> dict:
    """Plain dict of declared vars' values, tolerant of uninterpreted extras."""
    out: dict[str, Any] = {}
    try:
        decls = list(model.decls())
    except Exception:
        return out
    for decl in decls:
        name = decl.name()
        if name.startswith("_") or name in ("oo", "epsilon"):
            continue
        try:
            val = decl()
        except Exception:
            continue
        try:
            ev = model.eval(val, model_completion=True)
            try:
                s = ev.to_string() if hasattr(ev, "to_string") else str(ev)
            except Exception:
                s = str(ev)
        except Exception:
            continue
        # Convert common literal forms to python values when safe.
        if s in ("true", "True"):
            out[str(name)] = True
        elif s in ("false", "False"):
            out[str(name)] = False
        else:
            try:
                out[str(name)] = int(s)
            except (TypeError, ValueError):
                try:
                    out[str(name)] = float(s)
                except (TypeError, ValueError):
                    out[str(name)] = str(s)
        if vars_by_id is not None:
            vars_by_id[id(val)] = str(name)  # type: ignore[arg-type]
    return out


def z3_verify_with_premise_check(premises, invariant, timeout_ms: int = 10000, seed: int = 42):
    """Check premise feasibility first, then premises + Not(invariant)."""
    import z3
    premises = list(premises)

    base = make_z3_solver(timeout_ms=timeout_ms, seed=seed)
    for p in premises:
        base.add(p)
    res = base.check()
    if res == z3.unsat:
        return {
            "verdict": "INFEASIBLE_PREMISES",
            "claim_type": "INFEASIBLE_PREMISES",
            "witness": None,
            "reason": "premises are unsatisfiable; invariant holds vacuously",
            "status": "UNSAT",
        }
    if res == z3.unknown:
        return {
            "verdict": "UNKNOWN",
            "claim_type": "UNKNOWN",
            "witness": None,
            "reason": f"premise feasibility check UNKNOWN ({base.reason()})",
            "status": "UNKNOWN",
        }

    solver = make_z3_solver(timeout_ms=timeout_ms, seed=seed)
    for p in premises:
        solver.add(p)
    solver.add(z3.Not(invariant))
    res = solver.check()
    if res == z3.sat:
        model = solver.model()
        witness = _z3_model_to_dict(model)
        return {
            "verdict": "COUNTEREXAMPLE",
            "claim_type": "COUNTEREXAMPLE",
            "witness": witness,
            "reason": "premises satisfiable and invariant falsified",
            "status": "SAT",
        }
    if res == z3.unsat:
        return {
            "verdict": "VALID",
            "claim_type": "UNBOUNDED_PROOF",
            "witness": None,
            "reason": "premises satisfiable and invariant follows",
            "status": "UNSAT",
        }
    return {
        "verdict": "UNKNOWN",
        "claim_type": "UNKNOWN",
        "witness": None,
        "reason": f"solver UNKNOWN ({solver.reason() if hasattr(solver, 'reason') else 'timeout?'})",
        "status": "UNKNOWN",
    }


def z3_optimize_certified(constraints, objective, direction: str = "max", timeout_ms: int = 10000, seed: int = 42):
    """Optimize, then re-solve pinned objective == bound to attest attainability."""
    import z3
    opt = make_z3_optimizer(timeout_ms=timeout_ms, seed=seed)
    for c in constraints:
        opt.add(c)
    if direction.lower().startswith("min"):
        handle = opt.minimize(objective)
    else:
        handle = opt.maximize(objective)
    res = opt.check()
    status = _z3_status_name(res)

    if res == z3.unknown:
        return {
            "verdict": "UNKNOWN",
            "claim_type": "UNKNOWN",
            "status": status,
            "is_optimal": False,
            "bound": None,
            "lower": None,
            "upper": None,
            "witness": None,
            "reason": f"optimize UNKNOWN ({opt.reason() if hasattr(opt, 'reason') else 'unknown'})",
        }
    if res == z3.unsat:
        return {
            "verdict": "UNSAT",
            "claim_type": "UNKNOWN",
            "status": status,
            "is_optimal": False,
            "bound": None,
            "lower": None,
            "upper": None,
            "witness": None,
            "reason": "constraints unsatisfiable",
        }

    # SAT: read bound + lower/upper.
    try:
        bound_val = handle.value()
        model = opt.model()
        witness = _z3_model_to_dict(model)
    except Exception:  # noqa: BLE001
        return {
            "verdict": "UNKNOWN",
            "claim_type": "UNKNOWN",
            "status": status,
            "is_optimal": False,
            "bound": None,
            "lower": None,
            "upper": None,
            "witness": None,
            "reason": "optimal model/bound unavailable after check (timeout?)",
        }
    try:
        lb = opt.lower(handle)
    except Exception:
        lb = bound_val
    try:
        ub = opt.upper(handle)
    except Exception:
        ub = bound_val

    # Normalize numerics for comparison/reporting.
    def _num(v):
        try:
            return int(str(v))
        except Exception:
            try:
                return float(str(v))
            except Exception:
                return str(v)

    bound = _num(bound_val)
    lower = _num(lb)
    upper = _num(ub)

    import math as _math
    from fractions import Fraction as _Frac

    def _bound_str(v):
        return str(v).strip()

    def _check_unbounded():
        for raw, ref in ((bound_val, "bound"), (lb, "lower"), (upval := ub, "upper")):
            sval = _bound_str(raw)
            low_s = sval.lower()
            if low_s in ("oo", "-oo", "1/0", "-1/0", "inf", "-inf", "+inf"):
                return True, sval
            if isinstance(raw, float) and _math.isinf(raw):
                return True, sval
            # z3 algebraic / infinity forms
            try:
                if type(raw).__name__ in ("RatNumRef", "AlgebraicNumRef") and hasattr(raw, "is_inf"):
                    return True, sval
            except Exception:
                pass
            if "oo" in low_s.split() or low_s.endswith("oo"):
                # contains infinity token (e.g. "oo")
                if low_s in ("oo", "-oo", "+oo") or "oo" == low_s.strip("+-"):
                    return True, sval
        for v in (bound, lower, upper):
            if isinstance(v, float) and _math.isinf(v):
                return True, str(v)
            if isinstance(v, str) and v.strip().lower() in ("oo", "-oo", "1/0", "-1/0", "inf", "-inf", "+inf"):
                return True, v
        return False, None

    def _has_epsilon():
        for ref in (bound_val, lb, ub, bound, lower, upper):
            try:
                if "epsilon" in str(ref):
                    return True, str(ref)
            except Exception:
                pass
        return False, None

    def _clean(w):
        if isinstance(w, dict):
            return {k: v for k, v in w.items() if k not in ("oo", "epsilon")}
        return w

    witness = _clean(witness)

    is_unbounded, _ub_str = _check_unbounded()
    if is_unbounded:
        return {
            "verdict": "SAT",
            "claim_type": "FEASIBLE_ONLY",
            "status": status,
            "is_optimal": False,
            "bound": None,
            "lower": lower,
            "upper": upper,
            "bound_or_gap": "UNBOUNDED",
            "witness": witness,
            "reason": "unbounded",
        }

    has_eps, eps_str = _has_epsilon()
    if has_eps:
        # Supremum is not attained (Z3 infinitesimal extension). Derive plain supremum.
        supremum_str = eps_str
        # Try to extract rational part: e.g. "5 + -1*epsilon" -> "5", "0 + 1*epsilon" -> "0"
        try:
            import re as _re
            if eps_str:
                # Remove epsilon terms: "5 + -1*epsilon" , "-1*epsilon + 5"
                s = eps_str
                # patterns like  (-?\d+\s*/?\s*\d*)?  * epsilon
                s2 = _re.sub(r"[+\-]?\s*\d+(?:/\d+)?\s*\*\s*epsilon", "", s)
                s2 = _re.sub(r"[+\-]?\s*epsilon", "", s2)
                s2 = s2.strip(" +").strip()
                if s2 in ("", "+", "-"):
                    s2 = "0"
                # handle remaining like "5 +" -> strip trailing +
                s2 = s2.rstrip("+").strip()
                # Validate parses as fraction
                _Frac(s2)
                supremum_str = s2
        except Exception:
            pass
        return {
            "verdict": "SAT",
            "claim_type": "BOUND_NOT_ATTAINED",
            "status": status,
            "is_optimal": False,
            "bound": supremum_str,
            "lower": lower,
            "upper": upper,
            "bound_or_gap": f"STRICT_BOUND_NOT_ATTAINED({supremum_str})",
            "optimal_value": supremum_str,
            "witness": witness,
            "reason": "upper bound involves epsilon (strict bound not attained)",
        }

    optimal_proven = (lower == upper) and (str(lower) == str(bound))

    # Re-solve pinned objective == bound to distinguish proven optimal
    # from a bound that is not attained (strict-inequality trap).
    if optimal_proven:
        pinned = make_z3_solver(timeout_ms=timeout_ms, seed=seed)
        for c in constraints:
            pinned.add(c)
        pinned.add(objective == bound_val)
        pres = pinned.check()
        if pres == z3.sat:
            attained_model = _clean(_z3_model_to_dict(pinned.model()))
            if attained_model:
                witness = attained_model
            return {
                "verdict": "OPTIMAL",
                "claim_type": "OPTIMAL_PROVEN",
                "status": status,
                "is_optimal": True,
                "bound": bound,
                "lower": lower,
                "upper": upper,
                "witness": witness,
                "reason": "lower == upper and pinned bound is attainable",
            }
        if pres == z3.unsat:
            return {
                "verdict": "OPTIMAL",
                "claim_type": "BOUND_NOT_ATTAINED",
                "status": status,
                "is_optimal": False,
                "bound": bound,
                "lower": lower,
                "upper": upper,
                "witness": witness,
                "reason": "lower == upper from optimizer but pinned bound is UNSAT (not attained)",
            }
        return {
            "verdict": "OPTIMAL",
            "claim_type": "UNKNOWN",
            "status": status,
            "is_optimal": False,
            "bound": bound,
            "lower": lower,
            "upper": upper,
            "witness": witness,
            "reason": "pinned-bound re-solve UNKNOWN; attainability unattested",
        }

    # Not proven optimal: report as feasible-with-bound, honestly labeled.
    return {
        "verdict": "SAT",
        "claim_type": "FEASIBLE_ONLY",
        "status": status,
        "is_optimal": False,
        "bound": bound,
        "lower": lower,
        "upper": upper,
        "witness": witness,
        "reason": "optimizer returned a model but lower != upper (timeout or gap)",
    }


def solve_cpsat(model, timeout_s: float = 10.0, workers: int = 8, seed: int = 42) -> dict:
    """Solve a CP-SAT model with pinned budget/workers/seed; classify the claim."""
    from ortools.sat.python import cp_model
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(timeout_s)
    solver.parameters.num_search_workers = int(workers)
    solver.parameters.random_seed = int(seed)
    t0 = time.perf_counter()
    status_code = solver.solve(model)
    wall = time.perf_counter() - t0
    # ResponseStats can fail on some builds; guard.
    try:
        wall_time = float(solver.response_stats().wall_time) if False else wall
    except Exception:
        wall_time = wall

    status_name = CP_SAT_STATUS_NAMES.get(status_code, str(status_code))
    objective = None
    best_bound = None
    gap_pct = None
    try:
        if status_code in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            objective = solver.objective_value
            best_bound = solver.best_objective_bound
            if best_bound not in (None, 0, float("inf"), float("-inf")) and objective not in (None, 0):
                denom = max(abs(objective), abs(best_bound), 1e-9)
                gap_pct = abs(best_bound - objective) / denom * 100.0
            elif objective == best_bound:
                gap_pct = 0.0
    except Exception:
        pass

    if status_code == cp_model.OPTIMAL:
        claim = "OPTIMAL_PROVEN"
        verdict = "OPTIMAL"
    elif status_code == cp_model.FEASIBLE:
        claim = "OPTIMAL_WITHIN_GAP"
        verdict = "OPTIMAL"
    elif status_code == cp_model.INFEASIBLE:
        claim = "UNKNOWN"
        verdict = "UNSAT"
    else:
        claim = "UNKNOWN"
        verdict = "UNKNOWN"

    return {
        "status": status_name,
        "status_code": int(status_code),
        "verdict": verdict,
        "claim_type": claim,
        "objective": objective,
        "best_bound": best_bound,
        "gap_pct": gap_pct,
        "wall_time_s": round(wall_time, 6),
        "solver": solver,
    }
