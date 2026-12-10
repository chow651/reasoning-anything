"""Model runner: execute solve(), independently check witness, audit certificate."""

from __future__ import annotations

import importlib.util
import os
import sys
import time
from typing import Any


def _load_module(path: str, tag: str):
    spec = importlib.util.spec_from_file_location(f"ra_model_{tag}", path)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules[spec.name] = mod  # type: ignore[union-attr]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _assumptions_from_module(mod) -> list[dict]:
    out: list[dict] = []
    for a in (getattr(mod, "ASSUMPTIONS", None) or []):
        if isinstance(a, dict):
            out.append({
                "id": str(a.get("id") or ""),
                "nl": str(a.get("nl") or ""),
                "kind": str(a.get("kind") or ""),
                "active": bool(a.get("active", True)),
                "waived": bool(a.get("waived", False)),
                "waive_reason": str(a.get("waive_reason") or ""),
                "cost": float(a.get("cost", 1.0)) if isinstance(a.get("cost", 1.0), (int, float)) else 1.0,
            })
        else:
            out.append({"id": str(getattr(a, "id", "")), "nl": str(getattr(a, "nl", "")),
                        "kind": str(getattr(a, "kind", "")), "active": bool(getattr(a, "active", True)),
                        "waived": bool(getattr(a, "waived", False)),
                        "waive_reason": str(getattr(a, "waive_reason", "") or ""),
                        "cost": float(getattr(a, "cost", 1.0) or 1.0)})
    return out


def _active_c_imp(mod) -> list[str]:
    """Active C_imp ids come from ASSUMPTIONS (kind == "C_imp", active True).

    C_IMP_IDS only names the candidate set for the sensitivity matrix; it
    does not by itself enable any of them in the baseline solve.
    """
    out: list[str] = []
    for a in (getattr(mod, "ASSUMPTIONS", None) or []):
        if isinstance(a, dict) and a.get("kind") == "C_imp" and a.get("active", True):
            out.append(str(a.get("id")))
        elif not isinstance(a, dict) and str(getattr(a, "kind", "")) == "C_imp" and bool(getattr(a, "active", True)):
            out.append(str(getattr(a, "id")))
    return out


def _run_non_vacuity(mod, active_c_imp: list[str]) -> dict | None:
    if not hasattr(mod, "non_vacuity_cases"):
        return None
    try:
        cases = mod.non_vacuity_cases() or []
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"non_vacuity_cases() raised {type(exc).__name__}: {exc}",
                "total": 0, "failures": []}
    if not cases:
        return {"ok": True, "total": 0, "failures": [], "note": "no cases"}
    failures: list[dict] = []
    for i, case in enumerate(cases):
        if not isinstance(case, dict):
            failures.append({"index": i, "error": "case is not a dict", "case": str(case)})
            continue
        wit = case.get("witness") or case.get("value") or case.get("input")
        expect = str(case.get("expect") or case.get("expected") or "").lower()
        label = str(case.get("name") or case.get("label") or f"case_{i}")
        try:
            ok, msgs = mod.check_witness(wit, active_c_imp=list(active_c_imp)) if _accepts_kw(mod.check_witness) else mod.check_witness(wit)
        except Exception as exc:  # noqa: BLE001
            failures.append({"index": i, "name": label, "error": f"{type(exc).__name__}: {exc}"})
            continue
        passed = bool(ok)
        want_pass = expect not in ("fail", "false", "negative", "neg", "reject", "invalid")
        if want_pass and not passed:
            failures.append({"index": i, "name": label, "expect": "pass", "got": "fail",
                             "failures": list(msgs) if msgs else []})
        elif not want_pass and passed:
            failures.append({"index": i, "name": label, "expect": "fail", "got": "pass",
                             "note": "negative case accepted by check_witness (possible vacuity/inversion)"})
    return {"ok": not failures, "total": len(cases), "failures": failures}


def _accepts_kw(fn) -> bool:
    try:
        import inspect
        params = inspect.signature(fn).parameters
        return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()) or "active_c_imp" in params
    except Exception:
        return False


def _call_solve(mod, active_c_imp: list[str], timeout_s: float, seed: int) -> dict:
    import inspect
    sig = inspect.signature(mod.solve)
    kwargs: dict[str, Any] = {}
    if "active_c_imp" in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
        kwargs["active_c_imp"] = list(active_c_imp)
    if "timeout_s" in sig.parameters:
        kwargs["timeout_s"] = float(timeout_s)
    if "seed" in sig.parameters:
        kwargs["seed"] = int(seed)
    return mod.solve(**kwargs) or {}


def run_model_file(path: str, timeout_s: float | None = None, run_enrich: bool = False) -> dict:
    from .contract import AuditCertificate, validate_certificate
    from .engines import probe_environment

    t0 = time.perf_counter()
    cert = AuditCertificate(
        engine="",
        primitive="",
        verdict="UNKNOWN",
        claim_type="UNKNOWN",
    )
    try:
        mod = _load_module(path, "run")
        meta = getattr(mod, "META", {}) or {}
        cert.engine = str(meta.get("engine") or "")
        cert.primitive = str(meta.get("primitive") or "")
        if timeout_s is None:
            timeout_s = float(meta.get("timeout_s") or 10.0)
        seed = int(meta.get("seed", 42) or 42)
        cert.assumptions = _assumptions_from_module(mod)
        active = _active_c_imp(mod)

        st0 = time.perf_counter()
        result = _call_solve(mod, active, float(timeout_s), seed)
        solve_ms = (time.perf_counter() - st0) * 1000.0

        cert.verdict = str(result.get("verdict") or "UNKNOWN")
        cert.claim_type = str(result.get("claim_type") or "UNKNOWN")
        bound = result.get("bound_or_gap", result.get("bound", result.get("gap")))
        cert.bound_or_gap = str(bound) if bound is not None else None
        cert.witness = result.get("witness")
        cert.diagnosis = result.get("diagnosis")
        cert.summary = str(result.get("summary") or result.get("reason") or "")
        if bound is None and isinstance(result.get("bound"), (int, float)):
            cert.bound_or_gap = str(result["bound"])

        # Independent witness check: plain-Python dual encoding, no solver trust.
        needs_check = cert.verdict in {"SAT", "OPTIMAL", "COUNTEREXAMPLE"}
        if needs_check and hasattr(mod, "check_witness"):
            try:
                if _accepts_kw(mod.check_witness):
                    wc_ok, wc_msgs = mod.check_witness(cert.witness, active_c_imp=list(active))
                else:
                    wc_ok, wc_msgs = mod.check_witness(cert.witness)
                if wc_ok:
                    cert.witness_check = "PASS"
                else:
                    cert.witness_check = "FAIL: " + "; ".join(str(m) for m in (wc_msgs or ["witness rejected"]))
                    cert.verdict = "WITNESS_MISMATCH"
                    cert.summary = (cert.summary + " " if cert.summary else "") + "witness_check FAILED: " + cert.witness_check
            except Exception as exc:  # noqa: BLE001
                cert.witness_check = f"FAIL: check_witness raised {type(exc).__name__}: {exc}"
                cert.verdict = "WITNESS_MISMATCH"
        elif needs_check:
            cert.witness_check = "N/A"

        # Non-vacuity: positive cases must pass, negative cases must fail
        # through the same independent check_witness.
        nv = _run_non_vacuity(mod, active)
        if nv is not None:
            cert.non_vacuity = nv
            if not nv.get("ok", True):
                cert.summary = (cert.summary + " " if cert.summary else "") + "non-vacuity FAILED (check_witness may be vacuous or inverted)"

        # Optional enrichment hook / C_imp matrix.
        if run_enrich:
            try:
                enrichment: dict[str, Any] = {}
                if hasattr(mod, "enrich"):
                    extra = mod.enrich(result)
                    if isinstance(extra, dict):
                        enrichment.update(extra)
                cimp_ids = [str(x) for x in (getattr(mod, "C_IMP_IDS", None) or [])]
                if cimp_ids and "c_imp_matrix" not in enrichment:
                    from .enrich import c_imp_sensitivity_matrix
                    nl_map = {a["id"]: a.get("nl", a["id"]) for a in cert.assumptions if a.get("kind") == "C_imp"}
                    def _solve_fn(ids, _mod=mod, _t=float(timeout_s), _s=seed):
                        return _call_solve(_mod, list(ids), _t, _s)
                    enrichment["c_imp_matrix"] = c_imp_sensitivity_matrix(_solve_fn, cimp_ids, nl_map)
                if enrichment:
                    cert.enrichment = enrichment
            except Exception as exc:  # noqa: BLE001
                cert.enrichment = {"error": f"{type(exc).__name__}: {exc}"}

        # Engine version snapshot (cheap: read already-probed versions lazily).
        try:
            env = probe_environment()
            eng = env.get("engines", {}).get(cert.engine.lower().replace(" ", "-")) or env.get("engines", {}).get(cert.engine)
            ver = (eng or {}).get("version") if isinstance(eng, dict) else None
        except Exception:
            ver = None
        cert.budgets = {
            "timeout_s": float(timeout_s),
            "seed": seed,
            "solve_ms": round(solve_ms, 3),
            "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "engine_version": ver,
        }
        if cert.verdict == "UNKNOWN":
            res_reason = str(result.get("reason") or "")
            if "timeout" in res_reason.lower():
                cert.budgets["timeout_occurred"] = True
    except Exception as exc:  # noqa: BLE001
        cert.verdict = "ERROR"
        cert.claim_type = "UNKNOWN"
        cert.summary = f"run failed: {type(exc).__name__}: {exc}"
        cert.budgets = {"wall_ms": round((time.perf_counter() - t0) * 1000.0, 3)}

    d = cert.to_dict()
    audit = validate_certificate(d)
    cert.audit_checks = [audit]
    return cert.to_dict()


def check_model_file(path: str, witness: dict) -> dict:
    """Run ONLY the model's independent check_witness + non-vacuity cases."""
    mod = _load_module(path, "check")
    active = _active_c_imp(mod)
    out: dict[str, Any] = {"path": os.path.basename(path), "witness": witness}
    if not hasattr(mod, "check_witness"):
        out["witness_ok"] = False
        out["failures"] = ["model exposes no check_witness"]
        out["ok"] = False
        return out
    try:
        if _accepts_kw(mod.check_witness):
            ok, msgs = mod.check_witness(witness, active_c_imp=list(active))
        else:
            ok, msgs = mod.check_witness(witness)
        out["witness_ok"] = bool(ok)
        out["witness_check"] = "PASS" if ok else "FAIL: " + "; ".join(str(m) for m in (msgs or []))
        out["failures"] = [str(m) for m in (msgs or [])]
    except Exception as exc:  # noqa: BLE001
        out["witness_ok"] = False
        out["witness_check"] = f"FAIL: {type(exc).__name__}: {exc}"
        out["failures"] = [out["witness_check"]]
    nv = _run_non_vacuity(mod, active)
    out["non_vacuity"] = nv
    out["ok"] = bool(out.get("witness_ok")) and (nv is None or nv.get("ok", True))
    return out


__all__ = ["run_model_file", "check_model_file"]
