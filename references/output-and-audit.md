# 交付与审计：声明类型、报告契约与审计证书

本文件规定两件事：面向人的回复怎么写，和机器可读的审计证书长什么样。
核心顺序是人读回复在前、证书按需后补（on demand）；证书不是日常回答的正文，
但没有证书，用户要求复核时拿不出证据的结论只是草稿。

## 1. 人优先报告契约（Human-First Reporting Contract）

### 1.1 句法骨架

先用用户熟悉的词直接回答。第一句给结论，第二句给最关键的理由、数字、方案、反例或路径。
不要把模型变量、公式、状态码或假设清单直接当答案。

- **第 1 句 = 结论**：用户只读这一句就能知道结果。
- **第 2 句 = 见证/数字/原因**：最关键的一个方案、反例、数值或理由。
- **默认总长 2–4 句**：日常回答两到四句完成；复杂结果先给总答案，再用最短例子说明。
- 公式、变量表、求解状态、详细范围和复跑命令只在它们帮助用户理解、核对或复现时展开。

### 1.2 只呈现会改变结论的条件

- 只呈现会改变结论或用户行动的条件。若不同合理解释得到同一结论，静默折叠（collapse）
  这些 `C_imp` 分支，不打扰用户。
- 若解释不同会改变结论，简短并列各自结果，并点出需要确认或翻转的那条规则；
  指名确切翻转结论的规则（the exact flipping rule），不要罗列全部假设清单。
- 若适用范围没有超出用户问题，不额外附加泛化的范围声明。
- 不要为了显得谨慎而罗列遥远可能性、重复免责声明或把明确结论改写成模糊措辞
  （zero disclaimer theater）。限定条件若删掉仍不影响答案，就删掉它。

交付前做可读性检查：读者能否只看开头就知道答案和关键理由？每个限定条件是否会实际改变结论
或下一步？内部保存「模型内结论」和「现实适用条件」，对用户只说明会改变答案或行动的差异。
缺少证据时，直接说结果是基于哪些输入计算的，不把它包装成已核实的现实事实。

### 1.3 技术细节按需展开的四段契约

用户要求证据或结果复杂到需要展开时，用以下四段契约组织（顺序固定，段间不加评价性套话）：

1. `Formal Specification`：列出 `V`、`D`、`T`、`C_exp`、启用的 `C_imp`、查询和后端。
2. `Operation & Status`：列出原语、状态、求解器版本、范围、步数、场景和 `UNKNOWN` 原因。
3. `Witness / Assignment`：列出方案、反例、路径、策略、概率区间或证明引用。没有见证时写 `NONE`。
4. `Binding Constraints`：列出真正限定结果的规则、冲突核、目标界、策略信息或证明前提。

## 2. 声明类型与结论分类法（ClaimType & Verdict Taxonomy）

每次交付必须带 `claim_type`。声明强度不得超过引擎实际达到的证据等级；
有界引擎不得产生无界证明声明（F3）。下表给出每个取值的确切含义与禁止误用。

| `claim_type` | 确切含义 | 禁止误用 |
|---|---|---|
| `UNBOUNDED_PROOF` | 在声明的模型与理论范围内对任意对象成立。引擎是完备判定程序（SMT 声明理论、完整枚举带基数论证、归纳证明），或探索器队列排空未触顶 | 禁止由有界搜索（BMC 到 `k`、Alloy 范围 `n`、限时 incumbent）冒充。有限步未找到反例不是无界证明 |
| `BOUNDED` | 在显式界内成立或排除了显式界内的反例，必须同时给出界（`k`、`n`、深度、状态数、理由） | 禁止省略界；禁止把 `BOUNDED(k)` 写成「已证明安全/普遍成立」 |
| `OPTIMAL_PROVEN` | 已证明最优：现任解与下界/上界一致（CP-SAT 的 `OPTIMAL`、HiGHS 间隙为 0、Z3 界复核可达） | 禁止把可行解、启发式结果或限时 incumbent 写成已证明最优；禁止跳过界可达性复核（严格界不可达 ⇒ `BOUND_NOT_ATTAINED`） |
| `OPTIMAL_WITHIN_GAP` | 已知最优间隙内最优，必须给出间隙数值或百分比与对偶界 | 禁止省略间隙只报现任解；禁止把大间隙结果口头说成「基本最优」不报数 |
| `FEASIBLE_ONLY` | 找到了一个满足约束的见证，但不主张最优或唯一 | 禁止暗示唯一性或最优性；需要时用 `ra enrich` 补唯一性与替代解 |
| `NOT_IDENTIFIABLE` | 在给定图/数据下效应不可识别（因果后门被未观测混杂阻断等），拒绝点估计 | 禁止用回归系数、相关或默认调整集冒充因果效应；须指名未被阻断的后门路径 |
| `INFEASIBLE_PREMISES` | 前提集 `C` 本身不可行，`VERIFY` 等全称查询在真空前提下无意义 | 禁止在前提不可行时继续报告性质成立/不成立；先回建模阶段修前提 |
| `COUNTEREXAMPLE` | 找到了违反性质 `I` 的具体见证（赋值、轨迹或路径），不存在则不得使用 | 禁止把「没找到反例」写成已证明；反例必须可重演（轨迹逐项可复验） |
| `BOUND_NOT_ATTAINED` | 优化界存在但在模型内不可达（典型：严格界、开放区间端点） | 禁止把界值本身当作已达到的最优解报告；须复核钉住界再解 |
| `UNKNOWN` | 在声明预算内未得出结论（超时、理论不可判定、触顶截断），须报告预算与最佳已知界/现任解 | 禁止用手工推理掩盖；禁止把 `UNKNOWN` 改写成 `UNSAT` 或 `VALID`；禁止隐藏超时信息 |

与 `claim_type` 并行的是判定值 `verdict`（`Verdict` 枚举，全大写）：
`SAT`、`UNSAT`、`OPTIMAL`、`VALID`、`COUNTEREXAMPLE`、`UNKNOWN`、`ERROR`、
`WITNESS_MISMATCH`、`NOT_IDENTIFIABLE`。`verdict` 回答「这次运行得到了什么」，
`claim_type` 回答「这份结论的证据强度」；两者不能互相替代。特别地：
`UNSAT`（证明无解）≠ `UNKNOWN`（预算内未决）；可行 ≠ 最优；
冲突核 ≠ 不可缩 MUS ≠ 最便宜 MCS 修复；概率数字 ≠ 事实；相关 ≠ 因果效应。
`WITNESS_MISMATCH` 表示见证未通过独立的普通 Python 双编码复核（`check_witness`），
此时不得交付该见证支持的结论。

证书字段与引擎结果的对应：`bound_or_gap` 记录界信息（格式如 `k=5`、`gap=3.2%`、
`BOUNDED(max_depth=..., max_states=..., reason=...)`、`COMPLETE(states=...)`）；
`claim_type = UNKNOWN` 时 `bound_or_gap` 写预算与停止阶梯等级，而不是留空。

## 3. 机器可读审计证书（AuditCertificate）

每个运行产出一份 JSON 对象。人读回复从中生成（不要反过来用回复代替证书）；
用户要求复核、模型被质疑或交付结论强度可疑时，运行 `ra audit` 校验证书，
校验通过才可引用其中结论强度（F3）。

### 3.1 证书结构

字段名与枚举取值与 `scripts/ra_lib/contract.py` 逐字一致：枚举是 `StrEnum`，
全部大写；必填字段是 `engine`、`primitive`、`verdict`、`claim_type`。

```json
{
  "engine": "cp-sat",
  "primitive": "OPT",
  "verdict": "SAT|UNSAT|OPTIMAL|VALID|COUNTEREXAMPLE|UNKNOWN|ERROR|WITNESS_MISMATCH|NOT_IDENTIFIABLE",
  "claim_type": "UNBOUNDED_PROOF|BOUNDED|OPTIMAL_PROVEN|OPTIMAL_WITHIN_GAP|FEASIBLE_ONLY|NOT_IDENTIFIABLE|INFEASIBLE_PREMISES|COUNTEREXAMPLE|BOUND_NOT_ATTAINED|UNKNOWN",
  "bound_or_gap": "k=5 | gap=3.2% | scope=n=4",
  "witness": {"…": "具体赋值，SAT/OPTIMAL 时打印"},
  "witness_check": "PASS",
  "assumptions": [
    {"id": "a3", "nl": "每名护士至多 3 个夜班（原文）", "kind": "C_exp", "active": true, "waived": false, "waive_reason": "", "cost": 1.0}
  ],
  "diagnosis": {
    "raw_core": ["a3", "a7"],
    "mus": ["a3", "a7"],
    "mus_nl": {"a3": "……", "a7": "……"},
    "mcs_ranked": [{"mcs": ["a7"], "size": 1, "cost": 1.0, "witness": {}, "verified": true}]
  },
  "enrichment": null,
  "non_vacuity": {"ok": true, "total": 5, "failures": []},
  "budgets": {"time_ms": 12000.0, "timeout_s": 30.0, "engine_version": "ortools 9.x"},
  "audit_checks": [{"ok": true, "errors": [], "warnings": []}],
  "summary": "一句话结论摘要",
  "extra": {}
}
```

字段说明（与 `contract.py` 的 `AuditCertificate` 一一对应）：

- `engine` / `primitive`：实际运行的引擎与查询原语，不填计划中想用的引擎。
- `verdict`（`Verdict`）：`SAT`、`UNSAT`、`OPTIMAL`、`VALID`、`COUNTEREXAMPLE`、
  `UNKNOWN`、`ERROR`、`WITNESS_MISMATCH`、`NOT_IDENTIFIABLE`，全大写。
- `claim_type`（`ClaimType`）与 `bound_or_gap`：证据强度与界信息，取值与第 2 节对应。
- `witness`：SAT/OPTIMAL/COUNTEREXAMPLE 时的具体见证；没有见证写 `null`，不得编造。
- `witness_check`：独立普通 Python 双编码校验结果，取值为 `"PASS"`、`"FAIL: …"` 或 `"N/A"`；
  FAIL 后续以 `FAIL:` 开头记下被违反的规则。
- `assumptions[]`：每条命名假设的 `id`、`nl`（自然语言原文）、`kind`
  （`C_exp|C_imp|premise|invariant`）、`active`（是否启用）、`waived`/`waive_reason`、`cost`。
- `diagnosis`：UNSAT 时的诊断（来自 `ra diagnose`），字段为 `raw_core`（原始冲突核）、
  `mus`（删除约简得到的不可再缩 MUS）、`mus_nl`（`{规则id: 自然语言}`）、
  `mcs_ranked`（按 `(cost, size)` 排序、逐个验证过的 MCS 修复列表）。
- `enrichment`：唯一性、替代见证、Pareto 前沿、敏感性翻转表（来自 `ra enrich`），无则为 `null`。
- `non_vacuity`：正/负/边界测试向量结果，形状为 `{ok, total, failures}`（F2）。
- `budgets`：`{time_ms, timeout_s, engine_version}`（模型运行时 runner 还会写入
  `seed`、`solve_ms`、`wall_ms`，超时时写入 `timeout_occurred: true`）。
- `audit_checks`：校验结果列表，每项是 `{ok, errors, warnings}` 字典（`validate_certificate` 的输出）。
- `summary`：一句话结论摘要；`extra` 是各引擎附加字段的暂存区，`to_dict()` 会把其中的键
  并入顶层（同名时已有顶层字段优先）。

`ra_lib` 各模块返回同一骨架：`to_dict()` 输出顶层字段加并入的 `extra` 键
（如 `prob` 的 `posterior`/`posterior_exact`、`game` 的 `equilibria`），模式见 `engine-playbooks.md`。

### 3.2 `ra audit` 校验规则

`ra audit <result.json>` 用 `contract.validate_certificate` 检查（下列第 1–3 条是
`validate_certificate` 的实际规则，第 4–5 条是诊断与退出码的约定）：

1. 模式完整性：必填字段 `engine`、`primitive`、`verdict`、`claim_type` 非空。
   `verdict` 与 `claim_type` 按大写归一化后比较。
2. 一致性：`UNBOUNDED_PROOF` 不得带有限的 `bound_or_gap`、不得来自有界引擎
   （`explorer`/`mc`/`bounded`/`bmc` 等）、不得在已超时（`budgets.timeout_occurred`）时成立；
   `OPTIMAL_PROVEN` 的 `bound_or_gap` 中报告的间隙必须为 0，且状态不得为 `UNKNOWN`。
3. 证据链：`verdict` 为 `SAT` / `OPTIMAL` / `COUNTEREXAMPLE` 时 `witness` 必须存在，
   且 `witness_check` 不得以 `FAIL` 开头；`VALID` 只允许来自 `VERIFY` 原语
   （前提可行性必须先查），且前提不得被显式标记为未查。
4. UNSAT 诊断（`ra diagnose` 的 `diagnosis`）：`mus` 可以是 `[]`（见下「规则 3 例外」）；
   当命名规则互相冲突时 `mus` 非空且不可再缩（删除约简保证），
   `mcs_ranked` 按 `(cost, size)` 排序。
5. 退出码：`ra audit` 在证书有效时退出 `0`，无效（含 `ERROR` 类错误）时退出 `1`；
   `ra` 其余子命令在 `verdict` 为 `ERROR` 或 `WITNESS_MISMATCH` 时退出 `1`。

规则 3 例外（`mus` 为空是合法的）：硬前提本身已 UNSAT、没有任何命名规则参与冲突时，
`diagnosis.mus` 为 `[]`，且 `claim_type` 为 `INFEASIBLE_PREMISES`——此时无解的前因是
前提矛盾，不是规则冲突。当命名规则之间互相冲突时，`mus` 非空且不可再缩，
`claim_type` 同样为 `INFEASIBLE_PREMISES`（前提加命名规则不可满足）。

校验失败的证书不能作为结论强度依据；按失败项回对应关卡（F1–F7）修复后重跑，
不要手改证书字段使其通过。

## 4. 端到端示例

### 4.1 SAT/OPT 示例：C_imp 分支折叠

> 问题：三台机器排六个工单，最小化总完工时间，每台机器同一时刻只能做一件（原文明确）。
> 另有隐含嫌疑：同一工单能否被拆到两台机器上接续（登记为 C_imp 分支 A/B）。

人读回复（实际交付，分支折叠后两句）：

排班可行，最短总完工时间为 14 小时，由机器 1 在工单甲上耗时 6 小时、机器 2 在乙上 5 小时、机器 3 在丙上 3 小时实现。工单是否允许拆分这一条在两种读法下工时相同，不影响结论，故未展开。

要点：第 1 句结论（含最优值与声明强度「最短」须有界证据支撑）；第 2 句见证与决定性数字；
`C_imp` 的拆分分支两边结论一致，静默折叠不提。声明类型 `OPTIMAL_PROVEN`，界在证书中。

按需展开的机器证书（摘要）：

```json
{
  "engine": "cp-sat", "primitive": "OPT",
  "claim_type": "OPTIMAL_PROVEN", "bound_or_gap": "gap=0.0 (dual bound 14)",
  "verdict": "OPTIMAL",
  "witness": {"M1": "jobA:6h", "M2": "jobB:5h", "M3": "jobC:3h"},
  "witness_check": "PASS",
  "assumptions": [
    {"id": "a1", "nl": "同一时刻每台机器至多一件", "kind": "C_exp", "active": true, "waived": false, "waive_reason": "", "cost": 1.0},
    {"id": "a2", "nl": "工单不拆分（C_imp 分支）", "kind": "C_imp", "active": false, "waived": false, "waive_reason": "", "cost": 1.0}
  ],
  "enrichment": {"unique": false, "alt_witness": {"M1": "jobB:5h", "M2": "jobA:6h", "M3": "jobC:3h"}},
  "budgets": {"time_ms": 400.0, "timeout_s": 30.0, "engine_version": "ortools 9.15"}
}
```

执行命令：`uv run --project <skill_dir>/scripts ra run <model.py>` → `ra check`（双编码）→
`ra enrich`（唯一性失败：存在另一最优排班，已在证书 `alt_witness` 记录）→ `ra audit`（PASS）。

### 4.2 UNSAT 示例：MUS + 最便宜 MCS 修复

> 问题：三个规则两两可满足、合在一起无解：预算上限、每单至少一人、两人同岗禁止。
> 交付前任一单条规则都成立，问冲突原因与最便宜的放松。

人读回复（实际交付）：

这三个规则合在一起无解，冲突最小核是预算上限、每单至少一人、两人同岗禁止三条，缺一不可。允许改规则时最便宜是放宽预算上限 8%（其余两条不动），其次是允许一人同时负责两个相邻岗点。

要点：第 1 句结论（无解 + MUS 成员的自然语言名）；第 2 句最便宜 MCS 修复与次选，
并注明改动语义。声明类型：UNSAT 属于模型内证明，`claim_type` 依引擎为有界/无界按范围标注；
修复排序来自诊断命令，不是口头建议。

按需展开的机器证书（摘要）：

```json
{
  "engine": "z3", "primitive": "CORE",
  "claim_type": "INFEASIBLE_PREMISES", "bound_or_gap": null,
  "verdict": "UNSAT",
  "witness": null,
  "witness_check": "N/A",
  "assumptions": [
    {"id": "a1", "nl": "总预算上限", "kind": "C_exp", "active": true, "waived": false, "waive_reason": "", "cost": 1.0},
    {"id": "a2", "nl": "每单至少一人", "kind": "C_exp", "active": true, "waived": false, "waive_reason": "", "cost": 1.0},
    {"id": "a3", "nl": "两人同岗禁止", "kind": "C_exp", "active": true, "waived": false, "waive_reason": "", "cost": 1.0}
  ],
  "diagnosis": {
    "raw_core": ["a1", "a2", "a3"],
    "mus": ["a1", "a2", "a3"],
    "mus_nl": {"a1": "总预算上限", "a2": "每单至少一人", "a3": "两人同岗禁止"},
    "mcs_ranked": [
      {"mcs": ["a1"], "size": 1, "cost": 1.0, "witness": {}, "verified": true},
      {"mcs": ["a3"], "size": 1, "cost": 2.0, "witness": {}, "verified": true}
    ]
  },
  "budgets": {"time_ms": 1200.0, "timeout_s": 30.0, "engine_version": "z3 5.x"}
}
```

执行命令：`uv run --project <skill_dir>/scripts ra run <model.py>`（得 UNSAT）→
`ra diagnose <model.py>`（删除法缩 MUS + MCS 排序）→ `ra audit`（PASS）。
注意区分：`unsat_core()` 当场得到的子集若未经诊断命令缩减，不得称为最小核；
修复建议必须来自 MCS 排序，不得凭感觉给「改这条」。

## 5. 交付前检查单

- [ ] 第 1 句是结论，第 2 句有唯一最关键的见证/数字/理由；默认 2–4 句，无免责声明剧场。
- [ ] `claim_type` 已标注且强度不超过引擎实际证据；`BOUNDED` 带界，`OPTIMAL_*` 带界/间隙。
- [ ] `C_imp` 分支：结论不翻转则折叠不提，翻转则点名确切翻转规则并并列分支结果。
- [ ] 六条认识论断言无误：`UNSAT ≠ UNKNOWN`、有界 ≠ 无界证明、可行 ≠ 最优、核 ≠ MUS ≠ MCS、
      概率 ≠ 事实、相关 ≠ 因果效应。
- [ ] 证书可由 `ra audit` 校验通过；模型、命令、输入可复跑（版本、种子、预算在证书中）。
- [ ] 保存模型文件与证书路径以便复核；没有见证时证书 `witness` 写 `NONE`，不编造。
