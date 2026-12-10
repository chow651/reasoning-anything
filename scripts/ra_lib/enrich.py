"""Enrichment: uniqueness, diverse witnesses, C_imp matrix, sensitivity, Pareto."""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Callable


def _model_dict(model) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for decl in model.decls():
        nm = decl.name()
        if nm.startswith("_") or nm in ("oo", "epsilon"):
            continue
        try:
            ev = model.eval(decl(), model_completion=True)
            s = ev.to_string() if hasattr(ev, "to_string") else str(ev)
        except Exception:
            continue
        if s in ("true", "True"):
            out[str(nm)] = True
        elif s in ("false", "False"):
            out[str(nm)] = False
        else:
            try:
                out[str(nm)] = int(s)
            except ValueError:
                try:
                    out[str(nm)] = float(s)
                except ValueError:
                    out[str(nm)] = s
    return out


def _coerce_for_var(var, val):
    import z3
    try:
        if z3.is_bool(var):
            if isinstance(val, bool):
                return val
            return val in (True, "true", "True", 1, "1")
        if z3.is_int(var):
            return int(float(val)) if isinstance(val, str) and ("." in val or "e" in val.lower()) else int(val)
        if z3.is_real(var):
            # RealVal accepts "3/2" string or Fraction-like
            return z3.RealVal(str(val))
        if z3.is_bv(var):
            try:
                size = var.size()
            except Exception:
                size = 32
            return z3.BitVecVal(int(val), size)
    except Exception:
        return val
    return val


def _values_equal_for_var(var, val) -> bool:
    import z3, math
    try:
        coerced = _coerce_for_var(var, val)
        return bool(z3.simplify(var == coerced) is not None and str(z3.simplify(var == coerced)) == "true") if False else True
    except Exception:
        pass
    return True


def _block_clause(vars_dict: dict[str, Any], witness: dict):
    import z3
    terms = []
    for name, var in vars_dict.items():
        if name in witness:
            terms.append(var != _coerce_for_var(var, witness[name]))
    if not terms:
        return None
    return z3.Or(terms)


def probe_uniqueness_z3(constraints, vars_dict: dict[str, Any], witness: dict, timeout_ms: int = 10000) -> dict:
    from .engines import make_z3_solver
    import z3
    if not witness:
        return {"unique": None, "status": "UNKNOWN", "reason": "no witness supplied"}
    block = _block_clause(vars_dict, witness)
    if block is None:
        return {"unique": None, "status": "UNKNOWN", "reason": "witness covers none of vars_dict"}
    solver = make_z3_solver(timeout_ms=timeout_ms)
    for c in constraints:
        solver.add(c)
    solver.add(block)
    res = solver.check()
    if res == z3.unsat:
        return {"unique": True, "status": "UNSAT"}
    if res == z3.sat:
        return {"unique": False, "status": "SAT", "alt_witness": _model_dict(solver.model())}
    return {"unique": None, "status": "UNKNOWN", "reason": str(solver.reason()) if hasattr(solver, "reason") else "unknown"}


def sample_diverse_z3(constraints, vars_dict: dict[str, Any], max_solutions: int = 5, timeout_ms: int = 10000) -> list[dict]:
    from .engines import make_z3_solver
    import z3
    solutions: list[dict] = []
    solver = make_z3_solver(timeout_ms=timeout_ms)
    for c in constraints:
        solver.add(c)
    for _ in range(int(max_solutions)):
        res = solver.check()
        if res != z3.sat:
            break
        w = _model_dict(solver.model())
        # Restrict to declared vars so repeated models are blocked on those.
        proj = {k: w[k] for k in vars_dict if k in w}
        solutions.append(proj if proj else w)
        block = _block_clause(vars_dict, proj if proj else w)
        if block is None:
            break
        solver.add(block)
    return solutions


def _norm_value(result: dict) -> Any:
    if not isinstance(result, dict):
        return str(result)
    for key in ("bound", "objective", "value", "result"):
        if key in result and result[key] is not None:
            return result[key]
    if "witness" in result:
        return result["witness"]
    return None


def _values_close(a, b) -> bool:
    import math
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9)
    # string numerics
    try:
        fa, fb = float(str(a)), float(str(b))
        return math.isclose(fa, fb, rel_tol=1e-9, abs_tol=1e-9)
    except Exception:
        return a == b


def c_imp_sensitivity_matrix(solve_fn: Callable[[list[str]], dict], c_imp_ids: list[str],
                             c_imp_nl: dict[str, str] | None = None) -> dict:
    c_imp_ids = [str(x) for x in (c_imp_ids or [])]
    c_imp_nl = c_imp_nl or {}
    baseline = solve_fn([]) or {}
    base_verdict = str(baseline.get("verdict") or "")
    base_value = _norm_value(baseline)

    rows: list[dict] = []
    flipping_ids: list[str] = []
    silent_ids: list[str] = []
    for cid in c_imp_ids:
        solo = solve_fn([cid]) or {}
        verdict = str(solo.get("verdict") or "")
        value = _norm_value(solo)
        if verdict != base_verdict:
            cls = "FLIPS_VERDICT"
            flipping_ids.append(cid)
        elif not _values_close(value, base_value):
            cls = "CHANGES_OUTPUT"
        else:
            cls = "INVARIANT"
            silent_ids.append(cid)
        conf = solo.get("claim_type", "")
        rows.append({
            "id": cid,
            "nl": c_imp_nl.get(cid, cid),
            "classification": cls,
            "verdict_with": verdict,
            "verdict_baseline": base_verdict,
            "value_with": value,
            "value_baseline": base_value,
            "claim_type": conf,
        })

    all_on = None
    if 0 < len(c_imp_ids) <= 6:
        all_on = solve_fn(list(c_imp_ids)) or {}

    return {
        "baseline": {"verdict": base_verdict, "value": base_value},
        "rows": rows,
        "flipping_ids": flipping_ids,
        "silent_ids": silent_ids,
        "all_on": ({"verdict": str(all_on.get("verdict") or ""), "value": _norm_value(all_on),
                    "claim_type": all_on.get("claim_type")} if all_on is not None else None),
        "n_flipping": len(flipping_ids),
        "n_invariant": len(silent_ids),
    }


def parameter_sensitivity(solve_with_params: Callable[[dict], dict], base_params: dict[str, float],
                          deltas: dict[str, list[float]]) -> dict:
    base_params = dict(base_params or {})
    base = solve_with_params(dict(base_params)) or {}
    base_verdict = str(base.get("verdict") or "")
    base_value = _norm_value(base)
    rows = []
    any_flip = False
    for param, values in (deltas or {}).items():
        for delta in values:
            params = dict(base_params)
            params[param] = base_params.get(param, 0) + delta
            res = solve_with_params(params) or {}
            verdict = str(res.get("verdict") or "")
            value = _norm_value(res)
            flipped = verdict != base_verdict
            if flipped:
                any_flip = True
            rows.append({
                "parameter": param,
                "delta": delta,
                "value_param": params[param],
                "verdict": verdict,
                "verdict_baseline": base_verdict,
                "flips": flipped,
                "value": value,
                "value_baseline": base_value,
                "significant_shift": (value != base_value),
            })
    return {
        "base_params": base_params,
        "baseline_verdict": base_verdict,
        "baseline_value": base_value,
        "rows": rows,
        "any_flip": any_flip,
    }


def pareto_frontier_2d(solve_with_bound: Callable[[float], dict], obj2_values: list[float]) -> list[dict]:
    points: list[dict] = []
    for v in obj2_values:
        res = solve_with_bound(v) or {}
        verdict = str(res.get("verdict") or "")
        obj1 = res.get("bound", res.get("objective"))
        if obj1 is None and isinstance(res.get("witness"), dict):
            obj1 = res["witness"].get("objective")
        points.append({
            "obj2_bound": v,
            "obj1": obj1,
            "verdict": verdict,
            "claim_type": res.get("claim_type"),
            "witness": res.get("witness"),
            "raw": res,
        })
    # Keep points with a numeric obj1; maximize obj1, minimize obj2_bound.
    def num(x):
        try:
            return float(x)
        except Exception:
            return None
    cand = []
    for p in points:
        o1, o2 = num(p["obj1"]), num(p["obj2_bound"])
        if o1 is not None and o2 is not None:
            cand.append((p, o1, o2))
    frontier: list[dict] = []
    for i, (p, o1, o2) in enumerate(cand):
        dominated = False
        for j, (q, q1, q2) in enumerate(cand):
            if i == j:
                continue
            if q1 >= o1 and q2 <= o2 and (q1 > o1 or q2 < o2):
                dominated = True
                break
        if not dominated:
            frontier.append(p)
    return frontier


def enrich_model_file(path: str, timeout_ms: int = 15000) -> dict:
    from .contract import AuditCertificate, validate_certificate
    from .runner import run_model_file  # late import: runner imports enrich optionally
    t0 = time.perf_counter()
    cert = AuditCertificate(
        engine="z3",
        primitive="ENRICH",
        verdict="UNKNOWN",
        claim_type="UNKNOWN",
        budgets={"timeout_ms": int(timeout_ms)},
    )
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("ra_model_enrich", path)
        mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        sys.modules[spec.name] = mod  # type: ignore[union-attr]
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        meta = getattr(mod, "META", {}) or {}
        cert.engine = str(meta.get("engine") or "z3")
        cert.primitive = str(meta.get("primitive") or "ENRICH")

        timeout_s = max(1.0, timeout_ms / 1000.0)
        result = run_model_file(path, timeout_s=timeout_s, run_enrich=False)
        cert.verdict = result.get("verdict", "UNKNOWN")
        cert.claim_type = result.get("claim_type", "UNKNOWN")
        cert.witness = result.get("witness")
        cert.witness_check = result.get("witness_check", "N/A")
        cert.non_vacuity = result.get("non_vacuity")
        cert.bound_or_gap = result.get("bound_or_gap")

        enrichment: dict[str, Any] = {}
        if hasattr(mod, "probe_uniqueness"):
            try:
                enrichment["uniqueness"] = mod.probe_uniqueness(result.get("witness"))
            except Exception as exc:  # noqa: BLE001
                enrichment["uniqueness_error"] = f"{type(exc).__name__}: {exc}"
        if hasattr(mod, "C_IMP_IDS"):
            try:
                seeds_ids = [str(x) for x in (getattr(mod, "C_IMP_IDS") or [])]
                nl_map = {}
                for a in (getattr(mod, "ASSUMPTIONS", None) or []):
                    if isinstance(a, dict) and a.get("kind") == "C_imp":
                        nl_map[str(a.get("id"))] = str(a.get("nl") or a.get("id"))

                def _solve(active, _mod=mod, _t=timeout_s):
                    return _mod.solve(active_c_imp=list(active or []), timeout_s=_t)

                enrichment["c_imp_matrix"] = c_imp_sensitivity_matrix(_solve, seeds_ids, nl_map)
            except Exception as exc:  # noqa: BLE001
                enrichment["c_imp_error"] = f"{type(exc).__name__}: {exc}"
        if hasattr(mod, "PARAM_SWEEP"):
            try:
                sweep = getattr(mod, "PARAM_SWEEP")
                base_params = sweep.get("base") if isinstance(sweep, dict) else None
                deltas = sweep.get("deltas") if isinstance(sweep, dict) else None
                enrichment["param_sensitivity"] = parameter_sensitivity(
                    lambda p: mod.solve_with_params(p), base_params or {}, deltas or {})
            except Exception as exc:  # noqa: BLE001
                enrichment["param_error"] = f"{type(exc).__name__}: {exc}"
        if hasattr(mod, "PARETO"):
            try:
                pv = getattr(mod, "PARETO")
                vals = pv.get("obj2") if isinstance(pv, dict) else pv
                enrichment["pareto"] = pareto_frontier_2d(
                    lambda b: mod.solve_with_bound(b), vals or [])
            except Exception as exc:  # noqa: BLE001
                enrichment["pareto_error"] = f"{type(exc).__name__}: {exc}"
        if hasattr(mod, "enrich"):
            try:
                extra = mod.enrich(result)
                if isinstance(extra, dict):
                    enrichment.update(extra)
                else:
                    enrichment["enrich_hook"] = extra
            except Exception as exc:  # noqa: BLE001
                enrichment["enrich_error"] = f"{type(exc).__name__}: {exc}"
        cert.enrichment = enrichment
        cert.summary = f"enrichment for {os.path.basename(path)}: {sorted(enrichment.keys())}"
    except Exception as exc:  # noqa: BLE001
        cert.verdict = "ERROR"
        cert.claim_type = "UNKNOWN"
        cert.summary = f"enrich failed: {type(exc).__name__}: {exc}"
        cert.enrichment = {"error": cert.summary}

    cert.budgets["wall_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
    d = cert.to_dict()
    audit = validate_certificate(d)
    cert.audit_checks = [audit]
    return cert.to_dict()


__all__ = [
    "probe_uniqueness_z3",
    "sample_diverse_z3",
    "c_imp_sensitivity_matrix",
    "parameter_sensitivity",
    "pareto_frontier_2d",
    "enrich_model_file",
]
