# Benchmark 报告

所有数字都来自本机实测，原始输出保留在 `/home/xh/review/loadtest/*.log`。逐项过程见 [并发测试清单.md](并发测试清单.md)。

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
| `loadtest/sandbox_bench.py` | 沙箱服务 `POST /run` | 成功 QPS（只计 `exit_code=0`）、P50/P95/max |
| `loadtest/isolation_probe.py` | 并发隔离断言 | 20 项断言 |
| `loadtest/mixed_anomaly.py` | 混合异常并发 | 4 类负载各自归因 |
| `loadtest/api_bench.py` | HTTP 接口（asyncio 长连接） | 成功 QPS、P50/P95 |
| `loadtest/echo_service.py` | 替身服务（分层定位） | 与 `sandbox_bench` 配合 |
| `loadtest/load_review.py` | 完整任务链路 | 任务延迟、成功率 |

未使用 `hey` / `wrk`：服务器无免密 sudo、GitHub 直连超时，无法安装。

## 3. 结果速查

### 3.1 瓶颈分层（quick 负载，单次请求）

| 层 | 每请求做的事 | c=1 QPS | c=1 P50 | c=8 QPS | c=8 P50 |
|---|---|---|---|---|---|
| echo | 只回固定 JSON | 1098.9 | 0.9ms | 1051.3 | 6.9ms |
| exec `/bin/true` | fork + exec 空 C 程序 | 403.4 | 2.3ms | 373.4 | 20.4ms |
| exec `python3` | fork + exec 空 Python | 29.6 | 32.1ms | 25.5 | 299.8ms |
| 真实沙箱 | 全栈 | 18.2 | 52.1ms | 19.2 | 418.4ms |

**读法**：`/bin/true` → `python3` 掉了约 374 QPS，对应单次多出约 30ms，即 **Python 解释器启动占总耗时约 58%**；`python3` → 真实沙箱再掉约 11 QPS，对应 **沙箱自身开销约 18ms**。服务层 Python（echo）不是瓶颈。

### 3.2 沙箱并发（quick 负载，每档 160 请求）

| 并发 | 成功 QPS | P50 | P95 | 成功率 |
|---|---|---|---|---|
| 1 | 18.2 | 52.1ms | 72.1ms | 100% |
| 8 | 19.2 | 418.4ms | 569.5ms | 100% |
| 12 | 17.8 | 657.8ms | 857.3ms | 100% |
| 16 | 17.7 | 891.3ms | 1146.1ms | 100% |

吞吐不随并发提升，延迟按并发倍数增长——与 3.1 的每一层一致，属 CPU 竞争与排队。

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
| cgroup 残留 | 恒为 8（等于并发数，未累积） |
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

隔离未被穿透，但资源竞争使正常任务慢 5.9 倍。

### 3.7 HTTP 接口

| 并发 | 成功 QPS | P50 | P95 | 成功/总数 |
|---|---|---|---|---|
| 30 | 35.5 | 811ms | 1172ms | 900/900 |
| 100 | 53.0 | 1843ms | 2231ms | 3000/3000 |
| 300 | 52.1 | 5386ms | 6009ms | 2872/3000 |
| 500 | 52.8 | 9052ms | 10067ms | 2952/3000 |
| 100（`/docs` 对照，不查库） | 486.3 | 189ms | 283ms | 1500/1500 |

查库接口天花板约 53 QPS。`db` 日志实测 `FATAL: sorry, too many clients already`，代码侧 [src/db.py](../src/db.py) 每请求 `psycopg.connect()` 新建连接、无连接池，`max_connections=30`。

### 3.8 完整任务链路

| 指标 | 1 worker（n=5） | 2 worker（n=6） |
|---|---|---|
| QPS | 0.0060 | 0.0103（1.72×） |
| 服务处理 P50 / max | 176.8s / 189.9s | 176.8s / 250.7s |
| 用户等待 P50 / P95 | 468.7s / 836.3s | 348.7s / 581.1s |
| 成功率 | 5/5 | 6/6 |
| `attempts` | 全 1 | 全 1（另一次 5/5 同样全 1） |

## 4. 能得出的结论

- 沙箱在 8/12/16 并发下 100% 成功，隔离在并发下成立（20 项断言）
- 32 分钟、32000 次执行无内存泄漏、无 cgroup 泄漏
- 沙箱单机吞吐约 18–19 QPS，瓶颈结构已定位：解释器启动约 30ms + 沙箱自身约 18ms
- HTTP 查库接口约 53 QPS，瓶颈是数据库连接策略（无连接池 + 上限 30）
- 2 worker 下本批 6 个任务各被领取一次（`attempts` 全 1，未观察到重复执行），吞吐 1.72×

> 注意：`attempts` 全 1 只证明"未被重复领取"，不能证明"恰好一次"。worker 领取后崩溃会被 `reclaim_stale` 放回队列重跑，语义是至少一次。

## 5. 不能得出的结论

| 不能说的 | 原因 |
|---|---|
| "系统 QPS 是 0.006" | 只有 1 个 worker，加 worker 线性放大的上限未测 |
| "成功率 100%" | n=5/6，只能说明这批没翻车，不能推出失败率 |
| "HTTP 层上限是 486 QPS" | 客户端是同机单进程 asyncio，486 可能已到客户端上限，只能作为下界 |
| "沙箱上限 19 QPS 是内核限制" | 分层实验表明主因是解释器启动的 CPU 成本，不是内核锁 |
| "吞吐衰减是退化" | 30 分钟测试中 17.4 → 14.7 QPS，未排除云主机邻居干扰（未采 `CPU steal`） |
| "53 QPS 的差距全部来自数据库" | `/docs` 对照混入了响应体大小（20KB vs 几 KB）与序列化成本 |

## 6. 数据本身的已知缺陷

1. **客户端与服务端同机**：所有数字里都混着压测客户端的 CPU 消耗
2. **多数档位只跑一次**：c=100 两次测得 53.0 与 46.4（差 13%），未做多轮取均值
3. **API 对照变量不干净**：缺少"查库但响应很小"的对照组（如 `GET /tasks/999999` 的 404）
4. **`cpu_ms` 与吞吐不自洽**：自报 42–46ms/次，按 19 QPS 反推约 1 核，但延迟又严格按并发倍数增长
5. **fd 数未采**：`/proc/<pid>/fd` 仅 root 可读
6. **无 `perf`**：没有内核态观测，瓶颈定位只能靠替身服务分层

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
```
