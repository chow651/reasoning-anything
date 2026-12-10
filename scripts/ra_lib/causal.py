"""Pearl causal DAG analysis: backdoor criterion (d-separation on the
mutilated graph G_X_) and SCM factual / interventional counterfactuals.
NetworkX 3.6 exposes nx.is_d_separator(G, x, y, z) (also d_separated in
older versions); both are supported via a shim.
"""
from __future__ import annotations

import importlib.util
import itertools
import json
import time

import networkx as nx


def _is_dsep(G, x, y, z) -> bool:
    fn = getattr(nx, "is_d_separator", None) or getattr(nx, "d_separated", None) \
        or getattr(nx, "d_separation", None)
    if fn is None:
        raise RuntimeError("no d-separation function available in networkx")
    # nx.is_d_separator(G, x, y, z); nx.d_separated(G, x, y, z) same order.
    try:
        return bool(fn(G, {x}, {y}, set(z)))
    except TypeError:
        return bool(fn(G, x, y, z))


def _cert(primitive, verdict, claim_type, witness, witness_check, assumptions,
          summary, start, extra=None):
    cert = {
        "engine": "causal",
        "primitive": primitive,
        "verdict": verdict,
        "claim_type": claim_type,
        "bound_or_gap": None,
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


def _undirected_paths(G: nx.DiGraph, src, dst):
    UG = G.to_undirected()
    try:
        return [list(p) for p in nx.all_simple_paths(UG, src, dst)]
    except Exception:
        return []


def _backdoor_paths(G, treatment, outcome):
    """Undirected paths from treatment to outcome whose first step is an
    incoming edge into treatment (treatment <- next ... outcome)."""
    out = []
    for p in _undirected_paths(G, treatment, outcome):
        if len(p) < 2:
            continue
        if G.has_edge(p[1], treatment):  # p[1] -> treatment  ==  treatment <- p[1]
            out.append(p)
    return out


def _path_blocked(G, path, Z):
    """Check path blocking by Z (collider/non-collider rules).

    A path is blocked if some non-collider on it is in Z, or some collider
    on it is not in Z and has no descendant in Z (X-Man / Pearl rules).
    """
    Z = set(Z)
    desc = {n: nx.descendants(G, n) for n in G.nodes}
    for i in range(1, len(path) - 1):
        prev, cur, nxt = path[i - 1], path[i], path[i + 1]
        is_collider = G.has_edge(prev, cur) and G.has_edge(nxt, cur)
        if is_collider:
            if cur not in Z and not (desc.get(cur, set()) & Z):
                return True  # collider not conditioned on -> blocked
        else:
            if cur in Z:
                return True  # non-collider conditioned on -> blocked
    return False


def analyze_backdoor(edges, treatment, outcome, unobserved=None) -> dict:
    start = time.perf_counter()
    unobserved = list(unobserved or [])
    G = nx.DiGraph()
    G.add_edges_from([(str(u), str(v)) for u, v in edges])
    treatment, outcome = str(treatment), str(outcome)
    unobserved = [str(u) for u in unobserved]

    if treatment not in G or outcome not in G:
        return _cert("CAUSAL", "ERROR", "UNKNOWN", None, "N/A", [],
                     f"Nodes missing: treatment={treatment!r} in graph={treatment in G}, "
                     f"outcome={outcome!r} in graph={outcome in G}.", start, {})
    if not nx.is_directed_acyclic_graph(G):
        return _cert("CAUSAL", "ERROR", "UNKNOWN", None, "N/A", [],
                     "Graph is not a DAG (cycle detected); backdoor analysis refuses.", start, {})

    descendants_t = set(nx.descendants(G, treatment))
    # Mutilate outgoing edges of treatment: G_{\underline{X}}
    Gm = G.copy()
    Gm.remove_edges_from([(treatment, s) for s in list(G.successors(treatment))])

    backdoor = _backdoor_paths(G, treatment, outcome)
    reachable = nx.has_path(G, treatment, outcome) if treatment in G else False

    candidates = [n for n in G.nodes
                  if n not in (treatment, outcome)
                  and n not in descendants_t
                  and n not in unobserved]

    # Search subsets smallest-first. Cap: full powerset if <=14 candidates,
    # else subsets up to size 3 plus greedy note (honest bound).
    cap_note = None
    subsets = []
    if len(candidates) <= 14:
        for r in range(0, len(candidates) + 1):
            for comb in itertools.combinations(candidates, r):
                subsets.append(list(comb))
    else:
        cap_note = (f"candidate count {len(candidates)} > 14: searched subsets of size <=3 only")
        for r in range(0, 4):
            for comb in itertools.combinations(candidates, r):
                subsets.append(list(comb))

    valid_sets = []
    for Z in subsets:
        try:
            separated = _is_dsep(Gm, treatment, outcome, set(Z))
        except Exception:
            continue
        if separated:
            # minimal: no proper subset already valid
            if not any(set(v) < set(Z) for v in valid_sets):
                valid_sets.append(sorted(Z))
    # keep only minimal (by inclusion)
    minimal = [v for v in valid_sets
               if not any(set(o) < set(v) for o in valid_sets if o is not v)]
    minimal_sorted = sorted(minimal, key=lambda s: (len(s), s))

    unblocked_when_none = []
    if not minimal_sorted:
        # Assumption-free check: with Z = all candidates (observed), which
        # backdoor paths remain open? Those are the exact blockers.
        cand_set = set(candidates)
        for p in backdoor:
            if not _path_blocked(G, p, cand_set):
                unblocked_when_none.append(p)
        if not unblocked_when_none and backdoor:
            # d-sep and path check disagree, or collider subtleties: report
            # paths through unobserved nodes first
            for p in backdoor:
                if any(n in unobserved for n in p):
                    unblocked_when_none.append(p)
        if not unblocked_when_none:
            unblocked_when_none = backdoor

    if minimal_sorted:
        # sanity: empty set counts only if no backdoor paths at all
        summary = (f"Effect of {treatment!r} on {outcome!r} is identifiable by "
                   f"backdoor adjustment; minimal sets: {minimal_sorted}.")
        return _cert("CAUSAL", "VALID", "UNBOUNDED_PROOF",
                     {"minimal_adjustment_sets": minimal_sorted}, "PASS",
                     ([cap_note] if cap_note else []), summary, start,
                     {"identifiable": True,
                      "minimal_adjustment_sets": minimal_sorted,
                      "adjustment_sets": minimal_sorted,
                      "backdoor_paths": backdoor,
                      "unblocked_backdoor_paths": [],
                      "descendants_of_treatment": sorted(descendants_t),
                      "candidates": candidates,
                      "treatment_reaches_outcome": bool(reachable),
                      "unobserved": unobserved})
    # Not identifiable from observed data
    unobs_in_paths = [p for p in unblocked_when_none if any(n in unobserved for n in p)]
    reason = (f"No observed subset blocks all backdoor paths. "
              f"Unblocked backdoor paths: {unblocked_when_none}."
              + (f" Paths through unobserved {unobserved}: {unobs_in_paths}." if unobs_in_paths else "")
              + (f" ({cap_note})" if cap_note else ""))
    assumptions = []
    if unobserved:
        assumptions.append(f"unobserved variables {unobserved} cannot be conditioned on")
    return _cert("CAUSAL", "NOT_IDENTIFIABLE", "NOT_IDENTIFIABLE",
                 {"unblocked_backdoor_paths": unblocked_when_none}, "N/A",
                 assumptions, reason, start,
                 {"identifiable": False,
                  "minimal_adjustment_sets": [],
                  "backdoor_paths": backdoor,
                  "unblocked_backdoor_paths": unblocked_when_none,
                  "descendants_of_treatment": sorted(descendants_t),
                  "candidates": candidates,
                  "treatment_reaches_outcome": bool(reachable),
                  "unobserved": unobserved})


def evaluate_scm_counterfactual(equations, topo_order, exogenous, intervention,
                                query_var) -> dict:
    start = time.perf_counter()
    exogenous = {str(k): float(v) for k, v in exogenous.items()}
    intervention = {str(k): float(v) for k, v in intervention.items()}

    def run(intervene: dict):
        vals = dict(exogenous)
        for var in topo_order:
            var = str(var)
            if var in intervene:
                vals[var] = float(intervene[var])
            elif var in equations:
                vals[var] = float(equations[var](dict(vals)))
            elif var in exogenous:
                vals[var] = float(exogenous[var])
            else:
                raise KeyError(f"no equation or exogenous value for {var!r}")
        # exogenous vars not in topo_order still available for equations
        merged = dict(exogenous)
        merged.update(vals)
        return merged

    try:
        factual_all = run({})
        # factual run should include exogenous-only vars used downstream
        cf_all = run(intervention)
    except Exception as e:  # noqa: BLE001
        return _cert("CAUSAL", "ERROR", "UNKNOWN", None, "N/A", [],
                     f"SCM evaluation failed: {type(e).__name__}: {e}", start, {})

    factual = float(factual_all[query_var])
    cf = float(cf_all[query_var])
    effect = cf - factual
    witness = {"factual": factual, "counterfactual": cf, "effect": effect,
               "factual_trace": factual_all, "counterfactual_trace": cf_all}
    summary = (f"do({intervention}) on {query_var!r}: factual={factual:.6g}, "
               f"counterfactual={cf:.6g}, effect={effect:.6g}.")
    return _cert("CAUSAL", "VALID", "FEASIBLE_ONLY", witness, "PASS", [],
                 summary, start,
                 {"factual": factual, "counterfactual": cf, "effect": effect,
                  "causal_effect": effect,
                  "factual_trace": factual_all, "counterfactual_trace": cf_all,
                  "query_var": query_var, "intervention": intervention})


def run_causal_file(path: str) -> dict:
    start = time.perf_counter()
    try:
        if path.lower().endswith(".json"):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return analyze_backdoor(
                [tuple(e) for e in data["edges"]], data["treatment"], data["outcome"],
                data.get("unobserved"))
        spec = importlib.util.spec_from_file_location("_ra_causal_user", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load module from {path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if not hasattr(mod, "run_causal"):
            raise AttributeError("module defines no run_causal()")
        result = mod.run_causal()
        if isinstance(result, dict) and "engine" in result:
            return result
        return _cert("CAUSAL", "VALID", "BOUNDED", result, "PASS", [],
                     "run_causal() result wrapped.", start,
                     {"result": result} if isinstance(result, dict) else {})
    except Exception as e:  # noqa: BLE001
        return _cert("CAUSAL", "ERROR", "UNKNOWN", None, "N/A", [],
                     f"run_causal_file failed for {path}: {type(e).__name__}: {e}", start, {})
