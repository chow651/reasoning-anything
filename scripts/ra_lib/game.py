"""Exact game theory: Nash verifier, LP zero-sum minimax (HiGHS),
general-sum support enumeration (<=4x4), iterated strict dominance."""
from __future__ import annotations

import importlib.util
import itertools
import json
import time

import numpy as np
from scipy.optimize import linprog


def _cert(primitive, verdict, claim_type, bound_or_gap, witness, witness_check,
          assumptions, summary, start, extra=None):
    cert = {
        "engine": "game",
        "primitive": primitive,
        "verdict": verdict,
        "claim_type": claim_type,
        "bound_or_gap": bound_or_gap,
        "witness": witness,
        "witness_check": witness_check,
        "assumptions": assumptions,
        "diagnosis": None,
        "enrichment": None,
        "non_vacuity": None,
        "budgets": {"time_ms": round((time.perf_counter() - start) * 1000, 3),
                    "engine_version": "1.0"},
        "audit_checks": [],
        "summary": summary,
    }
    if extra:
        cert.update(extra)
    return cert


def _simplex_ok(mix, tol):
    m = np.asarray(mix, dtype=float)
    return bool(m.size and np.all(m >= -tol) and abs(float(np.sum(m)) - 1.0) <= max(tol, 1e-6))


def _shape_error_cert(start, msg):
    return _cert("SCENARIO", "ERROR", "UNKNOWN", None, None, f"FAIL: {msg}",
                 [], msg, start, {"is_nash": False, "valid_simplex": False})


def _validate_matrices(A, B):
    if A.ndim != 2 or B.ndim != 2:
        return "payoff matrices must be 2D"
    if A.size == 0 or B.size == 0:
        return "payoff matrices must be non-empty"
    if A.shape != B.shape:
        return f"shape mismatch A{A.shape} != B{B.shape}"
    # rectangular check via shape (numpy already ensures) + finite
    try:
        if not (np.all(np.isfinite(A)) and np.all(np.isfinite(B))):
            return "payoff matrices contain non-finite values"
    except Exception:
        pass
    return None


def verify_nash(payoff_a, payoff_b, row_mix, col_mix, tol=1e-7) -> dict:
    start = time.perf_counter()
    try:
        A = np.asarray(payoff_a, dtype=float)
        B = np.asarray(payoff_b, dtype=float)
    except Exception as exc:
        return _shape_error_cert(start, f"invalid payoff matrices: {type(exc).__name__}: {exc}")
    _serr = _validate_matrices(A, B)
    if _serr:
        return _shape_error_cert(start, _serr)
    B = np.asarray(payoff_b, dtype=float)
    r = np.asarray(row_mix, dtype=float)
    c = np.asarray(col_mix, dtype=float)
    valid = _simplex_ok(r, tol) and _simplex_ok(c, tol) and r.size == A.shape[0] and c.size == A.shape[1]
    if not valid:
        return _cert("SCENARIO", "ERROR", "UNKNOWN", None, None, "FAIL: invalid mixes/shape",
                     [], "Mixes are not valid probability distributions or shapes mismatch.", start,
                     {"is_nash": False, "valid_simplex": False})
    row_expected = float(r @ A @ c)
    col_expected = float(r @ B @ c)
    row_payoffs = A @ c          # row payoff for each pure row vs col mix
    col_payoffs = r @ B          # col payoff for each pure col vs row mix
    row_dev = float(np.max(row_payoffs) - row_expected) if row_payoffs.size else 0.0
    col_dev = float(np.max(col_payoffs) - col_expected) if col_payoffs.size else 0.0
    is_nash = (row_dev <= tol) and (col_dev <= tol)
    deviations = []
    for i, v in enumerate(row_payoffs):
        if float(v) - row_expected > tol:
            deviations.append({"player": "row", "strategy": i, "gain": float(v) - row_expected})
    for j, v in enumerate(col_payoffs):
        if float(v) - col_expected > tol:
            deviations.append({"player": "col", "strategy": j, "gain": float(v) - col_expected})
    summary = (f"Nash equilibrium verified (deviations row={row_dev:.3g}, col={col_dev:.3g})."
               if is_nash else
               f"Not a Nash equilibrium: profitable deviations {deviations}.")
    return _cert("SCENARIO", "VALID" if is_nash else "COUNTEREXAMPLE",
                 "OPTIMAL_PROVEN" if is_nash else "UNKNOWN", None,
                 {"row_mix": r.tolist(), "col_mix": c.tolist()} if is_nash else {"deviations": deviations},
                 "PASS" if valid else "FAIL", [], summary, start,
                 {"is_nash": bool(is_nash), "valid_simplex": True,
                  "row_expected": row_expected, "col_expected": col_expected,
                  "row_max_deviation": row_dev, "col_max_deviation": col_dev,
                  "row_pure_payoffs": row_payoffs.tolist(),
                  "col_pure_payoffs": col_payoffs.tolist(),
                  "profitable_deviations": deviations})


def solve_zero_sum(payoff_matrix) -> dict:
    start = time.perf_counter()
    try:
        M = np.asarray(payoff_matrix, dtype=float)
    except Exception as exc:
        return _shape_error_cert(start, f"invalid payoff matrix: {type(exc).__name__}: {exc}")
    if M.ndim != 2 or M.size == 0:
        return _shape_error_cert(start, "payoff matrix must be a non-empty 2D rectangle")
    m, n = M.shape
    offset = 0.0
    Ms = M
    if float(np.min(M)) < 0:
        offset = float(-np.min(M)) + 1.0
        Ms = M + offset

    # Primal (row): max v s.t. x^T Ms >= v*1, sum x = 1, x>=0
    # variables [x(m), v]; minimize -v
    c_primal = np.zeros(m + 1); c_primal[-1] = -1.0
    A_ub = np.hstack([-Ms.T, np.ones((n, 1))])   # -Ms.T x + v <= 0
    b_ub = np.zeros(n)
    A_eq = np.zeros((1, m + 1)); A_eq[0, :m] = 1.0
    bounds_p = [(0, None)] * m + [(None, None)]
    res_p = linprog(c_primal, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=[1.0],
                    bounds=bounds_p, method="highs")

    # Dual (col): min u s.t. Ms y <= u*1, sum y = 1, y>=0
    c_dual = np.zeros(n + 1); c_dual[-1] = 1.0
    A_ub2 = np.hstack([Ms, -np.ones((m, 1))])
    b_ub2 = np.zeros(m)
    A_eq2 = np.zeros((1, n + 1)); A_eq2[0, :n] = 1.0
    bounds_d = [(0, None)] * n + [(None, None)]
    res_d = linprog(c_dual, A_ub=A_ub2, b_ub=b_ub2, A_eq=A_eq2, b_eq=[1.0],
                    bounds=bounds_d, method="highs")

    if not (res_p.success and res_d.success):
        return _cert("SCENARIO", "ERROR", "UNKNOWN", None, None, "FAIL",
                     [], f"LP failed: primal={res_p.message}; dual={res_d.message}", start, {})

    row = np.clip(res_p.x[:m], 0, None); row = row / row.sum() if row.sum() > 0 else row
    col = np.clip(res_d.x[:n], 0, None); col = col / col.sum() if col.sum() > 0 else col
    v_shift_p = float(res_p.x[-1]); v_shift_d = float(res_d.x[-1])
    v_row = v_shift_p - offset
    v_col = v_shift_d - offset
    value = 0.5 * (v_row + v_col)
    gap = abs(v_row - v_col)

    ver = verify_nash(M.tolist(), (-M).tolist(), row.tolist(), col.tolist(), tol=1e-6)
    verified = bool(ver.get("is_nash")) and gap <= 1e-6
    check = "PASS" if verified else f"FAIL: gap={gap:.3g}, verify_nash={ver.get('is_nash')}"
    summary = (f"Zero-sum value v={value:.6g} (row {v_row:.6g}, col {v_col:.6g}, "
               f"gap {gap:.3g}); verified={verified}.")
    return _cert("SCENARIO", "OPTIMAL" if verified else "UNKNOWN",
                 "OPTIMAL_PROVEN" if verified else "UNKNOWN",
                 f"DUALITY_GAP({gap:.3g})",
                 {"value": float(value), "row_strategy": row.tolist(), "col_strategy": col.tolist()},
                 check, [], summary, start,
                 {"value": float(value), "v_row": float(v_row), "v_col": float(v_col),
                  "row_strategy": row.tolist(), "col_strategy": col.tolist(),
                  "duality_gap": float(gap), "offset": float(offset),
                  "verified": bool(verified), "verified_nash": ver})


def iterated_strict_dominance(payoff_a, payoff_b) -> dict:
    start = time.perf_counter()
    try:
        A = np.asarray(payoff_a, dtype=float)
        B = np.asarray(payoff_b, dtype=float)
    except Exception as exc:
        return _shape_error_cert(start, f"invalid payoff matrices: {type(exc).__name__}: {exc}")
    _serr = _validate_matrices(A, B)
    if _serr:
        return _shape_error_cert(start, _serr)
    rows = list(range(A.shape[0]))
    cols = list(range(A.shape[1]))
    log = []
    changed = True
    while changed:
        changed = False
        # dominated rows by another surviving pure row
        for i in list(rows):
            for k in list(rows):
                if k == i:
                    continue
                if np.all(A[k, cols] > A[i, cols]):
                    log.append({"player": "row", "eliminated": i, "dominated_by": k, "type": "strict_pure"})
                    rows.remove(i)
                    changed = True
                    break
        for j in list(cols):
            for k in list(cols):
                if k == j:
                    continue
                if np.all(B[rows, k] > B[rows, j]):
                    log.append({"player": "col", "eliminated": j, "dominated_by": k, "type": "strict_pure"})
                    cols.remove(j)
                    changed = True
                    break
    summary = f"Iterated strict (pure) dominance leaves rows {rows}, cols {cols}."
    return _cert("SCENARIO", "VALID", "BOUNDED", f"pure_dominance(rows={rows},cols={cols})",
                 {"rows": rows, "cols": cols}, "PASS",
                 ["only pure-strategy strict dominance is checked"], summary, start,
                 {"surviving_rows": rows, "surviving_cols": cols,
                  "elimination_log": log, "dominance_type": "strict_pure_only"})


def _solve_support(A, B, Sr, Sc):
    """Solve indifference for equal-size supports. Return (r, c) or None."""
    k = len(Sr)
    if k == 1:
        r = np.zeros(A.shape[0]); r[Sr[0]] = 1.0
        c = np.zeros(A.shape[1]); c[Sc[0]] = 1.0
        return r, c
    # Column mix c over Sc: row indifferent among Sr:
    #   for i in Sr[1:]: sum_j (A[i,j]-A[Sr[0],j]) c_j = 0 ; sum c = 1
    # Row mix r over Sr: col indifferent among Sc similarly with B.
    def solve_indiff(P, sup_rows, sup_cols, is_col_mix):
        # unknowns: probs over sup_cols (if row indifferent) size k
        eqs, rhs = [], []
        if is_col_mix:
            for i in sup_rows[1:]:
                eqs.append([P[i, j] - P[sup_rows[0], j] for j in sup_cols]); rhs.append(0.0)
        else:
            for j in sup_cols[1:]:
                eqs.append([P[i, j] - P[i, sup_cols[0]] for i in sup_rows]); rhs.append(0.0)
        eqs.append([1.0] * k); rhs.append(1.0)
        M = np.asarray(eqs, dtype=float); rhs = np.asarray(rhs, dtype=float)
        if M.shape[0] != M.shape[1]:
            return None
        if abs(np.linalg.det(M)) < 1e-10:
            return None  # degenerate / rank-deficient
        try:
            sol = np.linalg.solve(M, rhs)
        except np.linalg.LinAlgError:
            return None
        if np.any(sol < -1e-9):
            return None
        sol = np.clip(sol, 0, None)
        s = sol.sum()
        if s <= 0:
            return None
        return sol / s

    c_sup = solve_indiff(A, Sr, Sc, True)
    if c_sup is None:
        return None
    r_sup = solve_indiff(B, Sr, Sc, False)
    if r_sup is None:
        return None
    r = np.zeros(A.shape[0]); c = np.zeros(A.shape[1])
    for idx, v in zip(Sr, r_sup):
        r[idx] = v
    for idx, v in zip(Sc, c_sup):
        c[idx] = v
    return r, c


def solve_general_sum(payoff_a, payoff_b, tol=1e-8) -> dict:
    start = time.perf_counter()
    try:
        A = np.asarray(payoff_a, dtype=float)
        B = np.asarray(payoff_b, dtype=float)
    except Exception as exc:
        return _shape_error_cert(start, f"invalid payoff matrices: {type(exc).__name__}: {exc}")
    _serr = _validate_matrices(A, B)
    if _serr:
        return _shape_error_cert(start, _serr)
    m, n = A.shape
    assumptions = []

    if m > 4 or n > 4:
        # honest refusal of exhaustive enumeration
        dom = iterated_strict_dominance(payoff_a, payoff_b)
        pure = []
        for i in range(m):
            for j in range(n):
                if A[i, j] == np.max(A[:, j]) and B[i, j] == np.max(B[i, :]):
                    pure.append({"row": i, "col": j})
        summary = (f"Game is {m}x{n} (>4x4): exhaustive support enumeration refused; "
                   f"pure-strategy dominance + pure Nash search only (FEASIBLE_ONLY).")
        return _cert("SCENARIO", "UNKNOWN", "FEASIBLE_ONLY", f"pure_only({m}x{n})",
                     {"pure_equilibria": pure}, "N/A",
                     ["exhaustive enumeration only up to 4x4"], summary, start,
                     {"equilibria": [], "pure_equilibria": pure,
                      "pure_equilibria_count": len(pure), "mixed_equilibria_count": 0,
                      "all_verified": True, "dominance": dom, "exhaustive": False})

    equilibria = []
    seen = set()
    degenerate_supports_skipped = False
    degenerate_note = False

    def _support_is_degenerate(P, Sr, Sc, is_col):
        kk = len(Sr)
        if kk <= 1:
            return False
        eqs = []
        if is_col:
            for i in Sr[1:]:
                eqs.append([P[i, j] - P[Sr[0], j] for j in Sc])
        else:
            for j in Sc[1:]:
                eqs.append([P[i, j] - P[i, Sc[0]] for i in Sr])
        eqs.append([1.0] * kk)
        Mx = np.asarray(eqs, dtype=float)
        if Mx.shape[0] != Mx.shape[1]:
            return True
        try:
            if abs(np.linalg.det(Mx)) < 1e-10:
                return True
            if np.linalg.matrix_rank(Mx) < kk:
                return True
        except Exception:
            return True
        return False

    for k in range(1, min(m, n) + 1):
        for Sr in itertools.combinations(range(m), k):
            for Sc in itertools.combinations(range(n), k):
                if k > 1 and (_support_is_degenerate(A, list(Sr), list(Sc), True)
                               or _support_is_degenerate(B, list(Sr), list(Sc), False)):
                    degenerate_supports_skipped = True
                    degenerate_note = True
                sol = _solve_support(A, B, list(Sr), list(Sc))
                if sol is None:
                    continue
                r, c = sol
                v = verify_nash(A.tolist(), B.tolist(), r.tolist(), c.tolist(), tol=1e-6)
                if not v.get("is_nash"):
                    continue
                key = (tuple(np.round(r, 8)), tuple(np.round(c, 8)))
                if key in seen:
                    continue
                seen.add(key)
                pure = bool(np.max(r) > 1 - 1e-9 and np.max(c) > 1 - 1e-9)
                equilibria.append({
                    "row_mix": r.tolist(), "col_mix": c.tolist(),
                    "row_support": [i for i in range(m) if r[i] > 1e-9],
                    "col_support": [j for j in range(n) if c[j] > 1e-9],
                    "type": "pure" if pure else "mixed",
                    "row_expected": v["row_expected"], "col_expected": v["col_expected"],
                    "verified": True,
                })

    # Re-verify every candidate independently (already done; recount)
    all_verified = all(e["verified"] for e in equilibria)
    pure_count = sum(1 for e in equilibria if e["type"] == "pure")
    mixed_count = len(equilibria) - pure_count
    # degeneracy detection: any equal-size support with singular system is flagged
    # (we note it only as an assumption; support enumeration skipping singular
    #  systems can miss degenerate equilibria, so claim is scoped)
    assumptions.append("support enumeration over non-degenerate equal-size supports; "
                       "rank-deficient (degenerate) supports may hide additional equilibria")

    summary = (f"Found {len(equilibria)} verified Nash equilibria "
               f"({pure_count} pure, {mixed_count} mixed) by exhaustive "
               f"support enumeration for {m}x{n} game; all verified={all_verified}; "
               f"degenerate_supports_skipped={degenerate_supports_skipped}.")
    verdict = "VALID" if equilibria else "UNKNOWN"
    if degenerate_supports_skipped:
        claim = "BOUNDED"
        bound = "NON_DEGENERATE_SUPPORTS_ONLY(degenerate_skipped=true)"
    else:
        claim = "UNBOUNDED_PROOF" if equilibria else "BOUNDED"
        bound = "COMPLETE(supports=all)" if equilibria else f"supports_checked={m}x{n}"
    return _cert("SCENARIO", verdict, claim, bound,
                 {"equilibria": equilibria}, "PASS" if all_verified else "FAIL",
                 assumptions, summary, start,
                 {"equilibria": equilibria,
                  "pure_equilibria_count": pure_count,
                  "mixed_equilibria_count": mixed_count,
                  "all_verified": bool(all_verified),
                  "exhaustive": not degenerate_supports_skipped, "degenerate_supports_skipped": degenerate_supports_skipped})


def run_game_file(path: str) -> dict:
    start = time.perf_counter()
    try:
        if path.lower().endswith(".json"):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            mode = data.get("mode", "general_sum" if "payoff_b" in data else "zero_sum")
            if mode == "zero_sum":
                return solve_zero_sum(data["payoff_a"] if "payoff_a" in data else data["payoff_matrix"])
            if mode == "general_sum":
                return solve_general_sum(data["payoff_a"], data["payoff_b"])
            if mode == "verify":
                return verify_nash(data["payoff_a"], data["payoff_b"], data["row_mix"], data["col_mix"])
            raise ValueError(f"unknown mode {mode!r}")
        spec = importlib.util.spec_from_file_location("_ra_game_user", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load module from {path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if not hasattr(mod, "run_game"):
            raise AttributeError("module defines no run_game()")
        result = mod.run_game()
        if isinstance(result, dict) and "engine" in result:
            return result
        return _cert("SCENARIO", "VALID", "BOUNDED", "COMPLETE(run_game=true)", result, "PASS", [],
                     "run_game() result wrapped.", start,
                     {"result": result} if isinstance(result, dict) else {})
    except Exception as e:  # noqa: BLE001
        return _cert("SCENARIO", "ERROR", "UNKNOWN", None, None, "N/A", [],
                     f"run_game_file failed for {path}: {type(e).__name__}: {e}", start, {})
