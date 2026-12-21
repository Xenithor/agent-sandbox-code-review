# SandboxReview · 多智能体代码审查系统

**Multi-agent code review with execution evidence from a C++ Linux sandbox.**

SandboxReview 是一个面向 Python 代码的多智能体审查项目。它将 Agent 审查、PostgreSQL 任务调度和 C++ Linux 沙箱串联起来，尝试用执行结果辅助核实可复现的问题。

## 工作台预览

![SandboxReview 代码审查工作台](docs/assets/review-dashboard.png)

工作台支持提交服务端文件路径、查看任务状态、审查结果和工具输出。最近任务保存在当前浏览器中；沙箱由 Agent 按需调用，页面不会将所有问题标记为已执行验证。

## 项目重点

- **多智能体审查**：Reviewer 发现问题，Verifier 复核，Summarizer 汇总；支持读取文件、搜索、静态分析和调用沙箱。
- **C++ Linux 沙箱**：使用 namespace、`pivot_root`、cgroup v2、seccomp、`epoll` 和 `timerfd` 隔离并监督 Python 函数执行。
- **持久化任务**：FastAPI 接收请求，PostgreSQL 与 `FOR UPDATE SKIP LOCKED` 协作分发任务，Worker 支持超时重试和过期任务回收。
- **证据与可观测性**：任务结果保存工具输出，事件库记录 Agent 节点、工具调用和部分 token 用量。
- **评测与压测**：包含代码审查用例、标注数据及沙箱、API 和完整任务链路的历史测试记录。

> 当前为研究与工程实践项目。执行验证由模型按需触发，尚不保证每条结论都有执行证据。部署与沙箱的权限边界仍需完善，请勿直接向不可信用户开放。

## 1. 问题

代码审查 Agent 能指出问题，但**无法验证结论**。模型说"这个函数除零"，你只能选择信或不信——没有执行环境，没有真实异常，没有可复现的证据。

这个项目把三块能力串成一条线来解决它：

```
Agent 审查  →  后端调度  →  隔离执行
（找出可疑）   （排队并发）   （真跑一遍）
```

对于能够用单个 Python 函数调用复现的问题，Agent 可以调用隔离沙箱，并将异常或返回值作为复核材料。其他问题仍可能依靠静态分析或模型判断，未经复核的条目目前也可能被标为 confirmed。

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

沙箱被拆成宿主机上的常驻服务，worker 通过 Unix Socket 调用它。当前服务以 root 运行，Socket 权限为 `0666`，调用边界仍需收紧；只读挂载 Socket 所在目录不限制 Socket 连接。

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

- `tasks` 表 + `FOR UPDATE SKIP LOCKED` 领取任务；领取事务提交后行锁释放，执行期间不持锁
- **任务语义是至少一次，不是恰好一次**：`SKIP LOCKED` 防止同一排队任务被并发领取；领取后的任务可能被回收并重新执行。旧 Worker 如果仍在运行，可能与新执行重叠并覆盖结果。实测的 `attempts` 全 1 只说明这批没有重复领取
- 超时回 `queued` 重试，达到 3 次才判 `failed`；Worker 崩溃后的过期任务回收也检查该上限。其他执行异常当前直接标记失败
- 任务硬超时默认 300s：记录的 `litellm` 调用曾卡在 socket 读；超时后按重试次数入队或判失败，Worker 退出并由容器重启
- PostgreSQL 使用每进程连接池（最小 1、最大 8、获取超时 5 秒）；部署的连接总量随进程数增加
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
| 初始化失败 | cgroup、映射或其他关键隔离步骤失败时停止执行，返回 `sandbox_error`；清理失败也会报告 |

两道独立防线：capability 清零让 `mount`/`ptrace` 这类调用天然 `EPERM`，seccomp 再拦一层——即使黑名单漏一个 syscall，进程也没有权限执行。

## 4. 数据

### 4.1 审查质量（历史阶段 1，21 用例 / 50 缺陷组 / 57 细粒度答案）

下列三轮记录使用 reviewer v4；当前配置为 v6，这些数字不能直接代表当前版本。

| 指标 | 值 | 口径 |
|---|---|---|
| Agent 召回 | 78.7% | 三轮均值，极差 2.0pp |
| 严格召回 | 53.3% | 类型 + 行号都必须对 |
| 系统总召回 | 80.7% | Agent + ruff 工具补报 |
| 踩陷阱率 | 18.2% | 报出标注为 distractor 的问题 |
| 精确率 | 62.0% | 波动 60–64%，只能给区间 |
| 跨文件用例 | 2/8 | 3 个用例合计，明显的弱项 |

2026-12-19 另用当前 v6 配置做了 Agent 编排消融（单 Agent / +verifier / 全链路三组同口径）：

| 配置 | 召回 | 精确率 | 平均单例 |
|---|---|---|---|
| 单 Agent | 78.0% | 58.1% | 78s |
| +verifier | 74.0% | 57.7% | 140s |
| 全链路 | 76.0% | 61.8% | 154s |

三组召回差 4pp、精确率差 4.1pp，都在同一配置反复运行的波动范围内，**不能归因于编排**；稳定超出噪声的只有耗时（约 2 倍）。verifier 明确否决掉了 3 个真缺陷组。

另把 verifier 从 `qwen3.8-flash` 换成 `deepseek-v4.1-flash-1214`（B5 组），召回与严格召回完全不变（74.0% / 60.0%），逐例两升两降净变化为 0；把 reviewer 也换过去（A5 组）反而降到 70.0%、`logic_error` 漏报从 6 涨到 9，但更保守（精确率 66.1%、耗时减半）。**换模型同样不是解法，瓶颈在 reviewer 拿到的上下文与提示词。** 方法与逐条证据见 [docs/消融实验.md](docs/消融实验.md)。

需要说明：评测集里能靠一次函数调用复现的缺陷只占 10.5%，且已被静态阅读全部覆盖，因此执行验证在这份评测上无法提升召回——沙箱的价值不在这个评测集里。

### 4.2 沙箱隔离（11 条用例）

下表为 2026-12-19 21:30 构建（含初始化失败上报与清理改动）在 root 下重跑的结果，11 条全部符合预期、`sandbox_error` 均为 `null`；它证明的是当前实现的行为，不构成生产级安全证明。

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

以上为同机压测历史结果。完整链路 n=5/6，不能作为 SLA；第三个 Worker 的内存可行性未测。沙箱 quick 的 19 QPS 是特定环境和负载下的结果；分层实验显示 Python 启动及沙箱建立有明显成本，具体瓶颈尚未证实。成功口径及脚本统计限制见 [docs/benchmark.md](docs/benchmark.md)。

## 5. 快速开始

### 本地命令行

在仓库根目录执行。模型审查需要配置供应商密钥并访问模型服务；本地沙箱需要 Linux 环境。

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# 按 .env.example 配置模型及 API 密钥
.venv/bin/python -m src.main review eval/cases/case_01.py
.venv/bin/pytest -q
```

### 服务与工作台

在仓库根目录执行。先根据实际环境调整 `deploy/docker-compose.yml` 中的宿主机数据与 Socket 路径，并准备 `.env`。

```bash
docker compose -f deploy/docker-compose.yml up -d --build
```

浏览器访问 `http://localhost:8000/`。也可以通过 API 提交并查询任务：

```bash
curl -s -X POST http://localhost:8000/review \
  -H 'content-type: application/json' \
  -d '{"path":"src/tools.py"}'
# 将 1 替换为返回的 task_id
curl -s http://localhost:8000/tasks/1
```

Docker Compose 启动 API、Worker 和数据库；沙箱服务需要在 Linux 宿主机上另行编译和配置。沙箱运行前提、Socket 路径及测试方式见 [sandbox/README.md](sandbox/README.md)。模型是否调用沙箱取决于审查过程，服务未就绪时工具会返回错误。

## 项目结构

```text
src/             API、Worker、Agent 流程、工具与工作台
sandbox/         C++ Linux 执行器与 Unix Socket 服务
agent_console/   事件记录与只读会话控制台
eval/            评测用例与标注
loadtest/        压测脚本
deploy/          Docker Compose 与镜像配置
docs/            测试记录、规范和设计文档
```

## 6. 已知限制

| 限制 | 影响 |
|---|---|
| 沙箱只能挂单文件、调单函数 | 跑不了项目级测试；接 worker 目前只支持"传一段代码" |
| 无 `/dev` 挂载 | 需要 `/dev/null`、`/dev/urandom` 的代码会失败 |
| `/work` 可写且无总量配额 | 单文件限 16MB，但文件个数不限 |
| `peak_mem_kb` 多进程虚高 | 各进程 `VmHWM` 相加，共享页重复计入（fork 用例报 268MB） |
| 回收没有租约代际保护 | 旧 Worker 恢复后可能覆盖新执行结果 |
| `cpu.max` 硬编码 0.5 核 | 不能按任务调整 |
| 沙箱 quick 吞吐在已有测试中约 19 QPS | 增加并发未提高该批吞吐；具体瓶颈待进一步验证 |
| 精确率 60–64% 波动 | 只能说区间，不能说点值 |
| 跨文件审查弱（2/8） | 单文件能力强，跨文件关联弱 |
| 模型产出不稳定 | `temperature=0` 下工具调用次数仍波动，173 个会话实测 10–30 次（中位 14） |
| 模型会伪造工具名 | 实测出现过 `run_file`，返回「未知工具」后自行改道 |

更细的问题、根因与证据见 [docs/踩坑记录.md](docs/踩坑记录.md)，分阶段计划见 [docs/阶段计划.md](docs/阶段计划.md)。
