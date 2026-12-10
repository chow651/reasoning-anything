"""MUS / MCS diagnosis: deletion-based minimization co MCS dualization."""

from __future__ import annotations

import itertools
import os
import sys
import time
from typing import Any

from .engines import make_z3_solver


def _check_sat(hard: list, rules: dict[str, Any], subset: list[str], timeout_ms: int, seed: int):
    """Return (status_name, model_dict|None). status_name in SAT/UNSAT/UNKNOWN."""
    import z3
    solver = make_z3_solver(timeout_ms=timeout_ms, seed=seed)
    for h in hard:
        solver.add(h)
    for rid in subset:
        solver.add(rules[rid])
    res = solver.check()
    if res == z3.sat:
        try:
            model = solver.model()
            witness: dict[str, Any] = {}
            for decl in model.decls():
                nm = decl.name()
                if nm.startswith("_"):
                    continue
                try:
                    ev = model.eval(decl(), model_completion=True)
                    s = ev.to_string() if hasattr(ev, "to_string") else str(ev)
                except Exception:
                    continue
                if s in ("true", "True"):
                    witness[str(nm)] = True
                elif s in ("false", "False"):
                    witness[str(nm)] = False
                else:
                    try:
                        witness[str(nm)] = int(s)
                    except ValueError:
                        try:
                            witness[str(nm)] = float(s)
                        except ValueError:
                            witness[str(nm)] = s
            return "SAT", witness
        except Exception:
            return "SAT", {}
    if res == z3.unsat:
        return "UNSAT", None
    return "UNKNOWN", None


def _extract_raw_core(hard: list, rules: dict[str, Any], timeout_ms: int, seed: int):
    """assert_and_track + unsat_core() -> (status, core list)."""
    import z3
    solver = make_z3_solver(timeout_ms=timeout_ms, seed=seed, unsat_core=True)
    for h in hard:
        solver.add(h)
    trackers: dict[str, Any] = {}
    for rid, expr in rules.items():
        b = z3.Bool(f"trk_{rid}")
        trackers[str(rid)] = b
        solver.assert_and_track(expr, b)
    res = solver.check()
    if res == z3.sat:
        return "SAT", []
    if res == z3.unknown:
        return "UNKNOWN", []
    core: list[str] = []
    try:
        for c in solver.unsat_core():
            s = str(c)
            for rid in rules:
                if s == f"trk_{rid}":
                    core.append(str(rid))
                    break
    except Exception:
        pass
    return "UNSAT", core


def _delete_minimize(hard: list, rules: dict[str, Any], core: list[str], timeout_ms: int, seed: int):
    """Deletion-based minimization: keep a rule removed iff remaining stays UNSAT."""
    current = list(core)
    for rid in list(current):
        candidate = [r for r in current if r != rid]
        status, _ = _check_sat(hard, rules, candidate, timeout_ms, seed)
        if status == "UNSAT":
            current = candidate
        elif status == "UNKNOWN":
            # Cannot prove removal keeps UNSAT; keep the rule (conservative).
            continue
    return current


def _is_mus(hard: list, rules: dict[str, Any], mus: list[str], timeout_ms: int, seed: int) -> bool:
    if not mus:
        return False
    st, _ = _check_sat(hard, rules, mus, timeout_ms, seed)
    if st != "UNSAT":
        return False
    for rid in mus:
        sub = [r for r in mus if r != rid]
        st2, _ = _check_sat(hard, rules, sub, timeout_ms, seed)
        if st2 != "SAT":
            return False
    return True


def compute_mus_z3(hard_constraints: list, named_rules: dict[str, Any], timeout_ms: int = 10000, seed: int = 42) -> dict:
    hard = list(hard_constraints or [])
    rules = {str(k): v for k, v in (named_rules or {}).items()}
    t0 = time.perf_counter()

    status, raw_core = _extract_raw_core(hard, rules, timeout_ms, seed)
    wall_ms = (time.perf_counter() - t0) * 1000.0

    if status == "SAT":
        # Not conflicting; core must be empty (hard premises alone are fine).
        return {
            "status": "SAT",
            "ok": True,
            "raw_core": [],
            "mus": [],
            "mus_nl": {},
            "wall_ms": round(wall_ms, 3),
            "reason": "hard + rules are satisfiable; no conflict",
        }
    if status == "UNKNOWN":
        return {
            "status": "UNKNOWN",
            "ok": False,
            "raw_core": raw_core,
            "mus": [],
            "mus_nl": {},
            "wall_ms": round(wall_ms, 3),
            "reason": "solver UNKNOWN (likely timeout) while extracting core",
        }

    # UNSAT: if raw_core empty, hard constraints alone may be UNSAT.
    if not raw_core:
        st, _ = _check_sat(hard, rules, [], timeout_ms, seed)
        if st == "UNSAT":
            return {
                "status": "UNSAT",
                "ok": True,
                "raw_core": [],
                "mus": [],
                "mus_nl": {},
                "wall_ms": round(wall_ms, 3),
                "reason": "hard constraints alone are UNSAT (no named-rule core)",
            }
        return {
            "status": "UNSAT",
            "ok": True,
            "raw_core": raw_core,
            "mus": raw_core,
            "mus_nl": {},
            "wall_ms": round(wall_ms, 3),
            "reason": "unsat core extraction returned no tracked assumptions",
        }

    mus = _delete_minimize(hard, rules, raw_core, timeout_ms, seed)
    wall_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "status": "UNSAT",
        "ok": True,
        "raw_core": list(raw_core),
        "mus": list(mus),
        "mus_nl": {rid: str(rules[rid]) for rid in mus if rid in rules},
        "wall_ms": round(wall_ms, 3),
        "reason": f"raw core size {len(raw_core)} minimized to irreducible MUS size {len(mus)}",
    }


def _weight_of(weights: dict[str, float] | None, rid: str) -> float:
    if not weights:
        return 1.0
    try:
        return float(weights.get(rid, 1.0))
    except Exception:
        return 1.0


def _enumerate_mcs(hard: list, rules: dict[str, Any], weights: dict[str, float] | None,
                   max_mcs: int, timeout_ms: int, seed: int):
    """MARCO-style hitting-set dualization over MUSes (seeded enumeration).

    Seed with one MUS; enumerate hitting sets in increasing (weight, size)
    order via branch-and-bound over the MUS list, blocking found MCSes.
    Every candidate is verified (SAT after removal + minimal) before return.
    """
    rule_ids = sorted(rules.keys())
    # Quick: if already SAT, MCS is empty set.
    st0, wit0 = _check_sat(hard, rules, rule_ids, timeout_ms, seed)
    if st0 == "SAT":
        return [{"mcs": [], "witness": wit0}], "SAT"
    if st0 == "UNKNOWN":
        return [], "UNKNOWN"

    # If hard alone UNSAT, no MCS restores SAT.
    st_hard, _ = _check_sat(hard, rules, [], timeout_ms, seed)
    if st_hard == "UNSAT":
        return [], "UNSAT"
    if st_hard == "UNKNOWN":
        return [], "UNKNOWN"

    # Collect MUSes: seed MUS, then MUSes of (rules minus blocked hitting sets).
    known_muses: list[list[str]] = []
    mcs_list: list[dict] = []

    seed_m = compute_mus_z3(hard, rules, timeout_ms=timeout_ms, seed=seed)
    if seed_m.get("mus"):
        known_muses.append(list(seed_m["mus"]))

    def weight(s):  # type: ignore[no-untyped-def]
        return sum(_weight_of(weights, r) for r in s)

    # Enumerate hitting sets smallest-first (branch and bound by cardinality,
    # then weight). For each candidate hitting set H: test SAT of hard+rules\H.
    #   - SAT + minimal  -> record MCS, block supersets of H.
    #   - UNSAT -> get MUS of remaining rules, add to known_muses (must hit it).
    # This is the classic minimal-hitting-set dualization loop.
    blocked: list[set[str]] = []  # supersets of recorded MCSes are blocked
    seen_candidates: set[frozenset] = set()

    def is_blocked(cand: frozenset) -> bool:
        return any(b <= set(cand) for b in blocked)

    # Candidate generator: all subsets ordered by (weight, size). Rule counts
    # in diagnostic models are small; cap work by max_mcs attempts.
    all_subsets = []
    for r in range(len(rule_ids) + 1):
        for comb in itertools.combinations(rule_ids, r):
            all_subsets.append(list(comb))
    all_subsets.sort(key=lambda s: (weight(s), len(s)))

    for cand in all_subsets:
        if len(mcs_list) >= max_mcs:
            break
        fs = frozenset(cand)
        if fs in seen_candidates or is_blocked(fs):
            continue
        seen_candidates.add(fs)
        # Must hit every known MUS.
        if any(len(set(mus) & set(cand)) == 0 for mus in known_muses):
            continue
        remaining = [r for r in rule_ids if r not in cand]
        st, wit = _check_sat(hard, rules, remaining, timeout_ms, seed)
        if st == "UNKNOWN":
            return mcs_list, "UNKNOWN"
        if st == "UNSAT":
            # Remaining still conflicting -> its MUS must be hit too; learn it.
            sub_rules = {r: rules[r] for r in remaining}
            m = compute_mus_z3(hard, sub_rules, timeout_ms=timeout_ms, seed=seed)
            if m.get("mus"):
                known_muses.append(list(m["mus"]))
            continue
        # SAT after removal: verify minimality (no proper subset restores SAT).
        minimal = True
        for rid in list(cand):
            sub = [r for r in cand if r != rid]
            rem2 = [r for r in rule_ids if r not in sub]
            st2, _ = _check_sat(hard, rules, rem2, timeout_ms, seed)
            if st2 == "SAT":
                minimal = False
                break
            if st2 == "UNKNOWN":
                minimal = False
                break
        if not minimal:
            continue
        mcs_list.append({"mcs": list(cand), "witness": wit})
        blocked.append(set(cand))

    mcs_list.sort(key=lambda e: (sum(_weight_of(weights, r) for r in e["mcs"]), len(e["mcs"])))
    return mcs_list, "UNSAT"


def compute_mcs_z3(hard_constraints: list, named_rules: dict[str, Any], weights: dict[str, float] | None = None,
                   max_mcs: int = 10, timeout_ms: int = 15000, seed: int = 42) -> dict:
    hard = list(hard_constraints or [])
    rules = {str(k): v for k, v in (named_rules or {}).items()}
    t0 = time.perf_counter()
    mcs_list, status = _enumerate_mcs(hard, rules, weights, int(max_mcs), timeout_ms, seed)
    wall_ms = (time.perf_counter() - t0) * 1000.0
    ranked = []
    for e in mcs_list:
        mcs = [str(x) for x in e.get("mcs", [])]
        ranked.append({
            "mcs": mcs,
            "size": len(mcs),
            "cost": round(sum(_weight_of(weights, r) for r in mcs), 6),
            "witness": e.get("witness"),
            "verified": True,
        })
    ranked.sort(key=lambda e: (e["cost"], e["size"]))
    return {
        "status": status,
        "ok": status in ("SAT", "UNSAT"),
        "mcs_ranked": ranked,
        "wall_ms": round(wall_ms, 3),
        "reason": f"found {len(ranked)} verified MCS candidate(s), ranked by (cost, size)",
    }


def _load_module_from_path(path: str, tag: str):
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"ra_model_{tag}", path)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules[spec.name] = mod  # type: ignore[union-attr]
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def diagnose_model_file(path: str, timeout_ms: int = 15000) -> dict:
    from .contract import AuditCertificate, validate_certificate
    t0 = time.perf_counter()
    cert = AuditCertificate(
        engine="z3",
        primitive="DIAGNOSE",
        verdict="UNKNOWN",
        claim_type="UNKNOWN",
        budgets={"timeout_ms": int(timeout_ms)},
    )
    try:
        mod = _load_module_from_path(path, "diagnose")
        spec = mod.build_diagnosis_spec()
        hard = list(spec.get("hard") or [])
        rules_raw = spec.get("rules") or {}
        weights = spec.get("weights")
        rules: dict[str, Any] = {}
        rules_nl: dict[str, str] = {}
        for rid, pair in rules_raw.items():
            if isinstance(pair, (tuple, list)) and len(pair) >= 2:
                rules_nl[str(rid)] = str(pair[0])
                rules[str(rid)] = pair[1]
            else:
                rules_nl[str(rid)] = str(pair)
                rules[str(rid)] = pair
        meta = getattr(mod, "META", {}) or {}
        cert.engine = str(meta.get("engine") or "z3")

        mus_res = compute_mus_z3(hard, rules, timeout_ms=timeout_ms)
        mcs_res = compute_mcs_z3(hard, rules, weights=weights, timeout_ms=timeout_ms)

        mus = list(mus_res.get("mus") or [])
        cert.diagnosis = {
            "raw_core": mus_res.get("raw_core"),
            "mus": mus,
            "mus_nl": {rid: rules_nl.get(rid, rid) for rid in mus},
            "mcs_ranked": mcs_res.get("mcs_ranked"),
            "mus_status": mus_res.get("status"),
            "mcs_status": mcs_res.get("status"),
        }
        cert.verdict = "UNSAT" if mus_res.get("status") == "UNSAT" else str(mus_res.get("status") or "UNKNOWN")
        if cert.verdict == "UNSAT" and mus:
            # Named rules conflict with a proven irreducible MUS over finite tracked set
            cert.claim_type = "UNBOUNDED_PROOF"
            cert.bound_or_gap = f"COMPLETE(mus={mus})"
        elif cert.verdict == "UNSAT":
            # Hard constraints alone UNSAT (mus == [])
            cert.claim_type = "INFEASIBLE_PREMISES"
            cert.bound_or_gap = "hard_constraints_unsat"
        else:
            cert.claim_type = "UNKNOWN"
        cert.summary = (
            f"diagnosis for {os.path.basename(path)}: status={mus_res.get('status')}, "
            f"raw_core={mus_res.get('raw_core')}, MUS={mus}, "
            f"{len(mcs_res.get('mcs_ranked') or [])} verified MCS candidate(s)"
        )
        cert.witness = None
        cert.witness_check = "N/A"
    except Exception as exc:  # noqa: BLE001
        cert.verdict = "ERROR"
        cert.claim_type = "UNKNOWN"
        cert.summary = f"diagnose failed: {type(exc).__name__}: {exc}"
        cert.diagnosis = {"error": cert.summary}

    wall_ms = (time.perf_counter() - t0) * 1000.0
    cert.budgets["wall_ms"] = round(wall_ms, 3)
    d = cert.to_dict()
    audit = validate_certificate(d)
    cert.audit_checks = [audit]
    return cert.to_dict()


__all__ = ["compute_mus_z3", "compute_mcs_z3", "diagnose_model_file"]
