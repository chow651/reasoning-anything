<div align="center">

# reasoning-anything

**把自然语言中的规则、约束、协议与不确定性编译成可机检模型，输出带独立复核与机械审计的 `AuditCertificate`。**

[![CI](https://github.com/chow651/reasoning-anything/actions/workflows/ci.yml/badge.svg)](https://github.com/chow651/reasoning-anything/actions/workflows/ci.yml)
[![Python >= 3.11](https://img.shields.io/badge/python-%3E%3D3.11-3776ab?style=flat-square)](scripts/pyproject.toml)
[![Benchmarks 12/12](https://img.shields.io/badge/benchmarks-12%2F12%20passed-2ea44f?style=flat-square)](#12-项跨引擎基准成绩)
[![Tests 30/30](https://img.shields.io/badge/tests-30%2F30%20passed-2ea44f?style=flat-square)](tests/test_ra.py)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue?style=flat-square)](LICENSE)

[English](README.md) | 简体中文

</div>

---

## 解决什么问题

大语言模型在做排班约束、位宽溢出、非单调权限规则、并发竞态、基础率贝叶斯陷阱、纳什均衡和因果混淆分析时，往往说得头头是道却在关键边界上悄然算错。即便临时调用求解器，仍可能掉进三类经典陷阱：**前提本身矛盾导致的真空 `VALID`**、**严格不等式无法达到的上界被误报为 `OPTIMAL`**，以及**未做独立复核的错误见证**。

`reasoning-anything` 采用 **「薄 Agent Skill（[`SKILL.md`](SKILL.md)）+ 多引擎可执行求解工作台（`ra` CLI）」** 架构：每条结论都固定预算与随机种子、强制通过纯 Python 独立 `check_witness` 复核，并经 `validate_certificate()` 机械一致性审计后封装为 `AuditCertificate`。

```text
自然语言问题（规则 / 约束 / 协议 / 决策与不确定性）
        │
        ▼
  SKILL.md 路由 ───► 拆分显式约束 (C_exp) 与隐含假设 (C_imp)
        │
        ▼
  多引擎求解 ──────► Z3 · CP-SAT · Clingo · SymPy · HiGHS · BFS · Bayes · Nash · Causal
        │
        ▼
  独立审计门禁 ────► 前提可行性检查 · 纯 Python check_witness · 非空虚正负例
        │            MUS/MCS 最小冲突修复 · C_imp 假设翻转矩阵 · 证书一致性审计
        ▼
  AuditCertificate ► verdict · claim_type · witness · witness_check · budget · audit_ok
```

---

## 实战效果示例：冲突诊断与最便宜修复

以基准 **B10** 为例——三条规则两两相容，但合在一起无解。`ra diagnose` 不会凭感觉猜“大概是哪条错了”，而是用删除约简抽出不可约冲突核心（MUS），按 `(总权重, 基数)` 排序枚举全部最小修复集（MCS），并给出删掉最便宜规则后的可验证修复解：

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

---

## 12 项跨引擎基准成绩

运行 `uv run --project ./scripts ra bench --json`（**12/12 全部通过，总耗时 1.70s**）：

| 编号 | 基准任务 | 领域 | 引擎 | 判定与主张强度 | 耗时 |
| --- | --- | --- | --- | --- | --- |
| `B01` | 护士排班优化 | 运筹规划 | `ortools-cpsat` | `OPTIMAL` · `OPTIMAL_PROVEN`（0% 间隙） | 481 ms |
| `B02` | 16 位计数器溢出反例 | 算术安全 | `z3-qf_bv` | `COUNTEREXAMPLE`（`c=2, step=65535 -> 1`） | 33 ms |
| `B03` | 非单调访问控制策略 | 逻辑 / ASP | `clingo-asp` | `SAT` · `FEASIBLE_ONLY` | 18 ms |
| `B04` | 精确符号恒等式证明 | 代数 | `sympy` | `VALID` · `UNBOUNDED_PROOF`（含定义域守卫） | 456 ms |
| `B05` | 互斥锁竞态 vs 原子互斥 | 并发协议 | `explorer-bfs` | 缺陷版 `COUNTEREXAMPLE` / 原子版 8 状态完备证明 | 1.5 ms |
| `B06` | 基础率陷阱 + EVPI / EVSI | 贝叶斯决策 | `prob-bayes` | `OPTIMAL_PROVEN`（后验 `1/6`，EVPI `2.0`，EVSI `0.99`） | 2.7 ms |
| `B07` | 非对称一般和纳什均衡 | 博弈论 | `game-support-enumeration` | `VALID` · `BOUNDED`（最大偏离 `1.1e-16`） | 338 ms |
| `B08` | 混淆不可识别 vs 后门调整 | 因果推断 | `causal-backdoor` | `NOT_IDENTIFIABLE` vs 最小调整集 `{Z}` | 217 ms |
| `B09` | 混合整数配料 MILP | 运筹规划 | `scipy-highs-milp` | `OPTIMAL` · `OPTIMAL_PROVEN`（`obj = 1900.0`） | 2.3 ms |
| `B10` | 两两相容但整体冲突 MUS/MCS | 冲突诊断 | `z3-mus-mcs` | `INFEASIBLE_PREMISES` + 按代价排序 MCS 与修复解 | 56 ms |
| `B11` | 解唯一性与 `C_imp` 翻转矩阵 | 假设敏感度 | `z3-enrich` | 区分 `INVARIANT` 与 `FLIPS_VERDICT` | 6.5 ms |
| `B12` | F1–F4 机械安全门禁 | 证书审计 | `contract+engines+runner` | 拦截真空证明、不可达上界、见证失配与超时越权声明 | 85 ms |

---

## 四道 Fail-Closed 机械安全门禁

1. **前提可行性优先**：`VERIFY` 先检验前提本身是否可满足；前提 UNSAT 直接报 `INFEASIBLE_PREMISES`，杜绝真空 `VALID`。
2. **见证双重编码复核**：所有 `SAT` / `OPTIMAL` / `COUNTEREXAMPLE` 必须通过模型自带的纯 Python `check_witness()` 复核，并用已知正负例 `non_vacuity_cases()` 抓出永远返回 True 的空壳复核器；复核失败直接改判 `WITNESS_MISMATCH`。
3. **最优性可达归因**：优化在 `lower == upper` 后再固定 `objective == bound` 重解一次，区分 `OPTIMAL_PROVEN` 与严格不等式陷阱下的 `BOUND_NOT_ATTAINED`。
4. **证书审计与隐含假设翻转**：`validate_certificate()` 拒绝超时或有界引擎产出 `UNBOUNDED_PROOF`；`c_imp_sensitivity_matrix()` 对每个隐含假设单独开关对比，标出真正会翻转结论的 `FLIPS_VERDICT` 假设并强制向用户披露。

---

## 快速开始

需要 **Python ≥ 3.11** 与 [`uv`](https://docs.astral.sh/uv/)。

```bash
# 1. 在独立 uv 环境中安装求解器依赖
uv sync --project ./scripts

# 2. 探测本机全部引擎可用性与版本
uv run --project ./scripts ra probe --json

# 3. 运行 30 项单元测试与 12 项跨引擎基准
uv run --project ./scripts pytest -q
uv run --project ./scripts ra bench --json
```

### 常用 `ra` 命令

```bash
ra probe [--json]                                     # 探测全部引擎可用性与版本
ra run <model.py> [--timeout S] [--enrich] [--json]   # 运行模型、独立复核见证并审计证书
ra check <model.py> --witness <w.json> [--json]       # 仅跑纯 Python check_witness + 非空虚性用例
ra diagnose <model.py> [--timeout S] [--json]         # 计算不可约 MUS 与按权重排序的 MCS 修复方案
ra enrich <model.py> [--timeout S] [--json]           # 唯一性探针 / C_imp 翻转矩阵 / 敏感度 / Pareto
ra explore <system.py> [--max-depth K] [--json]       # 显式状态空间 BFS 并发与协议检查
ra game <spec.py|json> [--json]                       # 纳什均衡支撑枚举
ra bayes <spec.py|json> [--json]                      # 精确贝叶斯后验、EVPI/EVSI 与决策阈值
ra causal <spec.py|json> [--json]                     # 因果 DAG 后门可识别性与最小调整集
ra audit <result.json>                                # 对证书 JSON 执行机械一致性审计
ra bench [--json]                                     # 运行全部 12 项跨引擎基准
```

---

## 模型约定与仓库结构

<details>
<summary>展开查看模型接口约定（<code>assets/model_template.py</code>）与仓库目录</summary>

模型文件是普通 Python 模块，由 `runner.py` 动态加载：

| 符号 | 说明 |
| --- | --- |
| `META` | `{name, primitive, engine, timeout_s, seed}` |
| `VARS` | 变量表：`{name, type, domain, source}` |
| `ASSUMPTIONS` | `[{id, nl, kind, active}]`，`kind` ∈ `C_exp \| C_imp \| premise \| invariant` |
| `solve(active_c_imp=None, timeout_s, seed) -> dict` | 返回 `{verdict, claim_type, witness, bound, reason, ...}` |
| `check_witness(witness, active_c_imp=None) -> (bool, [str])` | 纯 Python 双重编码复核，禁止信任求解器 |
| `non_vacuity_cases() -> list[dict]` | `{name, expect: "pass"\|"fail", witness}` 已知正负例 |
| `build_diagnosis_spec()` | `{hard, rules: {id: (nl, z3_expr)}, weights}`，供 `ra diagnose` 计算 MUS/MCS |

```text
reasoning-anything/
├── SKILL.md                   # Agent Skill 路由与自验证协议
├── assets/model_template.py   # 可直接运行的完整模型模板
├── references/                # 引擎手册、建模规范、路由与审计参考
├── scripts/
│   ├── pyproject.toml         # 独立 uv 工程（ra-engine）
│   └── ra_lib/                # contract / engines / diagnose / enrich / runner / cli / explorer / game / prob / causal
├── benchmarks/suite.py        # 12 项跨引擎基准套件（`ra bench`）
└── tests/test_ra.py           # 30 项核心与机械安全门禁测试
```

</details>

## 相关项目

- **[agent-skills](https://github.com/chow651/agent-skills)** — 面向 Codex、Claude Code 与 OpenCode 的模块化 Agent Skills 合集（含声明式依赖解析与原子回滚安装器）。

## License

[MIT](LICENSE)
