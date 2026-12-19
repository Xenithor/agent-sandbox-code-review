# Benchmark 报告

本报告记录 2026-12-19 的服务器测试。报告称原始输出保留在服务器 `/home/xh/review/loadtest/*.log`，本次文档更新未核验这些文件。逐项过程见 [并发测试清单.md](并发测试清单.md)。连接池上线后及最近沙箱初始化、清理改动后的完整复测数据尚不齐全。

## 1. 环境

| 项 | 值 |
|---|---|
| 机器 | 阿里云 2 vCPU / 1.6 GiB |
| 系统 | Ubuntu 22.04，内核 5.15.0-142-generic，cgroup v2 |
| 部署 | Docker Compose：api + worker + db（PostgreSQL，`max_connections=30`） |
| 沙箱 | `/home/xh/sandbox/service.py` 以 root 常驻 systemd，unix socket `/home/xh/run/sandbox.sock` |
| 客户端 | 与服务器同机（`127.0.0.1`），Python 3.10.12 |

同机压测会把客户端和服务端的 CPU 竞争算在一起，这是本报告所有数字的固有限制。

## 2. 工具

| 脚本 | 压什么 | 口径 |
|---|---|---|
| `loadtest/sandbox_bench.py` | 沙箱服务 `POST /run` | 以 HTTP 200 和 `exit_code=0` 判断成功；当前脚本的 QPS 与完成数在收到非成功响应时可能高估，见第 6 节 |
| `loadtest/isolation_probe.py` | 并发隔离断言 | 20 项断言 |
| `loadtest/mixed_anomaly.py` | 混合异常并发 | 4 类负载各自归因 |
| `loadtest/api_bench.py` | HTTP 接口（asyncio 长连接） | 成功 QPS、P50/P95 |
| `loadtest/echo_service.py` | 替身服务（分层定位） | 与 `sandbox_bench` 配合 |
| `loadtest/load_review.py` | 完整任务链路 | 任务延迟、成功率 |

未使用 `hey` / `wrk`：服务器无免密 sudo、GitHub 直连超时，无法安装。

沙箱脚本未检查返回值是否为预期结果，Python 函数异常也可能由 runner 捕获后以进程退出码 0 返回。因此，报告中的沙箱成功率不等同于业务结果正确率。API 脚本以 HTTP 200 计成功，延迟分位数仅包含成功请求；完整任务链路以任务状态为 `done` 计成功。

## 3. 结果速查

### 3.1 瓶颈分层（quick 负载，单次请求）

| 层 | 每请求做的事 | c=1 QPS | c=1 P50 | c=8 QPS | c=8 P50 |
|---|---|---|---|---|---|
| echo | 只回固定 JSON | 1098.9 | 0.9ms | 1051.3 | 6.9ms |
| exec `/bin/true` | fork + exec 空 C 程序 | 403.4 | 2.3ms | 373.4 | 20.4ms |
| exec `python3` | fork + exec 空 Python | 29.6 | 32.1ms | 25.5 | 299.8ms |
| 真实沙箱 | 全栈 | 18.2 | 52.1ms | 19.2 | 418.4ms |

单并发下，空 Python 与 `/bin/true` 的 P50 相差约 30ms，真实沙箱与空 Python 相差约 20ms。这些是不同实验的延迟差，包含各自服务和系统开销，不能直接作为各阶段 CPU 耗时或确定瓶颈。echo 对照显示其处理固定响应的吞吐高于真实沙箱。

### 3.2 沙箱并发（quick 负载）

| 并发 | 成功 QPS | P50 | P95 | 成功率 |
|---|---|---|---|---|
| 1 | 18.2 | 52.1ms | 72.1ms | 100% |
| 8 | 19.2 | 418.4ms | 569.5ms | 100% |
| 12 | 17.8 | 657.8ms | 857.3ms | 100% |
| 16 | 17.7 | 891.3ms | 1146.1ms | 100% |

8、12、16 并发的复测各为 160 请求；表中 8 并发为另一轮结果。1 并发及表中 8 并发的原始样本量在本报告中未记录。上述测试中吞吐未随并发提升，延迟增长；CPU 竞争和排队是可能因素，根因尚未证实。

### 3.3 沙箱算力负载（cpu 模式）

| 并发 | 成功 QPS | P50 | P95 |
|---|---|---|---|
| 1 | 10.0 | 99.5ms | 107.6ms |
| 4 | 14.8 | 264.9ms | 323.2ms |

纯算力负载能吃一部分并发（1.48×），说明 CPU 在多核间确实被使用。

### 3.4 持续负载（33.7 分钟）

| 指标 | 值 |
|---|---|
| 请求数 / 成功 | 32000 / 32000（100%） |
| 墙钟 / 成功 QPS | 2022.55s / 15.82 |
| P50 / P95 / max | 505.7ms / 705.0ms / 1405.1ms |
| 服务进程内存 | 恒定 20MB（7 个采样点） |
| cgroup 目录 | 运行中采样为 8（等于并发数，未见累积）；结束后未记录 |
| 宿主可用内存 | 531 → 424MB 后稳定在 424–428MB |

吞吐衰减：开跑 17.4 QPS → 最后 384 秒 14.7 QPS（−15%），原因未定位。

### 3.5 并发隔离（4 个沙箱同时）

20 项断言全过：各自 `pid=1`、`/proc` 只见到自己、`CapEff=0`、`/tmp` 只看到自己的 marker、根目录一致且无宿主路径。

### 3.6 混合异常并发

| 负载 | 耗时 | 结果 |
|---|---|---|
| 死循环 | 3062ms | `killed_reason: timeout`，`exit 137` |
| 内存超限 | 601ms | `killed_reason: oom`，`exit 137` |
| fork 炸弹 | 562ms | `forks=62, errno=11` |
| 正常加法 | 322ms（单独 55ms） | `exit 0`，输出 `2` |

本次四类负载各自得到预期结果；正常任务延迟约为单独运行的 5.9 倍。该样本不能证明不存在其他隔离或资源竞争问题。

### 3.7 HTTP 接口（连接池上线前的历史结果）

| 并发 | 成功 QPS | P50 | P95 | 成功/总数 |
|---|---|---|---|---|
| 30 | 35.5 | 811ms | 1172ms | 900/900 |
| 100 | 53.0 | 1843ms | 2231ms | 3000/3000 |
| 300 | 52.1 | 5386ms | 6009ms | 2872/3000 |
| 500 | 52.8 | 9052ms | 10067ms | 2952/3000 |
| 100（`/docs` 对照，不查库） | 486.3 | 189ms | 283ms | 1500/1500 |

上表对应连接池上线前的测试，当时每次查库新建连接，数据库日志出现 `FATAL: sorry, too many clients already`。当前 [src/db.py](../src/db.py) 已使用每进程连接池，最大 8 个连接，部署配置的数据库 `max_connections=30`。

[踩坑记录第 49 项](踩坑记录.md) 另记载连接池生效后的对照：c=1 为 47.6 → 220.6 QPS，c=10 为 54.9 → 222.9 QPS，P50 记录为 21 → 4.3ms，日志中未再观察到连接数超限。该记录未给出各档样本量、P95 与成功数，不能据此推断当前高并发容量或失败率；300/500 并发上线后复测待补充。

### 3.8 完整任务链路

| 指标 | 1 worker（n=5） | 2 worker（n=6） |
|---|---|---|
| QPS | 0.0060 | 0.0103（1.72×） |
| 服务处理 P50 / max | 176.8s / 189.9s | 176.8s / 250.7s |
| 用户等待 P50 / P95 | 468.7s / 836.3s | 348.7s / 581.1s |
| 成功率 | 5/5 | 6/6 |
| `attempts` | 全 1 | 全 1（另一次 5/5 同样全 1） |

### 3.9 uvicorn `--workers 2` 对照

先卡住的不是吞吐，是内存：沿用部署配置的 `mem_limit: 400m` 启动 `--workers 2`，20 秒内日志出现 4 次 `Child process died`，容器内存顶在 371–392MiB/400MiB 下不来。放宽到 `mem_limit: 900m` 后同一配置 0 次死亡，待机稳定在 504MiB（单进程配置待机为 292MiB）。

| 场景 | c=1 | c=10 | c=100 |
|---|---|---|---|
| 单 uvicorn 进程（`mem_limit: 400m`） | 217.0 | 218.0 | 202.0 |
| `--workers 2`（`mem_limit: 900m`） | 219.7 | 223.8 | 212.5 |

样本为 c=1 n=200、c=10 n=2000、c=100 n=20000，每档单次运行，全部 200 成功、失败 0。差值为 +1.2% / +2.7% / +5.2%，落在单次运行波动范围内（第 6 节第 2 条记载 c=100 两次差 13%）。两行内存上限不同，但单进程在 400m 下待机 292MiB、未触顶，对比不因此失真。

负载期间两次采样：

| 采样 | api 容器 CPU | db 容器 CPU | 整机 idle |
|---|---|---|---|
| 1 | 125.24% | 24.04% | 6.1% |
| 2 | 96.61% | 21.78% | 24.2% |

整机 2 核合计 200%，采样时整机空闲只剩 6.1% / 24.2%，软中断占 9.1% / 6.1%。api 与 db 之外的部分由同机压测客户端与内核分摊——这是由 api、db、idle 三项差值算出来的，未对客户端进程单独计量。

## 4. 能得出的结论

- 记录的沙箱 8/12/16 并发复测每档 160 次均达到脚本的成功条件；4 个沙箱的 20 项隔离断言通过
- 33.7 分钟、32000 次执行达到脚本成功条件；7 个采样点未观察到服务 RSS 或运行中 cgroup 数持续增长。fd 未采集，结束后 cgroup 残留未记录
- 沙箱 quick 负载在记录中约为 18–19 QPS；分层结果表明 Python 启动及沙箱建立开销值得进一步分析
- 连接池上线前的 HTTP 查库测试出现连接数超限；上线后另有 c=1、c=10 的吞吐改善记录，完整高并发复测待补
- 2 worker 下本批 6 个任务各被领取一次（`attempts` 全 1，未观察到重复执行），吞吐 1.72×
- uvicorn 从 1 个进程加到 2 个（内存上限放宽到 900m）后，c=1/c=10/c=100 吞吐差 +1.2%/+2.7%/+5.2%，差别在单次运行波动内；同期整机空闲仅 6.1%–24.2%，不能把 HTTP 层上限归因于单进程事件循环
- 部署配置的 400m 内存上限下，`--workers 2` 的 worker 被反复杀掉（20 秒 4 次），该配置在当前限额下不成立

> 注意：`attempts` 全 1 只证明"未被重复领取"，不能证明"恰好一次"。worker 领取后崩溃会被 `reclaim_stale` 放回队列重跑，语义是至少一次。

## 5. 不能得出的结论

| 不能说的 | 原因 |
|---|---|
| "系统 QPS 是 0.006" | 只有 1 个 worker，加 worker 线性放大的上限未测 |
| "成功率 100%" | n=5/6，只能说明这批没翻车，不能推出失败率 |
| "HTTP 层上限是 486 QPS" | 客户端是同机单进程 asyncio，486 可能已到客户端上限，只能作为下界 |
| "沙箱上限由某个内核锁或解释器启动单独决定" | 分层实验仅提供不同负载的耗时线索，缺少内部步骤与内核态观测 |
| "吞吐衰减是退化" | 30 分钟测试中 17.4 → 14.7 QPS，未排除云主机邻居干扰（未采 `CPU steal`） |
| "53 QPS 的差距全部来自数据库" | `/docs` 对照混入了响应体大小（20KB vs 几 KB）与序列化成本 |

## 6. 数据本身的已知缺陷

1. **客户端与服务端同机**：所有数字里都混着压测客户端的 CPU 消耗。3.9 的采样可作为佐证：api 与 db 容器合计占 118%–149%（2 核为 200%），整机空闲仅剩 6.1% / 24.2%，差额由同机客户端与内核占用；客户端的具体份额仍未单独计量
2. **多数档位只跑一次**：c=100 两次测得 53.0 与 46.4（差 13%），未做多轮取均值
3. **API 对照变量不干净**：缺少"查库但响应很小"的对照组（如 `GET /tasks/999999` 的 404）
4. **`cpu_ms` 与吞吐不自洽**：自报 42–46ms/次，按 19 QPS 反推约 1 核，但延迟又严格按并发倍数增长
5. **fd 数未采**：`/proc/<pid>/fd` 仅 root 可读
6. **无 `perf`**：没有内核态观测，瓶颈定位只能靠替身服务分层
7. **沙箱统计脚本存在缺陷**：收到 HTTP 响应后，即使状态或退出码不符合成功条件也会把延迟加入 `latencies`；QPS 和完成数使用该列表与错误列表，遇到非成功响应可能重复计数。零错误批次不受这一重复计数影响，但仍未校验函数返回值
8. **版本和样本**：大部分数据是连接池及近期沙箱修改前的历史结果；未注明样本数或重复轮次的测试待补原始记录

## 7. 复现

```bash
# 前置：sandbox 服务已启动（systemctl status sandbox），api/worker/db 已 compose up

cd /home/xh/review

# 3.1 分层
python3 loadtest/echo_service.py --socket /tmp/e.sock --mode echo &   # 或 --mode exec --cmd /bin/true
python3 loadtest/sandbox_bench.py --socket /tmp/e.sock -n 300 -c 1 --mode quick

# 3.2 沙箱并发（真实服务）
python3 loadtest/sandbox_bench.py -n 160 -c 16 --mode quick

# 3.3 算力负载
python3 loadtest/sandbox_bench.py -n 80 -c 4 --mode cpu

# 3.4 持续负载（约 34 分钟）
python3 loadtest/sandbox_bench.py -n 32000 -c 8 --mode quick

# 3.5 隔离断言
python3 loadtest/isolation_probe.py -n 4

# 3.6 混合异常
python3 loadtest/mixed_anomaly.py

# 3.7 HTTP 接口
python3 loadtest/api_bench.py -c 100 -n 3000 --path /tasks/25
python3 loadtest/api_bench.py -c 100 -n 1500 --path /docs

# 3.8 任务链路
python3 loadtest/load_review.py --path src/prompts/__init__.py -n 5 -c 1
docker compose -f deploy/docker-compose.yml run -d --name worker-2 worker
python3 loadtest/load_review.py --path src/prompts/__init__.py -n 6 -c 6

# 3.9 uvicorn 多 worker 对照（测完删掉 override 文件再 up -d api 回滚）
cat > deploy/docker-compose.workers2.yml <<'EOF'
services:
  api:
    command: ["uvicorn", "src.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
    mem_limit: 900m
EOF
docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.workers2.yml up -d api
python3 loadtest/api_bench.py -c 100 -n 20000 --path /tasks/25
docker stats --no-stream      # 与 top -b -n1 一起做负载期间采样
```
