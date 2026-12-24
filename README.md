<div align="center">

# reasoning-anything

**Compile natural-language rules, constraints, protocols, and uncertainty into machine-checked `AuditCertificate` verdicts.**

[![CI](https://github.com/chow651/reasoning-anything/actions/workflows/ci.yml/badge.svg)](https://github.com/chow651/reasoning-anything/actions/workflows/ci.yml)
[![Python >= 3.11](https://img.shields.io/badge/python-%3E%3D3.11-3776ab?style=flat-square)](scripts/pyproject.toml)
[![Benchmarks 12/12](https://img.shields.io/badge/benchmarks-12%2F12%20passed-2ea44f?style=flat-square)](#12-benchmark-scorecard)
[![Tests 30/30](https://img.shields.io/badge/tests-30%2F30%20passed-2ea44f?style=flat-square)](tests/test_ra.py)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue?style=flat-square)](LICENSE)

English | [简体中文](README.zh-CN.md)

</div>

---

## Why This Exists

LLMs sound confident on constraint scheduling, integer wraparound, non-monotonic access policies, concurrency races, base-rate Bayes traps, Nash equilibria, and causal confounding — and silently get them wrong. Even worse, when an LLM calls a solver ad hoc, it can still fool itself with **vacuous premises** (unsatisfiable assumptions proving anything `VALID`), **strict-inequality traps** (reporting an unattainable supremum as `OPTIMAL`), or **unverified witnesses**.

`reasoning-anything` pairs a **thin Agent Skill** ([`SKILL.md`](SKILL.md)) with an **executable multi-engine Python workbench** (`ra` CLI). Every conclusion is backed by a deterministic solver, double-checked by an independent pure-Python `check_witness`, and mechanically audited into an `AuditCertificate`.

```text
Natural-language problem (rules / constraints / protocols / uncertainty)
        │
        ▼
  SKILL.md routing ──► Explicit assumptions (C_exp) + Implicit assumptions (C_imp)
        │
        ▼
  Solver engine ─────► Z3 · CP-SAT · Clingo · SymPy · HiGHS · BFS · Bayes · Nash · Causal
        │
        ▼
  Independent gates ─► Premise feasibility · Pure-Python check_witness · Non-vacuity cases
        │              MUS/MCS conflict repair · C_imp flip matrix · Certificate audit
        ▼
  AuditCertificate ──► verdict · claim_type · witness · witness_check · budget · audit_ok
```

---

## What an `AuditCertificate` Catches in Practice

Example from Benchmark **B10** (three rules that are pairwise consistent, yet jointly contradictory):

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

Instead of guessing which rule is "probably wrong", `ra diagnose` extracts the **Minimal Unsatisfiable Subset (MUS)** via deletion-based minimization, enumerates verified **Minimal Correction Subsets (MCS)** ranked by `(total_weight, cardinality)`, and attaches a concrete repaired witness proving satisfiability after removing the cheapest rule.

---

## 12-Benchmark Scorecard

Run via `uv run --project ./scripts ra bench --json` (**12/12 passed in 1.70s**):

| ID | Benchmark | Domain | Engine | Verdict / Claim Strength | Time |
| --- | --- | --- | --- | --- | --- |
| `B01` | Nurse Rostering | Operations Research | `ortools-cpsat` | `OPTIMAL` · `OPTIMAL_PROVEN` (0% gap) | 481 ms |
| `B02` | Bitwise Counter Wraparound | Arithmetic Safety | `z3-qf_bv` | `COUNTEREXAMPLE` (`c=2, step=65535 -> 1`) | 33 ms |
| `B03` | Non-Monotonic Access Policy | Logic / ASP | `clingo-asp` | `SAT` · `FEASIBLE_ONLY` | 18 ms |
| `B04` | Exact Symbolic Identity | Algebra | `sympy` | `VALID` · `UNBOUNDED_PROOF` (with domain guard) | 456 ms |
| `B05` | Mutex Race vs Atomic Mutex | Concurrency | `explorer-bfs` | Buggy: `COUNTEREXAMPLE` / Atomic: `UNBOUNDED_PROOF` (8 states) | 1.5 ms |
| `B06` | Base-Rate Trap + EVPI / EVSI | Probability | `prob-bayes` | `OPTIMAL_PROVEN` (posterior `1/6`, EVPI `2.0`, EVSI `0.99`) | 2.7 ms |
| `B07` | Asymmetric General-Sum Nash | Game Theory | `game-support-enumeration` | `VALID` · `BOUNDED` (max dev `1.1e-16`) | 338 ms |
| `B08` | Confounded vs Backdoor Causal | Causality | `causal-backdoor` | `NOT_IDENTIFIABLE` vs minimal `{Z}` (`UNBOUNDED_PROOF`) | 217 ms |
| `B09` | Mixed-Integer Blending MILP | Operations Research | `scipy-highs-milp` | `OPTIMAL` · `OPTIMAL_PROVEN` (`obj = 1900.0`) | 2.3 ms |
| `B10` | Pairwise-Consistent MUS / MCS | Conflict Diagnosis | `z3-mus-mcs` | `INFEASIBLE_PREMISES` + ranked MCS & repair witness | 56 ms |
| `B11` | Uniqueness & `C_imp` Flip Matrix | Assumption Audit | `z3-enrich` | Separates `INVARIANT` vs `FLIPS_VERDICT` | 6.5 ms |
| `B12` | F1–F4 Mechanical Safety Gates | Certificate Audit | `contract+engines+runner` | Catches vacuous proof, strict-bound, witness mismatch & timeout | 85 ms |

---

## Mechanical Safety Guarantees

Every run passes through four fail-closed engineering gates before results are returned:

1. **Premise Feasibility First**: `VERIFY` checks premise satisfiability before proving an implication — unsatisfiable premises emit `INFEASIBLE_PREMISES` instead of a vacuous `VALID`.
2. **Double-Encoded Witness Verification**: Every `SAT` / `OPTIMAL` / `COUNTEREXAMPLE` witness is checked by an independent pure-Python `check_witness()` plus positive/negative `non_vacuity_cases()`. Any mismatch downgrades the verdict to `WITNESS_MISMATCH`.
3. **Attainment & Strict-Inequality Guard**: Optimization re-solves with `objective == bound` after `lower == upper` to separate `OPTIMAL_PROVEN` from strict-inequality supremums (`BOUND_NOT_ATTAINED`).
4. **Certificate Consistency & Assumption Flip Matrix**: `validate_certificate()` rejects `UNBOUNDED_PROOF` claims produced under timeouts or bounded search; `c_imp_sensitivity_matrix()` toggles every implicit assumption (`C_imp`) individually and classifies it as `FLIPS_VERDICT`, `CHANGES_OUTPUT`, or `INVARIANT`.

---

## Quick Start

Requires **Python ≥ 3.11** and [`uv`](https://docs.astral.sh/uv/).

```bash
# 1. Install solver dependencies into the isolated uv environment
uv sync --project ./scripts

# 2. Probe installed solvers and versions
uv run --project ./scripts ra probe --json

# 3. Run unit tests (30 tests) and the 12-benchmark suite
uv run --project ./scripts pytest -q
uv run --project ./scripts ra bench --json
```

### Core CLI Commands

```bash
ra probe [--json]                                     # Probe available engines and versions
ra run <model.py> [--timeout S] [--enrich] [--json]   # Solve, independently verify witness, audit certificate
ra check <model.py> --witness <w.json> [--json]       # Run pure-Python check_witness + non-vacuity cases only
ra diagnose <model.py> [--timeout S] [--json]         # Compute minimal MUS and weight-ranked MCS repairs
ra enrich <model.py> [--timeout S] [--json]           # Uniqueness, C_imp flip matrix, sensitivity, Pareto front
ra explore <system.py> [--max-depth K] [--json]       # Explicit-state BFS protocol / concurrency checker
ra game <spec.py|json> [--json]                       # Nash equilibrium support enumeration
ra bayes <spec.py|json> [--json]                      # Exact Bayes posterior, EVPI / EVSI, decision thresholds
ra causal <spec.py|json> [--json]                     # DAG backdoor identifiability and minimal adjustment sets
ra audit <result.json>                                # Mechanical consistency audit on a certificate JSON
ra bench [--json]                                     # Run all 12 cross-engine benchmarks
```

---

## Model Contract & Repository Layout

<details>
<summary>Model file interface (<code>assets/model_template.py</code>) & repository tree</summary>

A model file is a standard Python module dynamically loaded by `runner.py`:

| Symbol | Purpose |
| --- | --- |
| `META` | `{name, primitive, engine, timeout_s, seed}` |
| `VARS` | Variable table: `{name, type, domain, source}` |
| `ASSUMPTIONS` | `[{id, nl, kind, active}]`, where `kind` ∈ `C_exp \| C_imp \| premise \| invariant` |
| `solve(active_c_imp=None, timeout_s, seed) -> dict` | Returns `{verdict, claim_type, witness, bound, reason, ...}` |
| `check_witness(witness, active_c_imp=None) -> (bool, [str])` | Pure-Python double-encoded verifier (never trusts the solver) |
| `non_vacuity_cases() -> list[dict]` | `{name, expect: "pass"\|"fail", witness}` cases to catch vacuous checkers |
| `build_diagnosis_spec()` | `{hard, rules: {id: (nl, z3_expr)}, weights}` for `ra diagnose` MUS/MCS |

```text
reasoning-anything/
├── SKILL.md                   # Agent Skill routing & verification contract
├── assets/model_template.py   # Ready-to-run model template
├── references/                # Engine playbooks, modeling, routing & audit specs
├── scripts/
│   ├── pyproject.toml         # Isolated uv package (ra-engine)
│   └── ra_lib/                # contract, engines, diagnose, enrich, runner, cli, explorer, game, prob, causal
├── benchmarks/suite.py        # 12 cross-engine benchmarks (`ra bench`)
└── tests/test_ra.py           # 30 core and safety-gate unit tests
```

</details>

## Companion Projects

- **[agent-skills](https://github.com/chow651/agent-skills)** — Modular Agent Skills collection for Codex, Claude Code, and OpenCode with manifest dependency resolution and an atomic rollback installer.

## License

[MIT](LICENSE)
