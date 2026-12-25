# reasoning-anything

一个带 Python 命令行工具（`ra`）的 Agent Skill：把自然语言里的规则、约束、状态机以及概率/博弈/因果问题写成可运行模型，交给对应求解器计算，再用纯 Python 独立复核结果，最后输出结构化报告（`AuditCertificate`）。

[![CI](https://github.com/chow651/reasoning-anything/actions/workflows/ci.yml/badge.svg)](https://github.com/chow651/reasoning-anything/actions/workflows/ci.yml)
[![Python >= 3.11](https://img.shields.io/badge/python-%3E%3D3.11-3776ab?style=flat-square)](scripts/pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue?style=flat-square)](LICENSE)

[English](README.md) | 简体中文

## 做什么用

大语言模型直接推理排班约束、整数溢出、非单调权限规则、并发竞态、贝叶斯基础率、纳什均衡或因果图时很容易算错；就算临时写代码调求解器，也经常遇到前提自相矛盾导致真空成立、把 `x < 5` 这种不可达上界当成最优解、或者没复核求解结果的问题。

`reasoning-anything` 把 [`SKILL.md`](SKILL.md)（指导模型怎么建模和选引擎）和 `scripts/ra_lib/` 里的 Python 工具配在一起，强制做四件事：

1. **先查前提是否成立**：做 `VERIFY` 前先查前提有没有解，前提本身矛盾时直接返回 `INFEASIBLE_PREMISES`，不会返回 `VALID`。
2. **用纯 Python 复核解**：凡是 `SAT`、`OPTIMAL`、`COUNTEREXAMPLE`，都必须再过一遍模型自带的纯 Python `check_witness()`，并用正反例（`non_vacuity_cases`）检查复核函数本身不是空壳。
3. **检查最优值能不能取到**：优化算出 `lower == upper` 后，会固定 `objective == bound` 重解一次，区分 `OPTIMAL_PROVEN` 和 `BOUND_NOT_ATTAINED`。
4. **检查超时声明和隐含假设**：`validate_certificate()` 拒绝把超时或有界搜索的结果标成 `UNBOUNDED_PROOF`；`ra enrich` 会逐个开关隐含假设（`C_imp`），看哪条假设会改变结论。

## 示例：冲突规则定位与修复（MUS / MCS）

三条规则两两相容、合在一起矛盾时（基准 `B10`），`ra diagnose` 会找出最小冲突子集（MUS），按权重列出最小删改方案（MCS），并附上删掉最便宜规则后的具体可行解：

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

## 基准测试

运行 `uv run --project ./scripts ra bench --json`（12/12 通过，约 1.7 秒；单元测试 30/30 通过）：

| 编号 | 题目 | 引擎 | 结果 | 耗时 |
| --- | --- | --- | --- | --- |
| `B01` | 护士排班 | `ortools-cpsat` | `OPTIMAL_PROVEN`（0% 间隙） | 481 ms |
| `B02` | 16 位计数器溢出 | `z3-qf_bv` | `COUNTEREXAMPLE`（`c=2, step=65535 -> 1`） | 33 ms |
| `B03` | 非单调访问控制策略 | `clingo-asp` | `SAT`（`FEASIBLE_ONLY`） | 18 ms |
| `B04` | 符号恒等式证明 | `sympy` | `VALID`（`UNBOUNDED_PROOF`，含定义域条件） | 456 ms |
| `B05` | 互斥锁竞态 vs 原子互斥 | `explorer-bfs` | 缺陷版 `COUNTEREXAMPLE` / 原子版 8 状态完备证明 | 1.5 ms |
| `B06` | 基础率贝叶斯 + EVPI / EVSI | `prob-bayes` | `OPTIMAL_PROVEN`（后验 `1/6`，EVPI `2.0`，EVSI `0.99`） | 2.7 ms |
| `B07` | 非对称一般和纳什均衡 | `game-support-enumeration` | `VALID`（`BOUNDED`，最大偏离 `1.1e-16`） | 338 ms |
| `B08` | 混淆 vs 后门调整因果图 | `causal-backdoor` | `NOT_IDENTIFIABLE` vs 最小调整集 `{Z}` | 217 ms |
| `B09` | 混合整数配料（MILP） | `scipy-highs-milp` | `OPTIMAL_PROVEN`（`obj = 1900.0`） | 2.3 ms |
| `B10` | 两两相容的 MUS / MCS | `z3-mus-mcs` | `INFEASIBLE_PREMISES` + 按权重排序 MCS 与修复解 | 56 ms |
| `B11` | 解唯一性与 `C_imp` 翻转 | `z3-enrich` | 区分 `INVARIANT` 与 `FLIPS_VERDICT` | 6.5 ms |
| `B12` | 证书一致性检查 | `contract+engines+runner` | 拦截真空证明、不可达上界、复核失败、超时误标 | 85 ms |

## 安装与使用

需要 Python `>= 3.11` 和 [`uv`](https://docs.astral.sh/uv/)。

```bash
uv sync --project ./scripts
uv run --project ./scripts ra probe --json
uv run --project ./scripts pytest -q
uv run --project ./scripts ra bench --json
```

常用命令：

```bash
ra probe [--json]                                     # 检查各求解器是否可用及版本
ra run <model.py> [--timeout S] [--enrich] [--json]   # 运行模型、复核解并检查证书
ra check <model.py> --witness <w.json> [--json]       # 只运行纯 Python check_witness 与正反例
ra diagnose <model.py> [--timeout S] [--json]         # 计算 MUS 和按权重排序的 MCS
ra enrich <model.py> [--timeout S] [--json]           # 唯一性、C_imp 翻转、敏感度、Pareto
ra explore <system.py> [--max-depth K] [--json]       # BFS 状态空间搜索
ra game <spec.py|json> [--json]                       # 纳什均衡求解
ra bayes <spec.py|json> [--json]                      # 精确贝叶斯后验、EVPI/EVSI 与阈值
ra causal <spec.py|json> [--json]                     # 因果 DAG 后门可识别性检查
ra audit <result.json>                                # 检查证书 JSON 是否自洽
ra bench [--json]                                     # 运行 12 项基准测试
```

<details>
<summary>模型文件约定（<code>assets/model_template.py</code>）与目录结构</summary>

| 符号 | 说明 |
| --- | --- |
| `META` | `{name, primitive, engine, timeout_s, seed}` |
| `VARS` | 变量表：`{name, type, domain, source}` |
| `ASSUMPTIONS` | `[{id, nl, kind, active}]`，`kind` 为 `C_exp \| C_imp \| premise \| invariant` |
| `solve(active_c_imp=None, timeout_s, seed) -> dict` | 返回 `{verdict, claim_type, witness, bound, reason, ...}` |
| `check_witness(witness, active_c_imp=None) -> (bool, [str])` | 纯 Python 复核函数（不依赖求解器） |
| `non_vacuity_cases() -> list[dict]` | 喂给 `check_witness` 的已知正反例 |
| `build_diagnosis_spec()` | `{hard, rules: {id: (nl, z3_expr)}, weights}`，供 `ra diagnose` 使用 |

```text
reasoning-anything/
├── SKILL.md                   # Agent Skill 说明
├── assets/model_template.py   # 可运行的模型模板
├── references/                # 各引擎用法、建模与检查说明
├── scripts/
│   ├── pyproject.toml         # uv 工程（ra-engine）
│   └── ra_lib/                # contract / engines / diagnose / enrich / runner / cli / explorer / game / prob / causal
├── benchmarks/suite.py        # 12 项基准测试
└── tests/test_ra.py           # 30 项单元测试
```

</details>

## License

[MIT](LICENSE)
