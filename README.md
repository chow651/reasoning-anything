# reasoning-anything

An Agent Skill and Python CLI (`ra`) that translates rules, constraints, state machines, and probability/game/causal problems into solver scripts, checks every result in plain Python, and records the outcome as a structured JSON report (`AuditCertificate`).

[![CI](https://github.com/chow651/reasoning-anything/actions/workflows/ci.yml/badge.svg)](https://github.com/chow651/reasoning-anything/actions/workflows/ci.yml)
[![Python >= 3.11](https://img.shields.io/badge/python-%3E%3D3.11-3776ab?style=flat-square)](scripts/pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue?style=flat-square)](LICENSE)

English | [简体中文](README.zh-CN.md)

## What It Does

LLMs often make mistakes on scheduling constraints, integer overflow, non-monotonic rules, concurrency races, Bayes problems, Nash equilibria, and causal graphs. Even when an LLM writes solver code, it can still report wrong conclusions if the premises contradict each other, if an open bound like `x < 5` is treated as attainable, or if the solver output is never checked independently.

`reasoning-anything` combines [`SKILL.md`](SKILL.md) (which guides the agent on modeling and picking a solver) with a Python CLI (`scripts/ra_lib/`, run via `uv`) that enforces four concrete checks:

1. **Check premises first**: Before proving an implication, verify that the premises themselves are satisfiable. Contradictory premises return `INFEASIBLE_PREMISES` instead of `VALID`.
2. **Verify witnesses in plain Python**: Any `SAT`, `OPTIMAL`, or `COUNTEREXAMPLE` result must pass an independent `check_witness()` written without the solver, plus positive/negative test cases (`non_vacuity_cases`) so a checker that always returns `True` gets caught.
3. **Verify optimal bounds are attainable**: After `lower == upper`, re-solve with `objective == bound` to separate `OPTIMAL_PROVEN` from `BOUND_NOT_ATTAINED`.
4. **Audit assumptions and timeouts**: `validate_certificate()` rejects `UNBOUNDED_PROOF` claims that came from a timeout or bounded search, and `ra enrich` toggles each implicit assumption (`C_imp`) one by one to see whether it changes the verdict.

## Example: Conflicting Rules (MUS / MCS)

When three rules are pairwise consistent but contradict each other together (Benchmark `B10`), `ra diagnose` finds a minimal conflicting subset (MUS), ranks minimal rule removals (MCS) by weight, and returns a concrete assignment proving the conflict is resolved:

```json
{
  "verdict": "UNSAT",
  "claim_type": "INFEASIBLE_PREMISES",
  "engine": "z3-mus-mcs",
  "witness_check": "PASS",
  "mus": ["r1", "r2", "r3"],
  "mcs_ranked": [
    { "mcs": ["r2"], "cost": 2.0, "size": 1 },
    { "mcs": ["r3"], "cost": 5.0, "size": 1 },
    { "mcs": ["r1"], "cost": 10.0, "size": 1 }
  ],
  "repaired_witness": { "x": 0, "y": 0 }
}
```

## Benchmarks

Run `uv run --project ./scripts ra bench --json` (12/12 passed in ~1.7s, 30/30 unit tests passed):

| ID | Task | Engine | Result | Time |
| --- | --- | --- | --- | --- |
| `B01` | Nurse rostering | `ortools-cpsat` | `OPTIMAL_PROVEN` (0% gap) | 481 ms |
| `B02` | 16-bit counter wraparound | `z3-qf_bv` | `COUNTEREXAMPLE` (`c=2, step=65535 -> 1`) | 33 ms |
| `B03` | Non-monotonic access policy | `clingo-asp` | `SAT` (`FEASIBLE_ONLY`) | 18 ms |
| `B04` | Exact symbolic identity | `sympy` | `VALID` (`UNBOUNDED_PROOF`, with domain guard) | 456 ms |
| `B05` | Mutex race vs atomic mutex | `explorer-bfs` | Buggy: `COUNTEREXAMPLE` / Atomic: `UNBOUNDED_PROOF` (8 states) | 1.5 ms |
| `B06` | Base-rate Bayes + EVPI / EVSI | `prob-bayes` | `OPTIMAL_PROVEN` (posterior `1/6`, EVPI `2.0`, EVSI `0.99`) | 2.7 ms |
| `B07` | Asymmetric general-sum Nash | `game-support-enumeration` | `VALID` (`BOUNDED`, max dev `1.1e-16`) | 338 ms |
| `B08` | Confounded vs backdoor causal graph | `causal-backdoor` | `NOT_IDENTIFIABLE` vs minimal `{Z}` | 217 ms |
| `B09` | Mixed-integer blending (MILP) | `scipy-highs-milp` | `OPTIMAL_PROVEN` (`obj = 1900.0`) | 2.3 ms |
| `B10` | Pairwise-consistent MUS / MCS | `z3-mus-mcs` | `INFEASIBLE_PREMISES` + ranked MCS & repair witness | 56 ms |
| `B11` | Solution uniqueness & `C_imp` flip | `z3-enrich` | Classifies `INVARIANT` vs `FLIPS_VERDICT` | 6.5 ms |
| `B12` | Certificate audit checks | `contract+engines+runner` | Catches vacuous proof, unattainable bound, witness mismatch, timeout | 85 ms |

## Setup & Usage

Requires Python `>= 3.11` and [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync --project ./scripts
uv run --project ./scripts ra probe --json
uv run --project ./scripts pytest -q
uv run --project ./scripts ra bench --json
```

Commands:

```bash
ra probe [--json]                                     # Check installed solvers and versions
ra run <model.py> [--timeout S] [--enrich] [--json]   # Solve, check witness, audit certificate
ra check <model.py> --witness <w.json> [--json]       # Run check_witness + non-vacuity cases only
ra diagnose <model.py> [--timeout S] [--json]         # Compute MUS and weight-ranked MCS
ra enrich <model.py> [--timeout S] [--json]           # Uniqueness, C_imp flips, sensitivity, Pareto
ra explore <system.py> [--max-depth K] [--json]       # BFS state-space exploration
ra game <spec.py|json> [--json]                       # Nash equilibrium support enumeration
ra bayes <spec.py|json> [--json]                      # Exact Bayes posterior, EVPI/EVSI, thresholds
ra causal <spec.py|json> [--json]                     # DAG backdoor identifiability
ra audit <result.json>                                # Validate a certificate JSON
ra bench [--json]                                     # Run the 12 benchmarks
```

<details>
<summary>Model file interface (<code>assets/model_template.py</code>) and layout</summary>

| Symbol | Purpose |
| --- | --- |
| `META` | `{name, primitive, engine, timeout_s, seed}` |
| `VARS` | `{name, type, domain, source}` |
| `ASSUMPTIONS` | `[{id, nl, kind, active}]`, `kind` in `C_exp \| C_imp \| premise \| invariant` |
| `solve(active_c_imp=None, timeout_s, seed) -> dict` | Returns `{verdict, claim_type, witness, bound, reason, ...}` |
| `check_witness(witness, active_c_imp=None) -> (bool, [str])` | Pure-Python verifier (independent of the solver) |
| `non_vacuity_cases() -> list[dict]` | Known pass/fail witnesses fed to `check_witness` |
| `build_diagnosis_spec()` | `{hard, rules: {id: (nl, z3_expr)}, weights}` for `ra diagnose` |

```text
reasoning-anything/
├── SKILL.md                   # Agent Skill instructions
├── assets/model_template.py   # Runnable model template
├── references/                # Engine guides, modeling & audit rules
├── scripts/
│   ├── pyproject.toml         # uv project (ra-engine)
│   └── ra_lib/                # contract, engines, diagnose, enrich, runner, cli, explorer, game, prob, causal
├── benchmarks/suite.py        # 12 benchmarks
└── tests/test_ra.py           # 30 unit tests
```

</details>

## License

[MIT](LICENSE)
