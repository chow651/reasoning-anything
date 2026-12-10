"""Certificate contract: claim types, verdicts, assumptions, audit validation."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class ClaimType(StrEnum):
    UNBOUNDED_PROOF = "UNBOUNDED_PROOF"
    BOUNDED = "BOUNDED"
    OPTIMAL_PROVEN = "OPTIMAL_PROVEN"
    OPTIMAL_WITHIN_GAP = "OPTIMAL_WITHIN_GAP"
    FEASIBLE_ONLY = "FEASIBLE_ONLY"
    NOT_IDENTIFIABLE = "NOT_IDENTIFIABLE"
    INFEASIBLE_PREMISES = "INFEASIBLE_PREMISES"
    COUNTEREXAMPLE = "COUNTEREXAMPLE"
    BOUND_NOT_ATTAINED = "BOUND_NOT_ATTAINED"
    UNKNOWN = "UNKNOWN"


class Verdict(StrEnum):
    SAT = "SAT"
    UNSAT = "UNSAT"
    OPTIMAL = "OPTIMAL"
    VALID = "VALID"
    COUNTEREXAMPLE = "COUNTEREXAMPLE"
    UNKNOWN = "UNKNOWN"
    ERROR = "ERROR"
    WITNESS_MISMATCH = "WITNESS_MISMATCH"
    NOT_IDENTIFIABLE = "NOT_IDENTIFIABLE"


@dataclass
class AssumptionRecord:
    id: str
    nl: str
    kind: str  # "C_exp" | "C_imp" | "premise" | "invariant"
    active: bool
    waived: bool = False
    waive_reason: str = ""
    cost: float = 1.0


@dataclass
class AuditCertificate:
    engine: str = ""
    primitive: str = ""
    verdict: str = ""
    claim_type: str = ""
    bound_or_gap: str | None = None
    witness: Any | None = None
    witness_check: str = "N/A"  # "PASS" | "FAIL: ..." | "N/A"
    assumptions: list[dict] = field(default_factory=list)
    diagnosis: dict | None = None
    enrichment: dict | None = None
    non_vacuity: dict | None = None
    budgets: dict = field(default_factory=dict)
    audit_checks: list[dict] = field(default_factory=list)
    summary: str = ""
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        extra = d.pop("extra", {}) or {}
        merged = dict(d)
        for k, v in extra.items():
            merged.setdefault(k, v)
        return merged

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False, default=str)


_UNBOUNDED_WORDS = {"", "none", "unbounded", "inf", "infinity", "infinite", "-inf"}


def _is_bounded_engine(engine: str) -> bool:
    e = (engine or "").strip().lower()
    if e in {"mc", "explorer", "bounded", "model_checker", "model-checker", "modelchecker"}:
        return True
    tokens = ("explorer", "bounded", "model_checker", "model-checker", "modelchecker")
    if any(t in e for t in tokens):
        return True
    # bare MC engine names like "mc-explorer" or "bmc"
    if "mc" in e.split("-")[0].split("_") or e.startswith("bmc"):
        return True
    return False


def _timeout_occurred(cert: dict) -> bool:
    budgets = cert.get("budgets") or {}
    if isinstance(budgets, dict):
        for key in ("timeout_occurred", "timed_out", "timeout", "timedout"):
            if budgets.get(key):
                return True
    for key in ("timeout_occurred", "timed_out", "timeout"):
        if cert.get(key):
            return True
    return False


def _indicates_finite_bound(bound_or_gap: Any) -> bool:
    if bound_or_gap is None:
        return False
    if isinstance(bound_or_gap, (int, float)):
        return bound_or_gap not in (float("inf"), float("-inf"))
    if isinstance(bound_or_gap, dict):
        for key in ("bound", "upper", "lower", "value", "gap", "gap_pct"):
            v = bound_or_gap.get(key)
            if isinstance(v, (int, float)) and v not in (float("inf"), float("-inf")):
                return True
        return False
    s = str(bound_or_gap).strip().lower()
    if s in _UNBOUNDED_WORDS:
        return False
    # Any numeric content in a bound/gap string (e.g. "100", "gap=0.0", "bound=3.5")
    return bool(re.search(r"\d", s))


def _reported_gap(bound_or_gap: Any) -> float | None:
    if isinstance(bound_or_gap, dict):
        for key in ("gap", "gap_pct", "gap_percent"):
            v = bound_or_gap.get(key)
            if isinstance(v, (int, float)):
                return float(v)
        return None
    if isinstance(bound_or_gap, (int, float)):
        return None
    if bound_or_gap is None:
        return None
    s = str(bound_or_gap).strip().lower()
    m = re.search(r"gap[^0-9\-]*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)", s)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return None
    return None


def _premise_explicitly_unchecked(cert: dict) -> bool:
    stack: list[Any] = [cert.get("budgets"), cert.get("diagnosis"), cert.get("enrichment")]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                lk = str(k).lower()
                if "premise" in lk and isinstance(v, bool) and not v:
                    return True
                stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return False


def validate_certificate(cert: dict) -> dict:
    """Strict mechanical consistency audit of a certificate dict."""
    if hasattr(cert, "to_dict"):
        cert = cert.to_dict()  # type: ignore[attr-defined]
    if not isinstance(cert, dict):
        return {"ok": False, "errors": ["certificate is not a dict"], "warnings": []}

    errors: list[str] = []
    warnings: list[str] = []

    verdict = str(cert.get("verdict") or "").strip().upper()
    claim = str(cert.get("claim_type") or "").strip().upper()
    engine = str(cert.get("engine") or "")
    primitive = str(cert.get("primitive") or "").strip().upper()
    witness = cert.get("witness")
    witness_check = str(cert.get("witness_check") or "N/A")
    bound_or_gap = cert.get("bound_or_gap")

    for req in ("engine", "primitive", "verdict", "claim_type"):
        if not str(cert.get(req) or "").strip():
            errors.append(f"missing required field: {req}")

    # Enum legality (P0-5)
    _verdict_values = {v.value for v in Verdict}
    _claim_values = {c.value for c in ClaimType}
    if verdict and verdict not in _verdict_values:
        errors.append(f"illegal verdict enum: {verdict!r} (allowed: {sorted(_verdict_values)})")
    if claim and claim not in _claim_values:
        errors.append(f"illegal claim_type enum: {claim!r} (allowed: {sorted(_claim_values)})")

    # BOUNDED requires a bound (P0-5)
    if claim == "BOUNDED":
        if bound_or_gap is None or (isinstance(bound_or_gap, str) and not bound_or_gap.strip()):
            errors.append("BOUNDED claim with empty/missing bound_or_gap")

    _bound_str = str(bound_or_gap or "")
    _is_complete_explorer = (
        (engine or "").strip().lower() == "explorer"
        and _bound_str.startswith("COMPLETE(")
        and "max_depth" not in _bound_str
    )
    _is_truncated = _timeout_occurred(cert) or any(
        tok in _bound_str.lower() for tok in ("max_depth", "max_states", "truncated", "bounded(")
    ) or _bound_str.strip().upper().startswith("BOUNDED")

    # UNBOUNDED_PROOF must be genuinely unbounded: no finite bound/gap,
    # no bounded engine, no timeout.
    if claim == "UNBOUNDED_PROOF":
        if verdict in {"UNKNOWN", "ERROR", "NOT_IDENTIFIABLE", "WITNESS_MISMATCH"}:
            errors.append(f"UNBOUNDED_PROOF claim with verdict {verdict!r}")
        if _is_truncated or _timeout_occurred(cert):
            errors.append("UNBOUNDED_PROOF claim but truncated/timeout")
        elif _is_complete_explorer:
            pass  # BFS drained entire finite reachable space
        elif engine.strip().lower() == "prob" or engine.strip().lower().startswith("mc"):
            errors.append(f"UNBOUNDED_PROOF claim from Monte Carlo/truncated engine {engine!r}")
        elif _is_bounded_engine(engine) and not _is_complete_explorer:
            errors.append(f"UNBOUNDED_PROOF claim from bounded engine {engine!r}")
        elif _indicates_finite_bound(bound_or_gap) and not _is_complete_explorer:
            # finite-looking bound_or_gap (excluding COMPLETE(...))
            if not _bound_str.startswith("COMPLETE("):
                errors.append(
                    f"UNBOUNDED_PROOF claim with finite bound_or_gap={bound_or_gap!r}"
                )
        if _timeout_occurred(cert):
            errors.append("UNBOUNDED_PROOF claim but a timeout occurred")

    # SAT / OPTIMAL / COUNTEREXAMPLE require a present, passing witness.
    if verdict in {"SAT", "OPTIMAL", "COUNTEREXAMPLE"}:
        if witness is None:
            errors.append(f"verdict {verdict} with no witness")
        if witness_check.startswith("FAIL"):
            errors.append(f"verdict {verdict} with failing witness_check: {witness_check}")

    # OPTIMAL_PROVEN requires zero gap (tolerance <=1e-7) and non-UNKNOWN.
    if claim == "OPTIMAL_PROVEN":
        gap = _reported_gap(bound_or_gap)
        if gap is not None and abs(gap) > 1e-7:
            errors.append(f"OPTIMAL_PROVEN claim with nonzero gap in bound_or_gap={bound_or_gap!r}")
        budgets = cert.get("budgets") or {}
        status = str(cert.get("status") or (budgets.get("status") if isinstance(budgets, dict) else "") or "").upper()
        if verdict == "UNKNOWN" or status == "UNKNOWN":
            errors.append("OPTIMAL_PROVEN claim with UNKNOWN status")

    # VALID gate (P0-4): allowed from VERIFY (premise checked), TEMPORAL+COMPLETE explorer,
    # or PROB/SCENARIO/CAUSAL/PROVE with witness_check == PASS.
    if verdict == "VALID":
        _valid_ok = False
        if primitive == "VERIFY" and not _premise_explicitly_unchecked(cert):
            _valid_ok = True
        elif primitive == "TEMPORAL" and (engine or "").strip().lower() == "explorer" and "COMPLETE(" in _bound_str:
            _valid_ok = True
        elif primitive in {"PROB", "SCENARIO", "CAUSAL", "PROVE"} and witness_check == "PASS":
            _valid_ok = True
        if not _valid_ok:
            if primitive == "VERIFY" and _premise_explicitly_unchecked(cert):
                errors.append("VALID verdict but premise feasibility was explicitly not checked")
            else:
                errors.append(
                    f"VALID verdict from primitive {primitive or '(missing)'!r} without required evidence "
                    "(VERIFY+premise-checked, TEMPORAL+explorer-COMPLETE, or PROB/SCENARIO/CAUSAL/PROVE with witness_check PASS)"
                )

    # COUNTEREXAMPLE claim gate (P0-5)
    if claim == "COUNTEREXAMPLE":
        if verdict != "COUNTEREXAMPLE":
            errors.append(f"claim_type COUNTEREXAMPLE with verdict {verdict!r} (must be COUNTEREXAMPLE)")
        if witness is None:
            errors.append("claim_type COUNTEREXAMPLE with no witness")
        if witness_check.startswith("FAIL"):
            errors.append(f"claim_type COUNTEREXAMPLE with failing witness_check: {witness_check}")

    # NOT_IDENTIFIABLE alignment (P1)
    if claim == "NOT_IDENTIFIABLE" and verdict != "NOT_IDENTIFIABLE":
        errors.append(f"claim_type NOT_IDENTIFIABLE requires verdict NOT_IDENTIFIABLE, got {verdict!r}")
    if verdict == "WITNESS_MISMATCH" and claim in {"UNBOUNDED_PROOF", "OPTIMAL_PROVEN"}:
        errors.append(f"WITNESS_MISMATCH verdict cannot carry claim {claim!r}")

    # Softer inconsistencies -> warnings.
    if claim == "OPTIMAL_PROVEN" and verdict not in {"OPTIMAL", "SAT", "UNKNOWN", ""}:
        warnings.append(f"OPTIMAL_PROVEN claim with verdict {verdict}")
    if claim == "FEASIBLE_ONLY" and verdict == "OPTIMAL":
        warnings.append("FEASIBLE_ONLY claim with OPTIMAL verdict; bound may be stronger than claimed")
    if verdict == "OPTIMAL" and claim == "OPTIMAL_WITHIN_GAP":
        gap = _reported_gap(bound_or_gap)
        if gap is None:
            warnings.append("OPTIMAL_WITHIN_GAP claim without a reported gap in bound_or_gap")
    if witness is not None and witness_check == "N/A" and verdict in {"SAT", "OPTIMAL", "COUNTEREXAMPLE"}:
        warnings.append("witness present but witness_check is N/A (independent check not run)")

    return {"ok": not errors, "errors": errors, "warnings": warnings}
