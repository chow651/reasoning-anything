# reasoning-anything

> Multi-engine formal reasoning workbench & Agent Skill — compiles natural-language rules, constraints, protocols, and uncertainty into machine-checked models backed by Z3, OR-Tools CP-SAT, Clingo ASP, SymPy, SciPy HiGHS, BFS model checking, exact Bayes/EVPI, Nash support enumeration, and causal backdoor identification, with independently verified `AuditCertificate` outputs.

把自然语言中的规则、限制、动作、目标和不确定性编译成可检查的模型，
用求解器产出带审计证书（`AuditCertificate`）的结论：每条结论都带
verdict（判定）、claim_type（主张强度）、witness（见证）、独立的
`check_witness` 复核、预算记录和机械一致性审计结果。

## 仓库布局

```text
reasoning-anything/
  README.md                  本文件
  .gitignore
  assets/
    model_template.py        可直接运行的模型模板（META / VARS / ASSUMPTIONS / solve / check_witness）
  scripts/                   独立 uv 项目（ra-engine），核心引擎在这里
    pyproject.toml
    uv.lock
    ra_lib/
      __init__.py
      contract.py            ClaimType / Verdict / AssumptionRecord / AuditCertificate / validate_certificate
      engines.py             环境探测 + z3 / CP-SAT 干净封装（固定 timeout 与 seed）
      diagnose.py            MUS（删除约简到不可约）+ MCS（命中集对偶枚举，逐个验证）
      enrich.py              唯一性探针、多样见证、C_imp 翻转矩阵、参数敏感度、Pareto 前沿
      runner.py              加载模型文件、独立复核 witness、非空虚性检查、组装证书
      cli.py                 `ra` 命令行入口
      explorer.py / game.py / prob.py / causal.py   状态探索 / 博弈均衡 / 贝叶斯决策 / 因果识别（懒加载）
  tests/                     30 项核心与安全门禁测试
  benchmarks/                12 项跨引擎基准套件（`ra bench` 懒加载）
```

## 环境

需要 Python ≥ 3.11。Windows 上 `z3-solver` / `ortools` / `clingo` 在
Python 3.13 有预编译 wheel；若某个版本缺 wheel，把
`scripts/pyproject.toml` 的 `requires-python` 收紧为 `>=3.11,<3.13`，
并在 `scripts/.python-version` 写入 `3.12`，`uv` 会改用 3.12。

```bash
uv sync --project ./scripts
uv run --project ./scripts ra probe --json
uv run --project ./scripts pytest -q
uv run --project ./scripts ra bench --json
```

依赖：`z3-solver`、`ortools`（CP-SAT）、`clingo`、`scipy`（含 HiGHS）、
`sympy`、`networkx`、`numpy`；开发依赖 `pytest` 在
`[dependency-groups] dev` 中，`uv run pytest` 直接可用。

## `ra` 命令

```powershell
ra probe [--json]                                   探测全部引擎可用性与版本
ra run <model.py> [--timeout S] [--enrich] [--json] 运行模型并审计证书
ra check <model.py> --witness <witness.json> [--json]
                                                    只跑独立 check_witness + 非空虚性用例
ra diagnose <model.py> [--timeout S] [--json]       MUS + MCS 诊断
ra enrich <model.py> [--timeout S] [--json]         唯一性 / C_imp 矩阵 / 敏感度 / Pareto
ra explore <system.py> [--max-depth K] [--max-states N] [--json]
ra game <spec.py|spec.json> [--json]
ra bayes <spec.py|spec.json> [--json]
ra causal <spec.py|spec.json> [--json]
ra audit <result.json>                              对证书 JSON 做机械一致性审计
ra bench [--json]
```

`explore` / `game` / `bayes` / `causal` / `bench` 用懒加载导入对应模块，
所以核心命令在这些模块写完之前就能用。

## 同步集（sync set）

把这个 Skill 同步到其他宿主目录时，同步一份完整的干净副本：`SKILL.md`、
`references/`、`assets/`、`scripts/`（排除 `.venv` 与 `__pycache__`），
以及 `benchmarks/`。`benchmarks/` 必须一起同步，否则同步后的
`ra bench` 会找不到 `benchmarks.suite`（`ra bench` 从 `scripts/ra_lib/cli.py`
向上两级定位 Skill 根目录后导入 `benchmarks.suite`）。

## 模型文件约定

模型文件是一个普通 Python 模块，`runner` 用 importlib 动态加载，
期望暴露：

| 符号 | 说明 |
|---|---|
| `META` | `{name, primitive, engine, timeout_s, seed}` |
| `VARS` | 变量表：`{name, type, domain, source}` |
| `ASSUMPTIONS` | `[{id, nl, kind, active}]`，kind ∈ `C_exp \| C_imp \| premise \| invariant` |
| `solve(active_c_imp=None, timeout_s, seed) -> dict` | 返回 `{verdict, claim_type, witness, bound, reason, ...}` |
| `check_witness(witness, active_c_imp=None) -> (bool, [str])` | 纯 Python 双重编码复核，禁止信任求解器 |
| `non_vacuity_cases() -> list[dict]` | `{name, expect: "pass"/"fail", witness}`，runner 逐个喂给 `check_witness` |
| `build_diagnosis_spec() -> {hard, rules: {id: (nl, z3_expr)}, weights}` | 供 `ra diagnose` 计算 MUS / MCS |

可选钩子：`C_IMP_IDS`、`enrich(result)`、`probe_uniqueness(witness)`、
`solve_with_params(params)`、`solve_with_bound(x)`、`PARAM_SWEEP`、`PARETO`。
`assets/model_template.py` 是可直接运行的完整示例。

## 架构要点

- **证书先行**。`contract.AuditCertificate` 是统一输出结构；
  `validate_certificate()` 做机械审计：`UNBOUNDED_PROOF` 不能带有限界、
  不能来自有界引擎、不能出自超时；`SAT`/`OPTIMAL`/`COUNTEREXAMPLE`
  必须有通过独立复核的 witness；`OPTIMAL_PROVEN` 必须零间隙；
  `VALID` 只能来自先查前提可行性的 `VERIFY` 原语。
- **预算与种子处处固定**。`engines.make_z3_solver` 恒设 `timeout`、
  `random_seed`、`smt.random_seed`；CP-SAT 恒设
  `max_time_in_seconds`、`num_search_workers`、`random_seed`。
- **前提可行性优先**。`z3_verify_with_premise_check` 先查前提本身，
  前提 UNSAT 直接报 `INFEASIBLE_PREMISES`，杜绝真空 VALID。
- **最优性要归因**。`z3_optimize_certified` 在 `lower == upper` 后
  再固定 `objective == bound` 重解一次，区分 `OPTIMAL_PROVEN` 与
  严格不等式陷阱下的 `BOUND_NOT_ATTAINED`。
- **诊断给可核验证据**。MUS 经删除约简保证不可约；每个 MCS 都验证
  “删掉它恢复 SAT（附修复见证）且无真子集能做到”，并按
  `(总权重, 基数)` 排序。
- **隐含假设要翻转测试**。`c_imp_sensitivity_matrix` 对每个 `C_imp`
  单独开启与基线对比，分类为 `FLIPS_VERDICT` / `CHANGES_OUTPUT` /
  `INVARIANT`；`INVARIANT` 类可静默折叠进用户叙述，其余必须显式披露。
- **witness 双重编码**。`runner` 对 `SAT`/`OPTIMAL`/`COUNTEREXAMPLE`
  强制调用模型自带的纯 Python `check_witness`，失败即改判
  `WITNESS_MISMATCH`；`non_vacuity_cases` 再用已知正负例抓真空复核器。
