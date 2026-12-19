# 多智能体代码审查系统

## 1. 问题

代码审查 Agent 能指出问题，但**无法验证结论**。模型说"这个函数除零"，你只能选择信或不信——没有执行环境，没有真实异常，没有可复现的证据。

这个项目把三块能力串成一条线来解决它：

```
Agent 审查  →  后端调度  →  隔离执行
（找出可疑）   （排队并发）   （真跑一遍）
```

审查者提出的每条结论，都能落到隔离沙箱里执行验证，用真实的 `ZeroDivisionError`、真实的返回值来判断对错。

## 2. 思路

```
POST /review
   ↓
tasks 表（PostgreSQL）        ← 任务持久化，进程重启不丢
   ↓  FOR UPDATE SKIP LOCKED
worker 循环                   ← 多 worker 并发领取，同一任务不会被同时领取（至少一次语义）
   ↓
reviewer → verifier → summarizer   ← 三 Agent 协作 + 工具调用
   ↓                    ↑
   ↓ run_tests          └ 真实异常回灌，verifier 据此复核
   ↓
宿主机沙箱服务（root, unix socket）
   ↓
namespace + pivot_root + cgroup v2 + seccomp + capset
```

关键取舍：**沙箱不能让业务进程带着 root 跑，业务进程也不能自己建沙箱**。所以沙箱被拆成一个只做执行的常驻服务，以 root 运行、只暴露一个 unix socket；worker 在容器里通过只读挂载的 socket 调用它。权限域和执行域彻底分开。

## 3. 方案

### 3.1 Agent 审查

| 角色 | 职责 | 工具 |
|---|---|---|
| reviewer | 找问题，输出结构化 issues | read_file / grep / run_linter / run_typecheck / run_tests |
| verifier | 逐条核实，confirmed / rejected | 同上 |
| summarizer | 汇总已确认问题成报告 | 无 |

- 主模型 `qwen3.8-flash`（百炼），失败降级 `qwen-plus`；同模型先重试 3 次再降级，避免一次抖动导致数据不可归因
- verifier 全部否决时打回 reviewer 重审，最多 2 轮
- 未覆盖的条目默认保留为 confirmed（宁可多报，不静默丢弃）
- 规范注入从检索改为**全量**：16 条规范共 7236 字符（约 2412 tokens），检索 top-3 只给 1200 字符却实测漏掉 `case_02` 的 EH-04 规则。检索代码保留在 `src/retrieval.py`，主流程不再调用

### 3.2 后端调度

- `tasks` 表 + `FOR UPDATE SKIP LOCKED`，不用 Redis：跨进程、跨机器都成立，worker 崩溃时连接断开自动释放锁
- **任务语义是至少一次，不是恰好一次**：`SKIP LOCKED` 只保证同一时刻不会被两个 worker 领取；worker 领取后崩溃，任务会被 `reclaim_stale` 放回队列重跑。实测的 `attempts` 全 1 只说明"这批没发生过重复"，不等于结构上排除了重复
- 超时不判死：任务回 `queued` 重试，`attempts >= 3` 才判 `failed`（一次模型抖动不该等于任务丢失）
- 任务硬超时 300s：`litellm` 的 `timeout` 实测不生效（会卡在 socket 读），到点标记失败并退出进程，靠容器重启换干净进程
- 观测与结果都落盘：`events.db` 挂 `/data`，`run_tests` 的工具输出写进 `tasks.result`

### 3.3 隔离执行（C++ 沙箱）

`clone(CLONE_NEWUSER)` → `unshare(PID/MNT/NET/IPC)` → `fork` 出 1 号进程 → `pivot_root` → `mount /proc` → 降权到 nobody → `capset` 清零 → `seccomp-BPF` → exec Python。

| 能力 | 实现 |
|---|---|
| 文件系统 | `pivot_root`，只 bind `/usr` 且 remount 只读；`/tmp` 挂 64M tmpfs；`/work` bind 待执行代码 |
| CPU / 内存 / 进程数 | cgroup v2 的 `cpu.max` / `memory.max` / `pids.max` |
| 系统调用 | seccomp-BPF 黑名单 21 个 + arch 校验 + x32 号段拦截 |
| 单文件大小 | `setrlimit(RLIMIT_FSIZE)` 16MB |
| 超时 | `timerfd` + `cgroup.kill`（进程在独立 pid ns 里，宿主信号打不到） |
| 内存归因 | 读 `memory.events` 的 `oom_kill`，报 `killed_reason: "oom"` |
| 降级可见性 | cgroup 不可用时输出 `sandbox_error` 字段，不静默失效 |

两道独立防线：capability 清零让 `mount`/`ptrace` 这类调用天然 `EPERM`，seccomp 再拦一层——即使黑名单漏一个 syscall，进程也没有权限执行。

## 4. 数据

### 4.1 审查质量（阶段 1，21 用例 / 50 缺陷组 / 57 细粒度答案）

| 指标 | 值 | 口径 |
|---|---|---|
| Agent 召回 | 78.7% | 三轮均值，极差 2.0pp |
| 严格召回 | 53.3% | 类型 + 行号都必须对 |
| 系统总召回 | 80.7% | Agent + ruff 工具补报 |
| 踩陷阱率 | 18.2% | 报出标注为 distractor 的问题 |
| 精确率 | 62.0% | 波动 60–64%，只能给区间 |
| 跨文件用例 | 2/8 | 3 个用例合计，明显的弱项 |

### 4.2 沙箱隔离（11 条攻击用例，全部实跑）

| 用例 | 实测结果 |
|---|---|
| 宿主路径不可见 | `/etc`、`/root`、`/home`、`/var`、`/opt`、`/srv` 均不存在 |
| `/usr` 只读 | `EROFS`（errno 30） |
| 根目录不可写 | `EACCES`（errno 13） |
| 死循环 | `killed_reason: "timeout"`，`exit_code 137`，wall 2001ms |
| 内存超限 | `killed_reason: "oom"`，峰值 267MB |
| fork 炸弹 | 成功 fork 62 个后返回 `EAGAIN` |
| 网络 | 只有 `lo`，连接返回 `ENETUNREACH` |
| PID 隔离 | 自身 pid=1，`/proc` 内只见 1 个进程 |
| 大文件写入 | `EFBIG`（errno 27），落盘停在 16384KB |
| 权限收口 | `CapPrm`/`CapEff` 全 0，`NoNewPrivs=1`，fd 只剩 0/1/2 |
| 异常回归 | `ZeroDivisionError` 正常返回，不崩 |

### 4.3 压测（服务器 2 vCPU / 1.6 GiB / 内核 5.15.0-142）

**沙箱执行器**（`loadtest/sandbox_bench.py`，只压 `POST /run`）

| 负载 | 并发 | QPS | P50 | P95 |
|---|---|---|---|---|
| quick | 1 | 18.2 | 52.1ms | 72.1ms |
| quick | 8 | 19.2 | 418.4ms | 569.5ms |
| cpu | 1 | 10.0 | 99.5ms | 107.6ms |
| cpu | 4 | 14.8 | 264.9ms | 323.2ms |

**完整链路**（`loadtest/load_review.py`，同一文件重复审查）

| 指标 | 1 worker（n=5） | 2 worker（n=6） |
|---|---|---|
| QPS | 0.0060 | 0.0103（1.72×） |
| 服务处理 P50 / max | 176.8s / 189.9s | 176.8s / 250.7s |
| 用户等待 P50 / P95 | 468.7s / 836.3s | 348.7s / 581.1s |
| 成功率 | 5/5 | 6/6 |
| `attempts` | 全 1 | 全 1（另一次 5/5 同样全 1） |

延迟必须分两个口径：`started_at → finished_at` 是服务处理时间，`created_at → finished_at` 是用户实际等待（含排队，单 worker 下约等于队列位置 × 167 秒）。

**这些数字不能推出的结论**：n=5/6 不能当 SLA；只测到 2 个 worker，第 3 个的内存可行性未测（当前宿主 available 536 MB）；沙箱单机吞吐约 19 QPS 的成本结构已定位（解释器启动约 30ms + 沙箱约 18ms，非内核锁）。完整方法与边界见 [docs/benchmark.md](docs/benchmark.md)。

## 5. 快速开始

```bash
# 本地跑审查（macOS 可用，沙箱部分需 Linux）
python -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                     # 填 DASHSCOPE_API_KEY（默认四个角色都用 qwen3.8-flash）

.venv/bin/python -m src.main review eval/cases/case_01.py   # 审查单个文件
.venv/bin/python -m src.main eval                           # 离线评测
.venv/bin/python -m src.replay <session_id>                 # 回放某次审查
.venv/bin/pytest -q                                         # 58 个单测

# 服务器：服务化
cd deploy && docker compose up -d        # api + worker + db
curl -s -XPOST localhost:8000/review -H 'content-type: application/json' \
  -d '{"path":"src/tools.py","session_id":"demo"}'
curl -s localhost:8000/tasks/<返回的 task_id>   # 查结果（queued → running → done）

# 服务器：沙箱（需 root 一次）
cp sandbox/sandbox.service /etc/systemd/system/ && systemctl enable --now sandbox
cd sandbox && bash tests/step6.sh        # 11 条隔离验收
```

## 6. 已知限制

| 限制 | 影响 |
|---|---|
| 沙箱只能挂单文件、调单函数 | 跑不了项目级测试；接 worker 目前只支持"传一段代码" |
| 无 `/dev` 挂载 | 需要 `/dev/null`、`/dev/urandom` 的代码会失败 |
| `/work` 可写且无总量配额 | 单文件限 16MB，但文件个数不限 |
| `peak_mem_kb` 多进程虚高 | 各进程 `VmHWM` 相加，共享页重复计入（fork 用例报 268MB） |
| `reclaim_stale` 不检查 `attempts` | worker 反复崩溃时同一任务会被无限捞回 |
| `cpu.max` 硬编码 0.5 核 | 不能按任务调整 |
| 沙箱吞吐约 19 QPS，不随并发提升 | 单次成本 = 解释器启动约 30ms + 沙箱约 18ms，2 vCPU 下已饱和 |
| 精确率 60–64% 波动 | 只能说区间，不能说点值 |
| 跨文件审查弱（2/8） | 单文件能力强，跨文件关联弱 |
| 模型产出不稳定 | `temperature=0` 下工具调用次数仍在 20–24 波动 |
| 模型会伪造工具名 | 实测出现过 `run_file_exists`，返回「未知工具」后自行改道 |

更细的问题、根因与证据见 [docs/踩坑记录.md](docs/踩坑记录.md)，分阶段计划见 [docs/阶段计划.md](docs/阶段计划.md)。
