"""Explicit-state BFS transition-system explorer / model checker.

BFS guarantees shortest counterexample / goal / deadlock traces.
Exploration is COMPLETE (UNBOUNDED_PROOF) only when the queue empties
without hitting max_depth or max_states; otherwise BOUNDED.
First-found witness is independently replayed through transitions()
and that replay decides witness_check.
"""
from __future__ import annotations

import importlib.util
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Hashable


@dataclass
class TransitionSystem:
    name: str
    initial_states: Callable[[], list[Any]]
    transitions: Callable[[Any], list[tuple[str, Any]]]  # [(action, next_state)]
    invariants: dict[str, Callable[[Any], bool]] = field(default_factory=dict)
    is_terminal: Callable[[Any], bool] = lambda s: False
    state_key: Callable[[Any], Hashable] = lambda s: s
    goal: Callable[[Any], bool] | None = None


def _cert(engine, primitive, verdict, claim_type, bound_or_gap, witness,
          witness_check, assumptions, summary, start, extra=None):
    cert = {
        "engine": engine,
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


def _replay(system, trace, invariant_name=None, expect_goal=False, goal=None):
    """Replay trace actions from initial states; return (ok, detail)."""
    try:
        initials = list(system.initial_states())
        if not trace:
            return False, "empty trace"
        first = trace[0]["state"]
        fkey = system.state_key(first)
        if fkey not in [system.state_key(s) for s in initials]:
            return False, f"initial state {first!r} not in initial_states()"
        cur = first
        for step in trace[1:]:
            nxt = None
            for act, ns in system.transitions(cur):
                if act == step["action"] and system.state_key(ns) == system.state_key(step["state"]):
                    nxt = ns
                    break
            if nxt is None:
                return False, f"step {step['step']}: action {step['action']!r} -> {step['state']!r} not a transition from {cur!r}"
            cur = nxt
        if invariant_name is not None:
            fn = system.invariants[invariant_name]
            if fn(cur):
                return False, f"invariant {invariant_name!r} unexpectedly holds at final state {cur!r}"
        if expect_goal:
            g = goal or system.goal
            if g is not None and not g(cur):
                return False, f"goal does not hold at final state {cur!r}"
        return True, "replay matches"
    except Exception as e:  # noqa: BLE001
        return False, f"replay raised {type(e).__name__}: {e}"


def explore_system(system: TransitionSystem, max_depth: int = 50,
                   max_states: int = 100000, goal=None,
                   check_deadlocks: bool = True) -> dict:
    if max_depth is None:
        max_depth = 50
    if max_states is None:
        max_states = 100000
    start = time.perf_counter()
    # Unhashable-state guard: probe state_key on initials early
    try:
        _probe = list(system.initial_states())
        for _s in _probe:
            _k = system.state_key(_s)
            hash(_k)
    except TypeError as _e:
        return _cert("explorer", "TEMPORAL", "ERROR", "UNKNOWN", None, None,
                     f"FAIL: unhashable state_key ({_e}); supply a hashable state_key lambda",
                     [], f"State is unhashable: {_e}. Provide system.state_key=lambda s: ...", start,
                     {"complete": False, "states_explored": 0})
    goal_fn = goal if goal is not None else system.goal
    assumptions = [f"max_depth={max_depth}", f"max_states={max_states}"]

    initials = list(system.initial_states())
    if not initials:
        return _cert("explorer", "TEMPORAL", "ERROR", "UNKNOWN", None, None,
                     "N/A", assumptions,
                     f"System '{system.name}' has no initial states.", start,
                     {"states_explored": 0, "complete": False})

    # BFS queue entries: (state, depth, parent_link) ; parent link for trace.
    # parents[key] = (prev_key, action, state)
    visited: dict[Hashable, Any] = {}   # key -> state
    depth_of: dict[Hashable, int] = {}
    parents: dict[Hashable, tuple] = {}
    queue = deque()
    truncated = False
    truncated_reason = None

    def trace_to(key):
        chain = []
        k = key
        link = parents.get(k)
        while link is not None:
            prev_key, action, st = link
            chain.append((action, st))
            k = prev_key
            link = parents.get(k)
        chain.reverse()
        init_state = visited[k]
        trace = [{"step": 0, "action": "INIT", "state": init_state}]
        for i, (action, st) in enumerate(chain, start=1):
            trace.append({"step": i, "action": action, "state": st})
        return trace

    def check_state(state):
        """Return (kind, name) for violation/deadlock/goal, else None."""
        for name, fn in system.invariants.items():
            try:
                if not fn(state):
                    return ("invariant", name)
            except Exception:
                return ("invariant", name)
        if goal_fn is not None:
            try:
                if goal_fn(state):
                    return ("goal", None)
            except Exception:
                pass
        return None

    # seed
    try:
        for s in initials:
            k = system.state_key(s)
            hash(k)
            if k in visited:
                continue
            visited[k] = s
            depth_of[k] = 0
            parents[k] = None
            queue.append((s, 0, k))
    except TypeError as _e:
        return _cert("explorer", "TEMPORAL", "ERROR", "UNKNOWN", None, None,
                     f"FAIL: unhashable state_key ({_e}); supply a hashable state_key lambda",
                     [], f"State is unhashable: {_e}. Provide system.state_key=lambda s: ...", start,
                     {"complete": False, "states_explored": 0})

    first_hit = None  # (kind, name, key)
    states_explored = 0

    while queue:
        state, depth, key = queue.popleft()
        states_explored += 1

        hit = check_state(state)
        if hit is not None and first_hit is None:
            first_hit = (hit[0], hit[1], key)
            break

        trans = []
        try:
            trans = list(system.transitions(state))
        except Exception:
            trans = []

        if check_deadlocks and not trans and not system.is_terminal(state):
            # deadlock is a counterexample (BFS => shortest)
            if first_hit is None:
                first_hit = ("deadlock", None, key)
            break

        if depth >= max_depth:
            if trans:
                # successors exist but beyond depth cap
                # only truncated if some successor unvisited / unexplored
                truncated = True
                truncated_reason = "max_depth"
            continue

        for action, ns in trans:
            try:
                nk = system.state_key(ns)
                hash(nk)
            except TypeError as _e:
                return _cert("explorer", "TEMPORAL", "ERROR", "UNKNOWN", None, None,
                             f"FAIL: unhashable state_key ({_e}); supply a hashable state_key lambda",
                             [], f"State is unhashable: {_e}. Provide system.state_key=lambda s: ...", start,
                             {"complete": False, "states_explored": states_explored})
            if nk in visited:
                continue
            if len(visited) >= max_states:
                truncated = True
                truncated_reason = "max_states"
                break
            visited[nk] = ns
            depth_of[nk] = depth + 1
            parents[nk] = (key, action, ns)
            queue.append((ns, depth + 1, nk))
        if truncated_reason == "max_states":
            break

    # If loop ended because queue empty -> complete unless truncated flags.
    if queue and first_hit is None:
        truncated = True
        if truncated_reason is None:
            truncated_reason = "max_states" if len(visited) >= max_states else "max_depth"

    if truncated and truncated_reason is None:
        truncated_reason = "max_states" if len(visited) >= max_states else "max_depth"

    complete = (first_hit is None and not truncated and not queue)

    if first_hit is not None:
        kind, name, key = first_hit
        trace = trace_to(key)
        final = trace[-1]["state"]
        if kind == "invariant":
            ok, detail = _replay(system, trace, invariant_name=name)
            summary = (f"Invariant '{name}' violated in system '{system.name}' "
                       f"at depth {len(trace)-1} (shortest trace, {len(trace)} steps). "
                       f"Replay: {detail}.")
            return _cert("explorer", "TEMPORAL", "COUNTEREXAMPLE", "COUNTEREXAMPLE",
                         f"SHORTEST(depth={len(trace)-1})", trace,
                         "PASS" if ok else f"FAIL: {detail}", assumptions, summary, start,
                         {"states_explored": states_explored, "complete": False,
                          "violation": {"kind": "invariant", "invariant": name,
                                          "final_state": final, "depth": len(trace) - 1},
                          "system": system.name})
        if kind == "goal":
            ok, detail = _replay(system, trace, expect_goal=True, goal=goal_fn)
            summary = (f"Goal reachable in system '{system.name}' at depth "
                       f"{len(trace)-1} (shortest trace). Replay: {detail}.")
            return _cert("explorer", "TEMPORAL", "SAT", "FEASIBLE_ONLY",
                         f"SHORTEST(depth={len(trace)-1})", trace,
                         "PASS" if ok else f"FAIL: {detail}", assumptions, summary, start,
                         {"states_explored": states_explored, "complete": False,
                          "violation": {"kind": "goal", "final_state": final,
                                          "depth": len(trace) - 1},
                          "system": system.name})
        # deadlock
        ok_detail = "deadlock state verified: no transitions and not terminal"
        try:
            t2 = list(system.transitions(final))
            if t2 or system.is_terminal(final):
                ok_detail = "FAIL: final state is not a deadlock"
                wc = "FAIL: final state is not a deadlock"
            else:
                wc = "PASS"
        except Exception as e:  # noqa: BLE001
            wc = f"FAIL: transitions() raised {e}"
        summary = (f"Deadlock in system '{system.name}' at depth {len(trace)-1} "
                   f"(shortest trace). {ok_detail}.")
        return _cert("explorer", "TEMPORAL", "COUNTEREXAMPLE", "COUNTEREXAMPLE",
                     f"SHORTEST(depth={len(trace)-1})", trace, wc, assumptions, summary, start,
                     {"states_explored": states_explored, "complete": False,
                      "violation": {"kind": "deadlock", "final_state": final,
                                      "depth": len(trace) - 1},
                      "system": system.name})

    if complete:
        return _cert("explorer", "TEMPORAL", "VALID", "UNBOUNDED_PROOF",
                     f"COMPLETE(states={len(visited)}, depth={max(depth_of.values(), default=0)})",
                     None, "N/A", assumptions,
                     f"System '{system.name}': all {len(visited)} reachable states explored "
                     f"completely; every invariant holds and no deadlock (if checked).",
                     start, {"states_explored": states_explored, "complete": True,
                             "system": system.name})
    if truncated_reason is None:
        truncated_reason = "max_states" if len(visited) >= max_states else "max_depth"
    return _cert("explorer", "TEMPORAL", "UNKNOWN", "BOUNDED",
                 f"BOUNDED(max_depth={max_depth}, max_states={max_states}, reason={truncated_reason})",
                 # also expose truncated_reason in extra below
                 # (kept in bound string regardless)
                 None, "N/A", assumptions,
                 f"System '{system.name}': exploration truncated ({truncated_reason}); "
                 f"{len(visited)} states within bounds, no violation found within bounds. "
                 f"No unbounded claim made.",
                 start, {"states_explored": states_explored, "complete": False,
                         "truncated_reason": truncated_reason,
                         "system": system.name})


def explore_file(path: str, max_depth: int = 50, max_states: int = 100000) -> dict:
    if max_depth is None:
        max_depth = 50
    if max_states is None:
        max_states = 100000
    start = time.perf_counter()
    try:
        spec = importlib.util.spec_from_file_location("_ra_explorer_user", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load module from {path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        system = None
        if hasattr(mod, "build_system"):
            system = mod.build_system()
        elif hasattr(mod, "SYSTEM"):
            system = mod.SYSTEM
        else:
            raise AttributeError("module defines neither build_system() nor SYSTEM")
        if not isinstance(system, TransitionSystem):
            # accept duck-typed dicts
            if isinstance(system, dict):
                system = TransitionSystem(**system)
            else:
                raise TypeError("build_system()/SYSTEM is not a TransitionSystem")
        return explore_system(system, max_depth=max_depth, max_states=max_states)
    except Exception as e:  # noqa: BLE001
        return _cert("explorer", "TEMPORAL", "ERROR", "UNKNOWN", None, None,
                     "N/A", [], f"explore_file failed for {path}: {type(e).__name__}: {e}",
                     start, {})
