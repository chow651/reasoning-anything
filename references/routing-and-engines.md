# 路由与引擎：按问题结构选后端

本文件是引擎选择的唯一权威来源。主文件 `SKILL.md` 第 4 节的快速表是摘要；
出现含糊匹配（一个问题同时符合两行）、引擎不可用或求解超时，必须回读本文件进行判别。

原则：**按搜索结构选引擎，不按熟悉程度选引擎**。可满足性与任意混合理论任意证明 → SMT；
带全局结构的组合搜索（排程、分配、装箱）→ CP-SAT；连续、凸或纯线性松弛 → HiGHS；
默认与例外 → ASP；闭式代数 → SymPy 精确计算；随时间的可达性 → 显式状态探索或 BMC；
概率 → 精确离散贝叶斯枚举；博弈与因果 → 线性规划与结构因果模型，不是通用搜索。

每个运行先执行探针：

```bash
uv run --project <skill_dir>/scripts ra probe
```

探针结果只回答「引擎是否可用、版本多少」。缺失是一行 CLI 引入的事，不是结论的拒绝理由；
只有探针可用、求解器仍返回 `UNKNOWN`，才进入本文件的超时阶梯。

## 1. 完整路由矩阵（10 个领域，8 个本地引擎族）

| # | 领域（触发短语） | 主要引擎 | 升级/备选 | Python 入口 | 转向触发条件 |
|---|---|---|---|---|---|
| 1 | 逻辑、SMT、算术/位向量/数组、不变量、反例：`prove/disprove`、溢出、协议不变量 | **Z3**（`z3-solver`），可用时辅以 cvc5 互查 | 组合运行两求解器，交集结论 | `z3.Solver()`、`set(logic="QF_LIA"/"QF_BV")`、超时参数 | 非线性/数组繁重或需要证明对象、量词时比较 cvc5；超过 10 秒按理论拆分。cvc5 是可选的外部交叉核查工具，不随本 Skill 打包（不在 `scripts/uv.lock` 中），不可用时报告缺失，不假装已互查 |
| 2 | 排程、轮班、路由、分配、装箱、离散优化：`minimise makespan`、`no overlap`、`each to exactly one` | **OR-Tools CP-SAT** | 纯线性核心转 HiGHS MILP；大规模邻域搜索仅作启发式 | `CpModel`、`NewIntervalVar`、`AddNoOverlap/AddCumulative/AddAllDifferent/AddCircuit`、并行参数 | 连续变量或凸成本 → 第 3 行；需要 UNSAT 核 → 用布尔假设编码 |
| 3 | 线性/混合整数/连续/凸优化：调配、组合、带成本的流、`best mix` | **HiGHS**（经 `scipy.optimize.milp/linprog`），建模层可用 CVXPY | 锥/QP 用 Clarabel 等后端；仅作备选 | `milp(c, integrality, bounds, LinearConstraint)`；CVXPY 先检查 DCP | 非凸/析取/逻辑副条件 → CP-SAT 或 Z3；DCP 违规 → 改建模，绝不强行求解 |
| 4 | 非单调规则、默认、例外、政策合规：`unless`、`by default`、`permit unless denied` | **Clingo (ASP)** | 闭规则手写落地后可用 Z3/CP-SAT | `clingo.Control`、选言规则 `{}`、`#show`、弱约束 `#minimize` | 需要大域算术优化 → 混合：Clingo 落地，CP-SAT 优化 |
| 5 | 符号数学：代数、恒等式、递推、特征值、待证明恒等式 | **SymPy 精确**（`Rational`、带假设的符号） | 数值检查（mpmath/SciPy）只能作见证，不能作证明 | `simplify/solve/dsolve/eigenvals`、`ask`、假设 `real=True/positive=True` | 浮点容差决定真假 → 必须改精确推导；超越函数 → 明说仅数值结果 |
| 6 | 图/流/匹配/依赖/DAG：最短路、最大流、二分匹配、关键路径、可达性 | **NetworkX 算法**（精确、多项式） | 受限变体用 OR-Tools Graph | `nx.shortest_path/max_flow/min_cost_flow/hungarian`、`dag_longest_path` | NP 难风味（TSP、染色、Steiner）→ CP-SAT；NetworkX 只给界或启发式 |
| 7 | 状态机、并发、协议、工作流：安全性、活性、死锁、`can the system reach…` | **(a)** `ra_lib.explorer` 显式 BFS/DFS（最短轨迹）**(b)** Z3/CP-SAT 有界模型检验 | CEGAR：抽象 → 反例 → 精化 | `TransitionSystem` 手写转移；Z3 按步展开 `x_{t+1}=T(x_t,u_t)` | 状态空间 > 约 10^6 或符号参数 → BMC 与界递增 `k=1,2,4…`；活性 → 明说公平性假设 |
| 8 | 不确定性：贝叶斯、信念更新、决策树、价值信息、MDP、随机优化、蒙特卡洛 + CI | **精确离散贝叶斯 + NumPy/SciPy**；MDP 值迭代手写 | `scipy.stats` 后验；未经敏感性扫荡不采信模型估计的概率作输入 | 离散联合枚举；`mdp_value_iteration(P, r, gamma)`；固定种子 MC + Wilson/bootstrap CI | 连续先验 → 能解析则解析；缺效用 → 给 Pareto 前沿，不硬编权重 |
| 9 | 策略互动：零和/一般和博弈、纳什、支配策略、拍卖/机制 | **LP 极小极大**（零和）；**支撑枚举**（一般和，≤4×4） | 互补形式化后用最佳回应校验 | 零和：`scipy.linprog` 对偶一对；一般和：支撑 ≤4×4 求无差异方程并验无偏离 | 超过 4×4 一般和 → 明说未计算精确均衡，只给迭代严格占优与纯策略搜索，声明降为 `FEASIBLE_ONLY`/`BOUNDED` |
| 10 | 因果推理与反事实：`would X have changed Y`、政策效果、混杂 | **SCM / Pearl do-演算**（图手术 + 调整） | 仅当前向图许可时用前门/工具变量 | NetworkX DAG + 枚举结构方程；后门检查 = d-分离 | 回路上有未观测混杂 → 拒绝点估计，给界与敏感性 |

注：第 7 行的显式探索器是本地最高杠杆组件。协议类问题多为可达性问题，最短反例轨迹本身就是答案；
60 行 BFS 优于一个写错的 SMT 编码。策略：先 BFS 并设状态上限；触顶则切 BMC 并标 `BOUNDED(k)`。

## 2. 判别程序：量化阈值与决胜规则

按顺序回答，命中即停；多行同时命中时用决胜规则裁决，不要并行试错一圈了事。

### 2.1 结构判别（从上往下）

1. **问题含位运算、量词、数组理论或字符串理论？** 是 → Z3（cvc5 仅作可选外部交叉核查，不在 `uv.lock` 内）。这类结构 CP-SAT
   无法表达，不要硬塞进 CP-SAT。
2. **问题含「区间」「机器/资源」「每个恰好一次」「回路」等全局结构？** 是 → CP-SAT。
   结构词包括：`no overlap`（不重叠）、`cumulative`（累计资源）、`all different`
   （全部相异）、`circuit`（回路）、`sequence`（序列）。哪怕同时含算术，先 CP-SAT。
3. **目标与约束全为线性（变量取实数或整数），没有析取/逻辑副条件？** 是 → HiGHS。
   连续变量占比大于 0 且成本凸、约束线性时，HiGHS 的对偶界是精确证书，不要用 CP-SAT 凑。
4. **规则含默认与例外（unless / by default / override）？** 是 → Clingo。默认规则译成物质蕴含
   会得出错误许可/拒绝结论。
5. **目标是代数恒等式精确证明或闭式解？** 是 → SymPy 精确推导。浮点采样只能当见证。
6. **问题是多项式可解的图问题（最短路、最大流、匹配、DAG）？** 是 → NetworkX 算法本身。
   不要用通用求解器重写一个已知多项式算法。
7. **问题问随时间的转移、并发交错、死锁、协议轨迹？** 是 → 先 `ra_lib.explorer`，
   再按规模升 BMC。状态空间小而深用 BFS，大而浅或带符号参数用 BMC。
8. **问题含给定概率分布、期望或最优决策？** 是 → `ra_lib.prob` 精确枚举。
   没有数据或分布假设时不输出概率数字；参数不确定时做敏感性扫荡。
9. **问题是多方收益矩阵与均衡？** 是 → `ra_lib.game`。不要用 prose「最佳响应」冒充计算。
10. **问题问干预效应或反事实？** 是 → `ra_lib.causal` 后门检查先行；
    识别不出就报告不可识别，不做相关回归冒充效应。

### 2.2 决胜规则（多行命中时如何裁决）

- **排程 + 算术同时命中第 1、2 行时，选第 2 行（CP-SAT）。** 见第 3 节：Z3
  `Optimize` 在区间/分配问题上慢约两个数量级。可把 CP-SAT 解钉住后用 Z3 复核关键算术性质，
  或把不可表达的量化部分单独剥离给 Z3 处理。
- **线性 + 逻辑副条件**（如「容量 ≤ 10 或者开启备用机」）：逻辑多用 CP-SAT；若逻辑只是
  少量布尔门控且线性部分为主，先 HiGHS 固定整数部分再分情形。判据：逻辑条件超过 3 个
  相互纠缠的析取 → CP-SAT；1–2 个门控 → 分情形枚举后各跑 HiGHS。
- **含整数+连续混合的线性优化**（如调配中仅 2 个整变量）：HiGHS MILP；DP/工程师不得
  一刀切全整数或全连续。
- **ASP + 算术优化**（政策规则落地后要优化求解大规模域）：Clingo 落地默认规则，
  CP-SAT 接优化；不要把稳定模型语义硬译进 Z3。
- **精确性优先于速度**：恒等式、金额、精确概率问题优先 SymPy/理数，即使慢。
  浮点容差不得作为正确性证明。
- **规模在灰区时先测再选**：区间变量 ≥ 50 或资源约束 ≥ 3 条全局约束 → 必走 CP-SAT；
  变量 ≤ 20 且结构简单、又需要证明对象（如不变量）→ Z3。灰区先跑短预算探针，
  记录时间后按第 4 节阶梯升级，不要默认长跑 Z3。

## 3. 为什么 CP-SAT 在排程/分配上快约 100 倍（且反向规则）

这不是调参差异，是编码结构差异，不要重复踩坑：

1. **原生全局约束对原生展开。** `AddNoOverlap`、`AddCumulative`、`AddAllDifferent`、
   `AddCircuit` 带专用传播器（edge-finding、时间表、all-diff 过滤）。Z3 把同一条件展开成
   O(n²) 对析取 `end_i ≤ start_j ∨ end_j ≤ start_i`，传播弱、平方膨胀，
   求解器每个节点都要重推结构。
2. **组合与并行。** CP-SAT 同时运行 8 个以上 worker：SAT 核心、LP 松弛、大邻域搜索修复、
   可行性泵，竞相求解。Z3 `Optimize` 本质是单策略 DPLL(T) 加目标分支定界，没有 LNS 与 worker 竞速。
3. **目标处理。** CP-SAT 从目标界学习子句，LP worker 快速给出强对偶界。Z3 优化循环增量重解，
   界弱；小目标可接受，100 个以上区间变量基本无望。
4. **经验证据。** Perron《CP-SAT for Scheduling》(2024) 与 2026 年 job-shop/轮班基准一致表明
   CP-SAT 在含全局结构的实例上占优；经典的 clique 玩具已显示 Z3 与 OR-Tools SAT 之间
   存在数量级差距——在全局约束出现之前就已如此。

**规则：问题含区间、机器、「每个恰好一次」或回路时，Z3-Optimize 即使最后能跑完也是错的工具。**
反向规则同样成立：位运算推理、量词、数组理论、证明生成——CP-SAT 无法表达，不要硬塞。
可疑时按 2.2 的灰区阈值先短跑探针，而不是凭感觉选引擎再长跑。

## 4. 五级超时与升级阶梯（F7）

禁止一次无界英雄式求解。每次求解先设明确时间/节点预算；`unknown`/超时后按序升级，
报告在哪一级停止、预算花了多少、最佳界/现任解是什么。引擎转向胜过加长超时。

| 级 | 动作 | 执行要点 | 停止条件 |
|---|---|---|---|
| R0 显式预算 | 设时间上限与节点上限 | Z3 `timeout`+`random_seed`；CP-SAT `max_time_in_seconds`；HiGHS 限时并读 gap | 预算内解出 → 交付并标声明类型 |
| R1 分解 | 按连通分量/独立子问题拆分 | 拆分分配族或时间窗；独立子问题逐个求解后组合见证并双编码校验 | 分解后每块预算内可解 |
| R2 强化编码 | 全局约束、冗余约束、对称破缺、布尔↔整数通道化 | 任务可交换时加 `x1 ≤ x2` 等对称破缺；补冗余推论约束 | 强化后在预算内前进或界显著收紧 |
| R3 换引擎 | 按第 1 节矩阵转向 | Z3 ↔ CP-SAT ↔ HiGHS ↔ Clingo 之间按结构特征转向，保留原模型与见证对照 | 新引擎在同预算内给出结论或更紧的界 |
| R4 CEGAR 抽象 | 解抽象模型，反例具象检查，只加被违反的约束，迭代 | 抽象不可靠时逐步精化；抽象反例不可具象化则是抽象问题，不包装成结论 | 具象反例被消除或证明抽象已足够 |

超时输出必须包含：已耗预算、上限、最佳已知界/现任解、停在哪一级、下一级建议。
`UNKNOWN` 是合法结果，要如实报告，不用手工推理掩盖，也不得把超时 incumbent 写成已优化结论。

## 5. 错误工具反模式表（12 条）

| 陷阱 | 症状 | 正确路由 |
|---|---|---|
| 用 Z3 `Optimize` 做轮班/排程 | 超时，或 30 秒跑出 40% 间隙结果却宣称最优 | CP-SAT + `AddNoOverlap/AddCumulative`；同时报告界，不要只报现任解 |
| 全程浮点（`0.1+0.2`、实数 `==`） | 静默错误 SAT/UNSAT，容差彩票 | 整数最小单位（金额）或 `Rational`/LCM 缩放；恒等式用 SymPy 精确 |
| 手写贪心并称「最优」 | 看似合理计划，无任何界 | 求解器 + 对偶界或穷举论证；启发式必须如此标注 |
| 把 ASP 优化塞进 Z3 | 默认规则译成物质蕴含，例外失效 | Clingo `not`、选言规则 `{…}`、弱约束；Z3 做不了稳定模型语义 |
| 单次随机蒙特卡洛无置信区间 | 「约 31%」无误差棒 | 固定种子 MC + 能精确枚举则精确枚举；一律报告 CI 和样本量 n |
| 纸面纳什 | 均衡靠直觉断言、无人验证 | LP/支撑枚举 + 独立的无盈利偏离校验（`ra game`） |
| 相关冒充因果、忽略后门 | 混杂效应被写成因果结论 | 画 DAG，跑后门/d-分离检查（`ra causal`），识别不出报不可识别 |
| 有界搜索冒充无界证明 | `k≤5` 就宣称「已证明安全」 | 显式写界 k；升级到不变量/归纳或标 `BOUNDED` |
| 单见证宣称唯一/最优 | 漏掉并列最优与平局 | 唯一性探针 + 多样化采样 + 敏感性（`ra enrich`） |
| UNSAT 只说「不可能」 | 结论不可行动、无路径 | 追踪假设 → MUS + 按成本排序 MCS（`ra diagnose`） |
| 强行让凸求解器吃析取问题 | 求解器报错后随机打补丁 | 析取/逻辑副条件 → CP-SAT/Z3；凸部分仅在确实凸时用 CVXPY |
| 跳过隐含约束（非负、整性、守恒） | 物理上不可能的「解」 | 求解前假设清单门（见 `modeling-and-validation.md`）；双编码见证校验兜底 |

## 6. 何时转向外部工具（route-out）

本 Skill 的本地 8 个引擎族通过 `uv` 一个环境运行，不依赖系统安装。以下情形超出
本地引擎的能力边界，必须明说转向，不得用本地结果冒充已证明：

| 需求 | 转向工具 | 转向条件 |
|---|---|---|
| 对任意对象成立的无界数学证明 | Lean / Rocq / Isabelle / Dafny | 结论需覆盖超出有限实例范围的任意输入，并有可核查的证明对象 |
| 无界或公平性敏感的并发性质 | TLA+ / TLC / NuXmv / SPIN | 活性、公平调度或无界状态空间使 BMC/显式探索不足以支撑声明 |
| 概率模型检验（随机可达性、策略合成） | PRISM / Storm | 需要对策略空间做概率模型检验而非单点分布枚举 |
| 超大规模 LP/MILP 或特殊结构优化 | 专业求解器（商业或专用） | 本地 HiGHS/CP-SAT 在预算与阶梯升级后仍无紧界（R4 之后） |

转向时报告：为何本地引擎不足以支撑声明、目标工具提供何种额外表达或证据、
在转向之前本地已得到什么（若有界声明须标清界）。在工具实际运行前，
结论的 `claim_type` 不得超过本地引擎实际达到的强度（见 `output-and-audit.md`）。

## 7. 引擎速查：入口与显著参数

| 引擎 | 模型入口 | 关键参数 | 结果边界 |
|---|---|---|---|
| Z3 | `z3.Solver()` / `z3.Optimize()` | `set(timeout=ms)`、`random_seed`、`set(logic=...)`；打印 `z3.get_version_string()` | `sat/unsat/unknown` 三分；超时与理论能力决定覆盖 |
| CP-SAT | `cp_model.CpModel()`、`CpSolver()` | `parameters.max_time_in_seconds`、`num_search_workers=8` | `OPTIMAL/FEASIBLE/INFEASIBLE/MODEL_INVALID`；报告对偶界与间隙 |
| HiGHS (SciPy) | `scipy.optimize.milp/linprog` | `integrality` 向量、`Bounds`、`LinearConstraint`、`options.time_limit` | 最优证书 = 界与现任解一致；间隙必须同报 |
| Clingo | `clingo.Control()` | `add`/`program`、弱约束权重、`--opt-mode` | 稳定模型集合；默认/例外语义正确，优化看弱约束 |
| SymPy | 精确符号与 `Rational`（禁止浮点证明） | 符号假设 `real=True`、`positive=True`、分母 ≠ 0 | 精确等式已证明；浮点只能作见证 |
| NetworkX | 图算法函数 | 权重/容量参数；算法本身精确 | 多项式精确解；NP 难问题不在其列 |
| `ra_lib.explorer` | `TransitionSystem(name=..., initial_states=..., transitions=..., invariants=..., is_terminal=..., state_key=..., goal=...)` | `max_depth`、`max_states` | 最短反例轨迹、死锁集；触顶须标 `BOUNDED`。状态必须可哈希（或传入 `state_key` 把状态映射为可哈希键） |
| `ra_lib.prob/game/causal` | 见 `engine-playbooks.md` 的 API 表 | 固定种子、CI、支持集规模上限 | 精确枚举/LP 结论；不可识别必须明说，不给点估计 |

具体代码模式与注意事项见 `engine-playbooks.md`；验证流程见 `modeling-and-validation.md`。
