# 引擎模式册：八引擎 × 八原语的可运行模式

本文件取代旧版 `z3_patterns.md`。保留其全部有效模式，并补齐：显式超时、
`random_seed`、版本打印（`z3.get_version_string()`）、约束诊断入口，
以及另外七个引擎的模式。所有模式都可直接复制运行，替换变量、约束和目标即可，
模式本身不绑定业务领域。离散金额优先使用整数最小单位（分），避免浮点。

通用约定：每个求解器必须设置超时；每次运行打印引擎版本；`sat/unsat/unknown`
三分必须区分，超时返回的 `unknown` 不是无解。模型只显示与查询相关的字段。
运行环境用附带的 `uv` 项目：`uv run --project <skill_dir>/scripts ra ...`，
或在该环境下直接运行本文件给出的 Python。`ra_lib` 的四个模块
（`prob`、`game`、`causal`、`explorer`）给出行文末尾的精确 API 表。

建模阶段（变量表、隐含项登记、回译、双编码、量词结构）见 `modeling-and-validation.md`；
选引擎的判别程序见 `routing-and-engines.md`；声明类型与证书见 `output-and-audit.md`。

## 1. Z3（SMT）

依赖：`z3-solver`，导入名 `z3`。所有求解器都设超时并打印版本：

```python
import z3
print("z3", z3.get_version_string())
solver = z3.Solver()
solver.set(timeout=30_000, random_seed=42)  # timeout 单位毫秒, 随机种子固定可复现
```

### 1.1 SAT：找一个见证

```python
from z3 import Ints, Solver, sat, unknown

x, y = Ints("x y")
constraints = [x >= 0, y >= 0, x + y == 10]
query = x > y

solver = Solver()
solver.set(timeout=30_000, random_seed=42)
solver.add(*constraints, query)
status = solver.check()
if status == sat:
    model = solver.model()
    print("SAT", {str(v): model.eval(v, model_completion=True) for v in (x, y)})
elif status == unknown:
    print("UNKNOWN", solver.reason_unknown())
else:
    print("UNSAT")
```

### 1.2 VERIFY：先查前提可行，再找反例

前提不可行时，`C ∧ ¬I` 的结论没有意义（真空成立）。标准顺序：

```python
from z3 import Int, Not, Solver, sat, unknown, unsat

x = Int("x")
base = [x >= 0, x <= 10]
invariant = x < 11

solver = Solver()
solver.set(timeout=30_000, random_seed=42)
solver.add(*base)
base_status = solver.check()
if base_status == unsat:
    print("INFEASIBLE_PREMISES")
elif base_status == unknown:
    print("UNKNOWN", solver.reason_unknown())
else:
    solver.add(Not(invariant))
    status = solver.check()
    if status == sat:
        print("COUNTEREXAMPLE", solver.model().eval(x))
    elif status == unknown:
        print("UNKNOWN", solver.reason_unknown())
    else:
        print("VALID")
```

### 1.3 OPT：界可达性复核（BOUND_NOT_ATTAINED）

`Optimize` 给出的界可能不可达（严格界尤其如此），必须钉住界值再解一次复核：

```python
from z3 import Int, Optimize, Solver, sat, unsat

x = Int("x")
constraints = [x >= 0, x <= 10]
optimizer = Optimize()
optimizer.set(timeout=60_000, random_seed=42)
optimizer.add(*constraints)
objective = optimizer.maximize(x)
status = optimizer.check()

if status == unsat:
    print("UNSAT")
elif status == sat:
    lower, upper = objective.lower(), objective.upper()
    if not lower.eq(upper):
        print("INCONCLUSIVE", lower, upper)
    else:
        bound = upper
        witness = Solver()
        witness.set(timeout=30_000, random_seed=42)
        witness.add(*constraints, x == bound)
        witness_status = witness.check()
        if witness_status == sat:
            print("OPTIMAL", bound, witness.model().eval(x))
        elif witness_status == unsat:
            print("BOUND_NOT_ATTAINED", bound)
        else:
            print("UNKNOWN", witness.reason_unknown())
else:
    print("UNKNOWN", optimizer.reason_unknown())
```

### 1.4 CORE：冲突核提取，然后缩减为 MUS

`unsat_core()` 返回的是冲突子集，不是自动最小核。需要称为不可再缩的 MUS 时，
逐项移除并复验（删除法缩减，即 `ra diagnose` 的核心步骤）：

```python
from z3 import Bool, Int, Solver, sat, unknown

x = Int("x")
rules = {"a_lo": x >= 5, "a_hi": x <= 2, "a_dom": x >= 0}

def is_unsat(subset):
    s = Solver()
    s.set(unsat_core=True, timeout=30_000, random_seed=42)
    labels = {}
    for rid in subset:
        t = Bool(f"track_{rid}")
        labels[t] = rid
        s.assert_and_track(rules[rid], t)
    st = s.check()
    if st == unknown:
        print("UNKNOWN", s.reason_unknown())
    return st, s, labels

status, solver, labels = is_unsat(list(rules))
if status == sat:
    print("SAT")
else:
    core = [labels[t] for t in solver.unsat_core()]
    print("UNSAT core:", core)
    # Deletion-based MUS minimisation: drop a rule if the rest stays UNSAT.
    mus = list(core)
    for rid in list(mus):
        trial = [r for r in mus if r != rid]
        st2, _, _ = is_unsat(trial)
        if st2 != sat and st2 != unknown:
            mus = trial
    print("MUS:", mus)
```

需要最少修改（MCS）时，明确允许修改的规则与成本，再用优化问题求解；
或直接用 `ra_lib` 的诊断入口（`ra diagnose`）。两者不是同一个问题：MUS 解释「为什么无解」，
MCS 解释「改哪几条最便宜」。

### 1.5 BMC：有界展开状态转移

多字段状态需要明确每个动作更新与保持不变的字段（frame conditions）。
注意 `unknown` 的判定用公开比较 `status == unknown`，不要用内部字段。

```python
from z3 import Int, Solver, sat, unknown

def find_target(max_steps, init, transition, target):
    states = [Int(f"state_{i}") for i in range(max_steps + 1)]
    solver = Solver()
    solver.set(timeout=30_000, random_seed=42)
    solver.add(init(states[0]))
    for step, current in enumerate(states):
        if step:
            solver.add(transition(states[step - 1], current))
        solver.push()
        solver.add(target(current))
        status = solver.check()
        if status == sat:
            model = solver.model()
            trace = [model.eval(s, model_completion=True) for s in states[:step + 1]]
            return "SAT", step, trace
        if status == unknown:
            return "UNKNOWN", step, solver.reason_unknown()
        solver.pop()
    return "UNSAT_THROUGH_BOUND", max_steps

def init(state):
    return state == 0

def transition(current, following):
    return following == current + 1

def target(state):
    return state == 3

print(find_target(2, init, transition, target))
print(find_target(3, init, transition, target))
```

`UNSAT_THROUGH_BOUND` 只表示从给定初始状态到给定步数没有找到目标，声明类型是 `BOUNDED`。
长期性质、活性、公平性和并发调度交给专门的时序后端（`ra_lib.explorer` 或外部工具）。
界递增策略：`k = 1, 2, 4, 8, ...`，每一次都带超时与种子。

### 1.6 SCENARIO：ex-post（∀∃）与 ex-ante（∃∀）

策略结构见 `modeling-and-validation.md` 第 4 节。有限场景下两种结构的差别是：
前者的计划变量在场景内，后者的计划变量在场景外、被所有场景共享。

```python
from z3 import Int, Solver, sat, unknown

x = Int("x")          # 计划变量: 预算分配
base = [x >= 0, x <= 100]
scenarios = [  # (name, extra constraints on x)
    ("low_demand",  [x >= 60]),
    ("high_demand", [x >= 80]),
]

def solve_with(extra):
    s = Solver()
    s.set(timeout=30_000, random_seed=42)
    s.add(*base, *extra)
    st = s.check()
    if st == sat:
        return st, s.model().eval(x)
    return st, s.reason_unknown() if st == unknown else None

# ex-post/adaptive: each scenario may choose its own plan (forall exists)
for name, extra in scenarios:
    st, val = solve_with(extra)
    print(f"ex-post {name}: {st} plan={val}")

# ex-ante/robust: one fixed plan must satisfy every scenario (exists forall)
robust = Solver()
robust.set(timeout=30_000, random_seed=42)
robust.add(*base)
for _, extra in scenarios:
    robust.add(*extra)
st = robust.check()
print("ex-ante robust:", st,
      robust.model().eval(x) if st == sat else
      robust.reason_unknown() if st == unknown else "no single plan")
```

可观察策略（observable-only）把策略编码为 `Obs → action` 映射：只允许策略层访问
可观察变量，未观测变量禁止出现在决策函数里。

## 2. OR-Tools CP-SAT

依赖：`ortools`。区间、资源、all-different 与回路用原生全局约束，
不要展开成 O(n²) 对析取（见 `routing-and-engines.md` 第 3 节）。
始终设置 `max_time_in_seconds` 与并行 worker 数，解出后报告对偶界与间隙。

```python
from ortools.sat.python import cp_model

model = cp_model.CpModel()
# min/max domain horizon per job; sizes fixed
starts = {}
ends = {}
intervals = {}
for j, (es, dur) in enumerate([(0, 5), (2, 3), (5, 4)]):
    start = model.NewIntVar(es, 20, f"start_{j}")
    end = model.NewIntVar(es + dur, 30, f"end_{j}")
    interval = model.NewIntervalVar(start, dur, end, f"interval_{j}")
    starts[j], ends[j], intervals[j] = start, end, interval

model.AddNoOverlap(list(intervals.values()))

model.AddCumulative(
    [intervals[j] for j in intervals],
    demands=[1 for _ in intervals],
    capacity=2,
)

model.AddAllDifferent(list(starts.values()))

makespan = model.NewIntVar(0, 30, "makespan")
model.AddMaxEquality(makespan, list(ends.values()))
model.Minimize(makespan)  # minimise makespan

solver = cp_model.CpSolver()
solver.parameters.max_time_in_seconds = 30.0
solver.parameters.num_search_workers = 8
status = solver.Solve(model)

if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
    print("status:", solver.StatusName(status))
    print("makespan:", solver.Value(makespan),
          " bound:", solver.BestObjectiveBound(),
          " gap:", solver.ObjectiveValue() - solver.BestObjectiveBound())
    print("starts:", [solver.Value(starts[j]) for j in sorted(starts)])
else:
    print("no solution:", solver.StatusName(status))
```

对称破缺：可交换的任务/智能体加排序约束（如 `start_0 <= start_1`），避免对称搜索爆炸。
`AddCircuit` 用于回路/巡回结构（送货顺序、TSP 型问题）；`MODEL_INVALID` 说明建模有误，
不要当作 INFEASIBLE 报告。网格搜索与回路分解见主文件与路由文件中的引擎选择说明。

## 3. SciPy HiGHS（MILP 与 LP）

依赖：`scipy`（HiGHS 内置）。`milp(c, integrality, bounds, constraints)`：
`integrality` 向量逐变量标 0/1（连续/整数），`LinearConstraint` 表达约束。
最优证书 = 现任解与界一致；有间隙时必须同报，不要只报 incumbent。

```python
import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

# minimise c^T x  s.t.  A_ub x <= b_ub,  ubounds
c = np.array([-3.0, -2.0])          # maximise 3x + 2y
A_ub = np.array([[1.0, 1.0], [2.0, 1.0]])
constraints = LinearConstraint(A_ub, lb=-np.inf, ub=np.array([6.0, 8.0]))
integrality = np.array([1, 1])      # both integer
bounds = Bounds(lb=[0.0, 0.0], ub=[np.inf, np.inf])

res = milp(c=c, integrality=integrality, bounds=bounds,
           constraints=constraints,
           options={"time_limit": 30.0, "disp": False})

print("status:", res.status, res.message)
print("x:", res.x, " objective:", res.fun)
if res.mip_gap is not None:
    print("mip_gap:", res.mip_gap, " mip_dual_bound:", res.mip_dual_bound)

# continuous relaxation / pure LP: linprog(method="highs")
from scipy.optimize import linprog
lp = linprog(c, A_ub=A_ub, b_ub=[6.0, 8.0], bounds=[(0, None), (0, None)],
             method="highs")
print("LP:", lp.success, lp.x, lp.fun)
```

## 4. Clingo（ASP）：默认、例外与覆盖

依赖：`clingo`。范式：规则头 `permit` 默认成立（闭世界下的派生），
除非存在 `denied`；`emergency` 例外覆盖 `denied`。用 `not` 表达默认，
用弱约束 `#minimize` 表达偏好与成本。默认规则译成物质蕴含是经典误译，必须用稳定模型语义。

```python
import clingo

program = """
person(alice). person(bob). person(eve).
denied(bob).
emergency(eve).

permit(P) :- person(P), not denied(P).
permit(P) :- emergency(P).
denied(P) :- emergency(P), not permit(P).   % 紧急自洽示例: emergency 本身允许
hold(P) :- permit(P).
blocked(P) :- denied(P), not emergency(P).

cost(1) :- hold(alice).
#minimize { 1@1, P : hold(P) }.
#show hold/1.
#show blocked/1.
"""

ctl = clingo.Control([])
ctl.add("base", [], program)
ctl.ground([("base", [])])

models = []
with ctl.solve(yield_=True) as handle:
    for model in handle:
        models.append(model)
        print("atoms:", model.symbols(shown=True))
        print("cost:", model.cost)
```

输出为稳定模型集合。ASP 的结论边界：默认/例外语义正确，但算术优化规模大时
先由 Clingo 落地规则，再交 CP-SAT 优化（见路由文件决胜规则）。

## 5. SymPy：精确恒等式与反例

依赖：`sympy`。一切恒等式用 `Rational` 与带假设的符号精确推导；
浮点容差只能作见证，不能作证明。分母非零、符号正负等假设必须写明。

```python
import sympy as sp

x = sp.symbols("x", real=True)
y = sp.symbols("y", positive=True)

# exact identity: simplify to 0 proves it for all admissible x
expr = (x + y) ** 2 - (x ** 2 + 2 * x * y + y ** 2)
print("identity:", sp.simplify(expr) == 0)

# exact rational arithmetic instead of float
a = sp.Rational(1, 3) + sp.Rational(1, 6)
print("rational:", a, float(a))

# counterexample search: solve expr == 0 exactly, check side conditions
sol = sp.solve(sp.Eq((x - 1) * (x + 2), 0), x)
print("roots:", sol)

# recurrence closed form skeleton (replace with your recurrence)
n = sp.symbols("n", integer=True, nonnegative=True)
# fib closed form check at a point must stay exact:
fib = lambda k: sp.fibonacci(k)
print("fib(10) exact:", fib(10))
```

`nsimplify` 或浮点采样判定真假是反模式：采样通过只证明「这些点成立」。
需要数值结果时明说仅数值，并标 `claim_type` 为有界/数值性质。

## 6. NetworkX：图、流与匹配

依赖：`networkx`。多项式算法直接调用，不要用通用求解器重写已知算法。
NP 难变体（TSP、图染色、Steiner）不在其列，转向 CP-SAT。

```python
import networkx as nx

G = nx.DiGraph()
G.add_weighted_edges_from([("A", "B", 4), ("B", "C", 1), ("A", "C", 5)])

path, length = nx.shortest_path(G, "A", "C", weight="weight"), None
print("shortest_path:", path, nx.shortest_path_length(G, "A", "C", weight="weight"))

# max flow / min cost flow
F = nx.DiGraph()
F.add_edge("s", "a", capacity=3)
F.add_edge("s", "b", capacity=2)
F.add_edge("a", "t", capacity=2)
F.add_edge("b", "t", capacity=3)
print("max_flow:", nx.maximum_flow_value(F, "s", "t"))

# bipartite matching (Hungarian)
left = ["w1", "w2"]
right = ["j1", "j2"]
cost = {("w1", "j1"): 1, ("w1", "j2"): 4, ("w2", "j1"): 3, ("w2", "j2"): 2}
B = nx.Graph()
B.add_nodes_from(left, bipartite=0)
B.add_nodes_from(right, bipartite=1)
for (u, v), w in cost.items():
    B.add_edge(u, v, weight=w)
print("matching:", nx.bipartite.minimum_weight_full_matching(B, top_nodes=left))

# DAG critical path
D = nx.DiGraph()
D.add_weighted_edges_from([("design", "build", 3), ("build", "test", 2)])
print("dag longest:", nx.dag_longest_path(D))
```

## 7. 显式状态探索器（`ra_lib.explorer`）

用途：状态转移、并发协议、工作流的死锁与不变式检查。给定转移系统后做 BFS，
给出最短反例轨迹；队列排空且未触顶时才是完整证明，否则标 `BOUNDED`。
见证由独立重演（replay）决定是否通过。

```python
from ra_lib.explorer import TransitionSystem, explore_system

def build_two_process_mutex():
    # state = (pc1, pc2, lock)  pc in {"away", "want", "in"}
    def transitions(state):
        pc1, pc2, lock = state
        out = []
        if pc1 == "away":
            out.append(("p1_want", ("want", pc2, lock)))
        if pc1 == "want" and lock == 0:
            out.append(("p1_in", ("in", pc2, 1)))
        if pc1 == "in":
            out.append(("p1_out", ("away", pc2, 0)))
        if pc2 == "away":
            out.append(("p2_want", (pc1, "want", lock)))
        if pc2 == "want" and lock == 0:
            out.append(("p2_in", (pc1, "in", 1)))
        if pc2 == "in":
            out.append(("p2_out", (pc1, "away", 0)))
        return out

    def not_both_in(state):
        pc1, pc2, _ = state
        return not (pc1 == "in" and pc2 == "in")

    return TransitionSystem(
        name="two_process_mutex",
        initial_states=lambda: [("away", "away", 0)],
        transitions=transitions,
        invariants={"not_both_in": not_both_in},
        is_terminal=lambda s: s == ("away", "away", 0),
    )

cert = explore_system(build_two_process_mutex(), max_depth=20, max_states=100_000)
print(cert["primitive"], cert["verdict"], cert["claim_type"])
print(cert["summary"])
if cert["witness"]:
    print("trace:", cert["witness"])
```

`TransitionSystem` 是 dataclass，构造参数（以实现为准）：`name`、
`initial_states`（无参回调，返回初始状态列表）、
`transitions(state) -> [(action, next_state)]`、`invariants`（`{名: 谓词}`）、
`is_terminal`、`state_key`、`goal`。状态必须可哈希；不可哈希的状态须传入
`state_key` 把状态映射为可哈希键。`explore_system` 的关键参数：`max_depth`、
`max_states`。完整（队列排空且未触顶）时 `claim_type = UNBOUNDED_PROOF`；
触顶时 `BOUNDED` 并注明原因，禁止把有界检查写成无界证明。
CLI 入口：`uv run --project <skill_dir>/scripts ra explore <system.py> --max-depth <K> [--max-states <N>]`。

## 8. 精确贝叶斯 / EVPI / MDP（`ra_lib.prob`）

用途：离散贝叶斯更新、期望价值与 EVPI 决策分析、MDP 值迭代、蒙特卡洛置信区间。
概率必须由给定数据或分布假设产生；没有假设时不输出概率数字。参数点值需敏感性扫荡。

```python
from ra_lib.prob import (
    bayes_posterior,
    decision_analysis,
    mdp_value_iteration,
    monte_carlo_ci,
)

# Bayes: prior/likelihood are plain dicts over the same hypotheses.
# res["posterior"] is float per hypothesis; res["posterior_exact"] is the
# same posterior as exact "num/den" strings. Both sit at the top level
# (merged in from the certificate's extra fields).
res = bayes_posterior(
    prior={"disease": 0.01, "healthy": 0.99},
    likelihood={"disease": 0.95, "healthy": 0.05},
)
print(res["posterior"], res["posterior_exact"], res["map_hypothesis"], res["evidence"])

# Decision analysis: expected values, EVPI, and (if signals given) EVSI.
dec = decision_analysis(
    priors={"rain": 0.4, "sun": 0.6},
    payoffs={"carry": {"rain": 10, "sun": 0}, "leave": {"rain": 0, "sun": 5}},
)
print(dec["optimal_action"], dec["expected_values"], dec["evpi"])

# MDP value iteration: transitions keyed by (state, action) -> [(next, prob)],
# rewards keyed by (state, action, next) or (state, action).
mdp = mdp_value_iteration(
    states=["s0", "s1"],
    actions=["a", "b"],
    transitions={
        ("s0", "a"): [("s0", 0.8), ("s1", 0.2)],
        ("s0", "b"): [("s1", 1.0)],
        ("s1", "a"): [("s1", 1.0)],
        ("s1", "b"): [("s0", 1.0)],
    },
    rewards={("s0", "a"): 1.0, ("s1", "a"): 2.0},
    gamma=0.95,
)
print(mdp["policy"], mdp["values"], mdp["bellman_residual"])

# Monte Carlo CI: fixed seed, bootstrap (or Wilson for binary outcomes).
mc = monte_carlo_ci([1, 0, 1, 1, 0, 1], is_binary=True, seed=42)
print(mc["ci_low"], mc["ci_high"], mc["p_hat"])
```

API 表（`ra_lib.prob`，以实现为准）：

| 函数 | 参数 | 返回关键字段 |
|---|---|---|
| `bayes_posterior(prior, likelihood)` | 两字典键一致 | `posterior`（浮点后验）、`posterior_exact`（`num/den` 精确字符串）、`evidence`、`evidence_exact`、`map_hypothesis`、`bayes_factors_vs_map`、`prior_sensitivity`、`map_flip_threshold`；`witness` 为 `{posterior, evidence}` |
| `decision_analysis(priors, payoffs, signal_likelihoods=None)` | 先验与收益字典；信号似然可选 | `expected_values`、`optimal_action`、`evpi`、可选 `evsi` 与决策阈值 |
| `mdp_value_iteration(states, actions, transitions, rewards, gamma=0.95, tol=1e-9, max_iter=10000)` | 转移概率行和须为 1 | `policy`、`values`、`converged`、`bellman_residual`、间隙界 |
| `monte_carlo_ci(samples, confidence=0.95, seed=42, is_binary=False, n_boot=2000)` | 样本序列 | `ci_low`、`ci_high`、`method`（bootstrap 或 Wilson）、样本量 |

CLI 入口：`uv run --project <skill_dir>/scripts ra bayes <input>`

## 9. 博弈论（`ra_lib.game`）

用途：零和（LP 极小极大）、一般和（支撑枚举）、纳什验证、迭代严格占优。
结论必须独立验证「无盈利偏离」，禁止用最佳响应 prose 冒充计算。
一般和支撑枚举只做到 ≤4×4；超过 4×4 时如实报告未计算精确均衡。

```python
from ra_lib.game import (
    solve_zero_sum,
    solve_general_sum,
    verify_nash,
    iterated_strict_dominance,
)

A = [[3, 0], [0, 2]]   # row payoffs
B = [[2, 0], [0, 3]]   # col payoffs

zs = solve_zero_sum(A)  # zero-sum: B = -A by convention inside the call
print(zs["value"], zs["row_strategy"], zs["col_strategy"], zs["verified"])

gs = solve_general_sum(A, B)
# solve_general_sum has no "is_nash" key; equilibria live in "equilibria",
# with "pure_equilibria_count" / "mixed_equilibria_count" summaries and
# "exhaustive" / "all_verified" flags. For a single candidate pair use
# verify_nash (next line), whose result does carry "is_nash".
print(gs["equilibria"], gs["pure_equilibria_count"], gs["mixed_equilibria_count"])

chk = verify_nash(A, B, row_mix=[0.4, 0.6], col_mix=[0.6, 0.4])
print(chk["is_nash"], chk["profitable_deviations"])

dom = iterated_strict_dominance(A, B)
print(dom["surviving_rows"], dom["surviving_cols"], dom["elimination_log"])
```

API 表（`ra_lib.game`）：

| 函数 | 参数 | 返回关键字段 |
|---|---|---|
| `solve_zero_sum(payoff_matrix)` | 行玩家收益矩阵，列玩家取负 | `value`、`row_strategy`、`col_strategy`、`duality_gap`、`verified` |
| `solve_general_sum(payoff_a, payoff_b, tol=1e-8)` | 双矩阵；只有 ≤4×4 做支撑枚举，超过 4×4 诚实拒绝枚举 | `equilibria`、`pure_equilibria`、`pure_equilibria_count`、`mixed_equilibria_count`、`exhaustive`、`all_verified`；超限时 `exhaustive=False`、`equilibria=[]`，只给 `pure_equilibria` 与 `dominance`（迭代严格占优），声明降为 `FEASIBLE_ONLY`/`BOUNDED` |
| `verify_nash(payoff_a, payoff_b, row_mix, col_mix, tol=1e-7)` | 混合策略须在单纯形上 | `is_nash`、`row_max_deviation`、`col_max_deviation`、`profitable_deviations` |
| `iterated_strict_dominance(payoff_a, payoff_b)` | 双矩阵 | `surviving_rows`、`surviving_cols`、`elimination_log`（仅纯策略严格占优） |

CLI 入口：`uv run --project <skill_dir>/scripts ra game <input>`

## 10. 因果与反事实（`ra_lib.causal`）

用途：后门可识别性（干预图手术 + d-分离检查）、结构因果模型反事实评估。
识别不出就报告不可识别，不做相关回归冒充效应，也不给点估计。

```python
from ra_lib.causal import analyze_backdoor, evaluate_scm_counterfactual

# edges: [(parent, child), ...]; unobserved nodes cannot be conditioned on.
res = analyze_backdoor(
    edges=[("X", "Y"), ("U", "X"), ("U", "Y")],
    treatment="X",
    outcome="Y",
    unobserved=["U"],
)
print(res["identifiable"], res.get("minimal_adjustment_sets"))

# SCM counterfactual: equations map var -> f(parents dict), topo order given.
scm = evaluate_scm_counterfactual(
    equations={"X": lambda p: p["U"], "Y": lambda p: 2 * p["X"] + p["U"]},
    topo_order=["U", "X", "Y"],
    exogenous={"U": 1.0},
    intervention={"X": 5.0},
    query_var="Y",
)
print(scm["factual"], scm["counterfactual"], scm["effect"])
```

API 表（`ra_lib.causal`）：

| 函数 | 参数 | 返回关键字段 |
|---|---|---|
| `analyze_backdoor(edges, treatment, outcome, unobserved=None)` | DAG 边列表；非 DAG 拒绝分析 | `identifiable`、`minimal_adjustment_sets`、`backdoor_paths`、`unblocked_backdoor_paths`；不可识别时 `verdict = NOT_IDENTIFIABLE` |
| `evaluate_scm_counterfactual(equations, topo_order, exogenous, intervention, query_var)` | 结构方程与拓扑序、外生值、干预字典、查询变量 | `factual`、`counterfactual`、`effect`、两条完整赋值轨迹 |

CLI 入口：`uv run --project <skill_dir>/scripts ra causal <input>`

## 11. 八原语到引擎的速查

| 原语 | 典型引擎 | 本册位置 |
|---|---|---|
| `SAT` | Z3、CP-SAT、Clingo、求解器装配 | 1.1、2、4 |
| `VERIFY` | Z3（前提先行）、`ra_lib.explorer` 不变量 | 1.2、7 |
| `OPT` | Z3 Optimize（复核界）、CP-SAT、HiGHS | 1.3、2、3 |
| `CORE` | Z3 追踪假设 + 删除法 MUS、MCS 优化 | 1.4 与 `ra diagnose` |
| `SCENARIO` | Z3 全称/存在编码、逐场景循环 | 1.6 |
| `TEMPORAL` | `ra_lib.explorer`、Z3 BMC | 7、1.5 |
| `PROB` | `ra_lib.prob` 精确枚举与 MDP | 8 |
| `PROVE` | SymPy 精确推导、Z3 无界理论、`ra_lib.explorer` 完整探索 | 5、1、7 |

## 12. 模式册通用纪律

- 超时必设：Z3 `timeout`（毫秒）、CP-SAT `max_time_in_seconds`、HiGHS `time_limit`；
  模式册中的数值是起点，按问题规模调整并记录在审计证书中。
- 随机必定种子：Z3 `random_seed`、蒙特卡洛 `seed`、CP-SAT worker 种子。
- 版本必打印：`z3.get_version_string()` 以及审计证书中的 `engine_version`。
- 见证必双编码：普通 Python `check_witness()` 在求解器外重演每条规则（见 `modeling-and-validation.md`）。
- 诊断走 `ra diagnose`：MUS/MCS 不要手写一次性的临时脚本凑数后即弃，应让诊断可复跑。
- `UNKNOWN` 是合法结果：报告预算、最佳界与剩余阶梯，不把超时 incumbent 写成已优化结论。
