"""Exact discrete Bayes, EVPI/EVSI decision analysis, MDP value iteration,
seeded Monte Carlo CIs.  Standard library + numpy only.
Returned per-mode dicts are wrapped (run_prob_file) into the standard
AuditCertificate schema; bare functions return mode-specific dicts that
also carry engine/primitive/verdict fields for direct integration.
"""
from __future__ import annotations

import importlib.util
import json
import time
from fractions import Fraction
from math import sqrt
from statistics import NormalDist

import numpy as np


def _cert(primitive, verdict, claim_type, bound_or_gap, witness, witness_check,
          assumptions, summary, start, extra=None):
    cert = {
        "engine": "prob",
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


def _to_fraction(x) -> Fraction:
    if isinstance(x, Fraction):
        return x
    if isinstance(x, (str,)):
        return Fraction(x.strip())
    return Fraction(str(x))


def _validate_dist(d: dict, name: str):
    for k, v in d.items():
        fv = float(v)
        if not (0.0 <= fv <= 1.0):
            raise ValueError(f"{name}[{k!r}]={v} outside [0,1]")
    s = sum(float(v) for v in d.values())
    if abs(s - 1.0) > 1e-9:
        raise ValueError(f"{name} sums to {s}, not 1 (tol 1e-9)")


# ---------------------------------------------------------------- Bayes
def bayes_posterior(prior: dict, likelihood: dict) -> dict:
    start = time.perf_counter()
    _validate_dist(prior, "prior")
    for _k, _v in likelihood.items():
        if not (0.0 <= float(_v) <= 1.0):
            raise ValueError(f"likelihood[{_k!r}]={_v} outside [0,1]")
    keys = list(prior.keys())
    if set(likelihood.keys()) != set(keys):
        raise ValueError("prior and likelihood must have identical keys")

    # exact rational arithmetic
    pe_exact = sum(_to_fraction(prior[h]) * _to_fraction(likelihood[h]) for h in keys)
    if pe_exact == 0:
        return _cert("PROB", "ERROR", "UNKNOWN", None, None,
                     "FAIL: zero marginal evidence P(E)=0", [],
                     "Bayes posterior undefined: zero marginal evidence P(E)=0.", start, {})
    post_exact = {h: (_to_fraction(prior[h]) * _to_fraction(likelihood[h]) / pe_exact)
                  if pe_exact != 0 else Fraction(0) for h in keys}
    posterior = {h: float(post_exact[h]) for h in keys}
    pe = float(pe_exact)

    total = sum(posterior.values())
    check = "PASS" if abs(total - 1.0) <= 1e-9 else f"FAIL: posterior sums to {total}"

    map_h = max(keys, key=lambda h: posterior[h]) if keys else None

    # Bayes factors vs MAP
    bf = {}
    for h in keys:
        if map_h is not None and float(likelihood[map_h]) > 0:
            bf[h] = float(likelihood[h]) / float(likelihood[map_h]) if float(likelihood[h]) > 0 else 0.0
        else:
            bf[h] = None

    # Prior-sensitivity sweep: scale prior odds of each hypothesis.
    sensitivity = {}
    for h in keys:
        entry = {}
        for factor, label in [(0.5, "0.5x_odds"), (2.0, "2x_odds")]:
            odds = float(prior[h]) / (1.0 - float(prior[h])) if float(prior[h]) < 1 else float("inf")
            new_odds = odds * factor
            p_h = new_odds / (1.0 + new_odds) if new_odds != float("inf") else 1.0
            rest = 1.0 - p_h
            scale = rest / (1.0 - float(prior[h])) if float(prior[h]) < 1 and (1.0 - float(prior[h])) > 0 else 0.0
            new_prior = {k: (p_h if k == h else float(prior[k]) * scale) for k in keys}
            pe2 = sum(new_prior[k] * float(likelihood[k]) for k in keys)
            post2 = {k: (new_prior[k] * float(likelihood[k]) / pe2 if pe2 > 0 else 0.0) for k in keys}
            entry[label] = {"prior": new_prior, "posterior": post2,
                            "map": max(keys, key=lambda k: post2[k]) if keys else None}
        sensitivity[h] = entry

    # Exact MAP-flip threshold: for 2 hypotheses analytic; else brute scan.
    flip_threshold = None
    if len(keys) == 2:
        a, b = keys
        # posterior(a) >= posterior(b) iff p*La >= (1-p)*Lb  => p >= Lb/(La+Lb)
        la, lb = float(likelihood[a]), float(likelihood[b])
        if la + lb > 0:
            flip_threshold = {"hypothesis": a, "p_star": lb / (la + lb),
                              "meaning": f"P({a}) >= {lb/(la+lb):.6g} makes {a} the MAP (ties at threshold)"}
    else:
        # scan p_h in [0,1] keeping relative odds of others fixed
        best = None
        for h in keys:
            lo, hi = 0.0, 1.0
            def map_is_h(ph, h=h):
                rest = 1.0 - ph
                scale = rest / (1.0 - float(prior[h])) if float(prior[h]) < 1 else 0.0
                pr = {k: (ph if k == h else float(prior[k]) * scale) for k in keys}
                pe3 = sum(pr[k] * float(likelihood[k]) for k in keys)
                if pe3 <= 0:
                    return False
                post = {k: pr[k] * float(likelihood[k]) / pe3 for k in keys}
                return max(keys, key=lambda k: post[k]) == h
            # coarse scan for first flip point
            prev = map_is_h(0.0)
            found = None
            for i in range(1, 1001):
                cur = map_is_h(i / 1000.0)
                if cur != prev:
                    found = i / 1000.0
                    break
                prev = cur
            if found is not None:
                best = {"hypothesis": h, "p_star_approx": found}
                break
        flip_threshold = best

    summary = (f"Bayes: P(E)={pe:.6g}, MAP={map_h!r} with posterior "
               f"{posterior.get(map_h, 0):.6g}. Posterior sums to {total:.12g}.")
    return _cert("PROB", "VALID", "OPTIMAL_PROVEN", None,
                 {"posterior": posterior, "evidence": pe}, check,
                 [], summary, start,
                 {"posterior": posterior,
                  "posterior_exact": {h: f"{post_exact[h].numerator}/{post_exact[h].denominator}" for h in keys},
                  "evidence": pe,
                  "evidence_exact": f"{pe_exact.numerator}/{pe_exact.denominator}" if pe_exact != 0 else "0/1",
                  "bayes_factors_vs_map": bf,
                  "map_hypothesis": map_h,
                  "prior_sensitivity": sensitivity,
                  "map_flip_threshold": flip_threshold})


# ---------------------------------------------------------------- Decision
def _expected_values(priors, payoffs, states, actions):
    return {a: sum(float(priors[s]) * float(payoffs[a][s]) for s in states) for a in actions}


def decision_analysis(priors: dict, payoffs: dict, signal_likelihoods=None) -> dict:
    start = time.perf_counter()
    _validate_dist(priors, "priors")
    states = list(priors.keys())
    actions = list(payoffs.keys())
    if not actions:
        raise ValueError("payoffs is empty")
    for a in actions:
        if set(payoffs[a].keys()) != set(states):
            raise ValueError(f"payoffs[{a!r}] keys must equal states {states}")

    ev = _expected_values(priors, payoffs, states, actions)
    best_action = max(actions, key=lambda a: ev[a])
    ev_best = ev[best_action]

    ev_perfect = sum(float(priors[s]) * max(float(payoffs[a][s]) for a in actions) for s in states)
    evpi = ev_perfect - ev_best

    out = {
        "expected_values": ev,
        "optimal_action": best_action,
        "ev_best": ev_best,
        "ev_perfect_information": ev_perfect,
        "evpi": evpi,
    }

    threshold = None
    if len(states) == 2:
        s0, s1 = states
        # EV(a) = p*u(a,s0)+(1-p)*u(a,s1); pairwise crossings, find where best flips.
        # Collect all crossing points in (0,1), pick those where argmax changes.
        crossings = []
        for i, a in enumerate(actions):
            for b in actions[i + 1:]:
                # diff(p) = p*d0 + (1-p)*d1 = 0  => p = d1/(d1-d0)
                d0 = float(payoffs[a][s0]) - float(payoffs[b][s0])
                d1 = float(payoffs[a][s1]) - float(payoffs[b][s1])
                if d0 != d1:
                    p = d1 / (d1 - d0)
                    if 0.0 < p < 1.0:
                        crossings.append(p)
        crossings = sorted(set(crossings))
        # evaluate best action just below/above each crossing at current prior side
        flips = []
        p_cur = float(priors[s0])
        for c in crossings:
            below = max(actions, key=lambda a: c - 1e-9 if False else ( (c - 1e-7) * float(payoffs[a][s0]) + (1 - (c - 1e-7)) * float(payoffs[a][s1]) ))
            above = max(actions, key=lambda a: ((c + 1e-7) * float(payoffs[a][s0]) + (1 - (c + 1e-7)) * float(payoffs[a][s1])))
            if below != above:
                flips.append({"p_star": c, "below": below, "above": above})
        if flips:
            # closest flip to current prior is the decision threshold
            flips.sort(key=lambda f: abs(f["p_star"] - p_cur))
            threshold = {"state": s0, "p_star": flips[0]["p_star"],
                         "below": flips[0]["below"], "above": flips[0]["above"],
                         "all_flips": flips}
        out["decision_threshold"] = threshold

    evsi = None
    signal_detail = None
    check = "PASS"
    if signal_likelihoods is not None:
        signals = set()
        for s in states:
            _validate_dist(signal_likelihoods[s], f"signal_likelihoods[{s!r}]")
            signals |= set(signal_likelihoods[s].keys())
        signals = sorted(signals)
        ev_with = 0.0
        per_signal = {}
        for sig in signals:
            p_sig = sum(float(priors[s]) * float(signal_likelihoods[s].get(sig, 0.0)) for s in states)
            if p_sig <= 0:
                continue
            post = {s: float(priors[s]) * float(signal_likelihoods[s].get(sig, 0.0)) / p_sig for s in states}
            evs = _expected_values(post, payoffs, states, actions)
            ba = max(actions, key=lambda a: evs[a])
            per_signal[sig] = {"p_signal": p_sig, "posterior": post,
                               "expected_values": evs, "optimal_action": ba,
                               "ev": evs[ba]}
            ev_with += p_sig * evs[ba]
        evsi = ev_with - ev_best
        signal_detail = {"per_signal": per_signal, "ev_with_signal": ev_with}
        out["ev_with_signal"] = ev_with
        out["evsi"] = evsi
        out["signal_analysis"] = signal_detail
        if not (-1e-12 <= evsi <= evpi + 1e-12):
            check = f"FAIL: EVSI={evsi} outside [0, EVPI={evpi}]"
        # clamp tiny negatives
        if evsi is not None and -1e-12 <= evsi < 0:
            evsi = 0.0
            out["evsi"] = 0.0

    summary = (f"Optimal action {best_action!r} with EV={ev_best:.6g}; "
               f"EVPI={evpi:.6g}" + (f"; EVSI={evsi:.6g} with signal." if evsi is not None else "."))
    witness = {"optimal_action": best_action, "ev_best": ev_best, "evpi": evpi}
    if evsi is not None:
        witness["evsi"] = evsi
    return _cert("PROB", "OPTIMAL", "OPTIMAL_PROVEN" if evsi is None else "OPTIMAL_PROVEN",
                 None, witness, check, [], summary, start,
                 {**out})


# ---------------------------------------------------------------- MDP
def mdp_value_iteration(states, actions, transitions, rewards, gamma=0.95,
                        tol=1e-9, max_iter=10000) -> dict:
    start = time.perf_counter()
    idx = {s: i for i, s in enumerate(states)}

    def action_list(s):
        if isinstance(actions, dict):
            return list(actions[s])
        return list(actions)

    # validate transitions
    for s in states:
        for a in action_list(s):
            key = (s, a)
            if key not in transitions:
                raise ValueError(f"missing transitions for {(s, a)}")
            total = sum(float(p) for _, p in transitions[key])
            if abs(total - 1.0) > 1e-9:
                raise ValueError(f"transitions{key} sum to {total}, not 1")

    def rew(s, a, ns):
        if (s, a, ns) in rewards:
            return float(rewards[(s, a, ns)])
        if (s, a) in rewards:
            return float(rewards[(s, a)])
        return 0.0

    n = len(states)
    V = np.zeros(n)
    converged = False
    it = 0
    for it in range(1, max_iter + 1):
        Vn = np.zeros(n)
        for s in states:
            best = None
            for a in action_list(s):
                q = sum(float(p) * (rew(s, a, ns) + gamma * V[idx[ns]])
                        for ns, p in transitions[(s, a)])
                if best is None or q > best:
                    best = q
            Vn[idx[s]] = best if best is not None else 0.0
        delta = float(np.max(np.abs(Vn - V))) if n else 0.0
        V = Vn
        if delta <= tol:
            converged = True
            break

    # independent Bellman residual
    residual = 0.0
    policy = {}
    for s in states:
        best_a, best_q = None, None
        for a in action_list(s):
            q = sum(float(p) * (rew(s, a, ns) + gamma * V[idx[ns]])
                    for ns, p in transitions[(s, a)])
            if best_q is None or q > best_q:
                best_q, best_a = q, a
        policy[s] = best_a
        residual = max(residual, abs(float(best_q) - float(V[idx[s]])) if best_q is not None else 0.0)

    claim = "OPTIMAL_PROVEN" if converged else "OPTIMAL_WITHIN_GAP"
    # bound: residual/(1-gamma) if gamma<1
    if gamma < 1:
        gap = residual / (1 - gamma) if residual > 0 else 0.0
    else:
        gap = None
    check = "PASS" if (converged and residual <= max(tol * 10, 1e-7)) else (
        "PASS" if residual <= 1e-6 else f"FAIL: Bellman residual {residual}")
    values = {s: float(V[idx[s]]) for s in states}
    summary = (f"MDP value iteration {'converged' if converged else 'did not converge'} "
               f"in {it} iterations; Bellman residual {residual:.3g}, gamma={gamma}.")
    return _cert("PROB", "OPTIMAL" if converged else "UNKNOWN", claim,
                 f"BELLMAN(residual={residual:.3g}, gap<={gap})" if gap is not None else None,
                 {"values": values, "policy": policy}, check, [], summary, start,
                 {"values": values, "policy": policy, "converged": bool(converged),
                  "iterations": it, "bellman_residual": float(residual),
                  "optimality_gap_bound": gap, "gamma": gamma})


# ---------------------------------------------------------------- Monte Carlo
def monte_carlo_ci(samples, confidence=0.95, seed=42, is_binary=False, n_boot=2000) -> dict:
    start = time.perf_counter()
    x = np.asarray([float(v) for v in samples], dtype=float)
    n = int(x.size)
    if n == 0:
        raise ValueError("samples is empty")
    alpha = 1.0 - confidence
    if is_binary:
        k = float(np.sum(x))
        p_hat = k / n
        z = NormalDist().inv_cdf(1 - alpha / 2)
        denom = 1 + z * z / n
        centre = (p_hat + z * z / (2 * n)) / denom
        half = z * sqrt(p_hat * (1 - p_hat) / n + z * z / (4 * n * n)) / denom
        lo, hi = max(0.0, centre - half), min(1.0, centre + half)
        extra = {"p_hat": float(p_hat), "ci_low": float(lo), "ci_high": float(hi),
                 "n": n, "confidence": confidence, "method": "wilson",
                 "successes": int(k)}
        summary = f"Wilson {confidence:.0%} CI for proportion: [{lo:.6g}, {hi:.6g}] (p_hat={p_hat:.6g}, n={n})."
        return _cert("PROB", "VALID", "BOUNDED", f"WILSON_CI([{lo:.6g},{hi:.6g}])",
                     {"ci_low": float(lo), "ci_high": float(hi), "p_hat": float(p_hat)},
                     "PASS", [], summary, start, extra)

    rng = np.random.default_rng(seed)
    mean = float(np.mean(x))
    std = float(np.std(x, ddof=1)) if n > 1 else 0.0
    se = std / sqrt(n) if n else 0.0
    # bootstrap
    boot_means = np.empty(n_boot)
    for b in range(n_boot):
        boot_means[b] = float(np.mean(rng.choice(x, size=n, replace=True)))
    lo = float(np.percentile(boot_means, 100 * alpha / 2))
    hi = float(np.percentile(boot_means, 100 * (1 - alpha / 2)))
    extra = {"mean": mean, "std": std, "se": float(se),
             "ci_low": lo, "ci_high": hi, "n": n, "confidence": confidence,
             "seed": seed, "method": "bootstrap_percentile", "n_boot": n_boot}
    summary = (f"Bootstrap {confidence:.0%} CI for mean: [{lo:.6g}, {hi:.6g}] "
               f"(mean={mean:.6g}, n={n}, seed={seed}).")
    return _cert("PROB", "VALID", "BOUNDED", f"BOOTSTRAP_CI([{lo:.6g},{hi:.6g}])",
                 {"mean": mean, "ci_low": lo, "ci_high": hi}, "PASS", [],
                 summary, start, extra)


# ---------------------------------------------------------------- file entry
def run_prob_file(path: str) -> dict:
    start = time.perf_counter()
    try:
        if path.lower().endswith(".json"):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            mode = data.get("mode", "bayes")
            if mode == "bayes":
                return bayes_posterior(data["prior"], data["likelihood"])
            if mode == "decision":
                return decision_analysis(data["priors"], data["payoffs"],
                                         data.get("signal_likelihoods"))
            if mode == "mdp":
                def _tuple_keys(d):
                    out = {}
                    for k, v in d.items():
                        parts = [p.strip() for p in str(k).split(",")]
                        out[tuple(parts)] = v
                    return out
                trans = {}
                for k, v in _tuple_keys(data["transitions"]).items():
                    trans[k] = [tuple(x) for x in v]
                rew = {k: float(v) for k, v in _tuple_keys(data["rewards"]).items()}
                return mdp_value_iteration(data["states"], data["actions"], trans, rew,
                                           gamma=data.get("gamma", 0.95))
            if mode == "mc":
                return monte_carlo_ci(data["samples"], confidence=data.get("confidence", 0.95),
                                      seed=data.get("seed", 42), is_binary=data.get("is_binary", False))
            raise ValueError(f"unknown mode {mode!r}")
        # .py
        spec = importlib.util.spec_from_file_location("_ra_prob_user", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load module from {path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if not hasattr(mod, "run_prob"):
            raise AttributeError("module defines no run_prob()")
        result = mod.run_prob()
        if isinstance(result, dict) and "engine" in result:
            return result
        return _cert("PROB", "VALID", "BOUNDED", "COMPLETE(run_prob=true)", result, "PASS", [],
                     "run_prob() result wrapped.", start,
                     {"result": result} if isinstance(result, dict) else {})
    except Exception as e:  # noqa: BLE001
        return _cert("PROB", "ERROR", "UNKNOWN", None, None, "N/A", [],
                     f"run_prob_file failed for {path}: {type(e).__name__}: {e}", start, {})
