# sandbox

用 `clone` + namespace + cgroup v2 + seccomp-BPF 隔离执行一段不可信的 Python 代码，返回它的输出、退出码、CPU 时间与峰值内存。

历史测试环境：Ubuntu 22.04，内核 `5.15.0-142-generic`，cgroup v2 unified，2 vCPU / 1.6 GiB。下列实测数据来自此前运行，最近的初始化检查和清理改动尚未在具备完整权限的 Linux 环境复测。

## 编译

```bash
g++ -O2 -std=c++17 -Wall -o sandbox src/main.cpp
```

无第三方依赖。只能在 Linux 上编译（macOS 的 `sched.h` 没有 `clone`，也没有 `linux/seccomp.h`）。

## 运行前提

- 需要具备创建 user namespace 和其他隔离资源的权限；历史测试使用 root，能否执行还取决于内核和运行环境配置
- **cgroup v2 可写**。运行账号要对 `/sys/fs/cgroup/sandbox` 有写权限：

```bash
mkdir -p /sys/fs/cgroup/sandbox
chown <运行账号>:<运行账号> /sys/fs/cgroup/sandbox
```

cgroup 无法创建、限额或进组写入失败时，执行器拒绝运行目标代码，返回非空 `sandbox_error`。关键隔离步骤失败也会停止初始化。初始化错误和清理错误需要由调用方检查；当前实现不能仅凭返回值证明沙箱具备生产级安全性。

## 用法

```bash
./sandbox --code-file target.py --func add --args '[1,2]' --timeout 3000 --memory-mb 256
```

| 参数 | 默认 | 含义 |
|---|---|---|
| `--code-file` | 必填 | 待执行的 Python 文件 |
| `--func` | `main` | 要调用的函数名 |
| `--args` | `[]` | 调用参数，JSON 数组字面量 |
| `--timeout` | `3000` | 墙钟超时（ms） |
| `--memory-mb` | `256` | cgroup `memory.max` |
| `--pids` | `64` | cgroup `pids.max` |
| `--no-seccomp` | 关 | 跳过 seccomp 过滤，用于排查"是不是过滤拦掉的" |
| `--uid-root` | 关 | 以 root 运行时不把容器内 uid 0 映射到宿主 `nobody`，仅用于调试 |

执行方式：`target.py` 复制进临时工作目录，同目录生成 `runner.py`，后者 `import target`、取 `--func` 指定的函数、用 `--args` 展开调用，把结果打成 `__RESULT__{json}` 到 stdout。函数内抛出的异常由 runner 捕获并以 JSON 返回，不会让进程崩溃。

## 输出

```json
{
  "exit_code": 0,
  "killed_reason": null,
  "sandbox_error": null,
  "wall_ms": 47,
  "cpu_ms": 46,
  "peak_mem_kb": 10404,
  "stdout": "__RESULT__{\"ok\": true, \"output\": \"3\"}\n",
  "stderr": ""
}
```

| 字段 | 口径 |
|---|---|
| `exit_code` | 正常退出为退出码，被信号杀死为 `128 + 信号号` |
| `killed_reason` | `"oom"` / `"timeout"` / `null`，按下述顺序判定 |
| `sandbox_error` | 非空表示初始化、监控或清理过程中报告了错误；`null` 表示未报告这些错误，不构成安全保证 |
| `wall_ms` | 从 clone 到回收的总墙钟时间 |
| `cpu_ms` | 正常执行优先读取 cgroup `cpu.stat` 的 `usage_usec`；统计不可用时退回 `wait4` 的 `rusage`，仅含直接子进程。初始化提前失败时返回 0 |
| `peak_mem_kb` | 见下方说明 |
| `stdout` / `stderr` | 各约 1MB，最后一次读取可能略微超过上限；后续输出丢弃且无截断提示 |

`killed_reason` 判定顺序：

1. 该 cgroup 的 `memory.events` 里 `oom_kill` 计数大于 0 → `"oom"`
2. 否则若 timerfd 先触发 → `"timeout"`
3. 否则 `null`

所以被 OOM 打死的那次运行不会同时报 `timeout`。超时退出时进程返回码为 `124`。

峰值内存取两个来源的较大值：cgroup 内每个进程 `/proc/<pid>/status` 的 `VmHWM` 之和的采样峰值（200ms 一次），以及 `wait4` 的 `ru_maxrss`。

## 隔离能力

| 能力 | 实现 | 实测结论 |
|---|---|---|
| 用户隔离 | `clone(CLONE_NEWUSER)`，uid/gid `0` 映射到宿主 `nobody` | 容器内 `setuid(0)` 后真实身份是宿主 65534 |
| PID / mount / net / IPC | `unshare(CLONE_NEWPID\|NEWNS\|NEWNET\|NEWIPC)` 后 fork，孙进程在新 pid ns 里是 1 号 | 容器内 `/proc` 只有 `1`，`getppid()` 返回 0 |
| 根文件系统 | `pivot_root` 到空目录，内部只 bind `/usr`（remount 只读）并软链 `bin/lib/lib64/sbin`，bind `/work` 挂待执行代码，`tmpfs` 挂 `/tmp`（64M） | 宿主 `/etc` `/root` `/home` `/var` `/opt` `/srv` 均不可见；写 `/usr/x` 报 `EROFS`，写 `/` 报 `EACCES` |
| 网络 | 独立 net namespace | 只有 `lo`，外连返回 `ENETUNREACH` |
| 内存 / 进程数 / CPU | cgroup v2 写 `memory.max` / `pids.max` / `cpu.max` | 超内存被杀并报 `"oom"`；成功 fork 62 个后返回 `EAGAIN`；CPU 上限写死 0.5 核 |
| 系统调用过滤 | seccomp-BPF 黑名单 21 个调用（`ptrace` `bpf` `mount` `pivot_root` `chroot` `setns` `unshare` `init_module` `process_vm_*` `perf_event_open` `userfaultfd` 等），带 arch 校验与 x32 号段拦截 | 命中返回 `EPERM` 而非杀死进程 |
| 权限收口 | 挂载与降权完成后用 `capset` 清零 permitted / effective | 容器内 `CapEff` `CapPrm` 均为 `0`；`no_new_privs=1`，exec 带 setuid 位的程序也拿不回权限 |
| 文件描述符 | exec 前关闭 3–1023 号 fd | 容器内只剩 0/1/2，父进程的管道不会随 exec 泄漏进去 |
| 文件大小 | `setrlimit(RLIMIT_FSIZE)`，硬编码 16MB | 写超 16MB 报 `EFBIG`，落盘正好 16384KB |
| 超时 | `timerfd` + epoll | 死循环 2000ms 超时，`exit_code 137`，`killed_reason "timeout"` |
| 输出收集 | `epoll` 同时监听 stdout / stderr 两个管道 | 单路 1MB 上限 |

seccomp 用黑名单而非白名单：Python 启动本身涉及上百个系统调用，白名单维护成本远超收益。

## 验收结果

`tests/step6.sh` 包含 11 条检查，需要 root 与可写 cgroup。cgroup 不可用时程序拒绝执行。下表为 2026-12-19 21:30 的构建（含初始化失败上报与清理改动）在 root 下重跑的结果，11 条全部符合预期，`sandbox_error` 均为 `null`：

| # | 用例 | 关键结果 |
|---|---|---|
| 1 | 文件系统隔离 | 宿主路径全部不可见，`/usr` 只读，`/` 不可写，根目录只剩 `bin lib lib64 proc sbin tmp usr work` |
| 2 | 死循环 | `exit_code 137`，`killed_reason "timeout"`，`wall_ms 2001`（timeout 设 2000） |
| 3 | 内存超限 | `exit_code 137`，`killed_reason "oom"`，`peak_mem_kb 266204`（`memory-mb 256`） |
| 4 | fork 炸弹 | 第 62 次 fork 后 `EAGAIN(11) Resource temporarily unavailable` |
| 5 | 网络 | `ifaces ['lo']`，connect 返回 `ENETUNREACH(101)` |
| 6 | PID namespace | `self_pid 1`，`self_ppid 0`，`/proc` 只可见 `1` |
| 7 | 正常程序 | `exit_code 0`，输出 `3`，`cpu_ms 47`，`peak_mem_kb 10384` |
| 8 | 异常返回 | `ok false / ZeroDivisionError`，进程不崩，`exit_code 0` |
| 9 | 写 `/tmp` 超 16MB | `EFBIG(27)`，`written_mb 16`，`on_disk_kb 16384` |
| 10 | 写 `/work` 超 16MB | `EFBIG(27)`，`on_disk_kb 16384` |
| 11 | 权限与 fd 收口 | `CapEff` `CapPrm` 均为 `0`，`NoNewPrivs 1`，可见 fd 仅 `[0, 1, 2]` |

非 root 下的失败路径也实测过：以普通用户身份跑同一构建，`cgroup.procs` 写入返回 `Permission denied`，程序输出 `exit_code 126`、`sandbox_error "cgroup 不可用：内存/进程数/CPU 限额无法生效，拒绝执行"`，退出码 1；事后 `/sys/fs/cgroup/sandbox` 下无 `sb-*` 残留，`/tmp` 下无临时目录。初始化失败时的挂载、软链、tmpfs 分支由 `tests/init_failures.cpp` 以 mock 覆盖（`unshare` 返回 `EPERM`），在 Linux 上编译运行退出码 0。

## 常驻服务模式（供容器内的 worker 调用）

沙箱要 root + cgroup，业务进程不该有 root，所以中间隔一层 unix socket 服务：

```bash
sudo python3 service.py --socket /home/xh/run/sandbox.sock
```

- 协议：`POST /run`，body 为 `{code, func, args, timeout_ms, memory_mb}`，返回与命令行完全一致的 JSON
- 参数钳制：`timeout_ms` 100–10000，`memory_mb` 32–512，`code` ≤64KB，`func` 必须是合法函数名
- 客户端在 `src/tools.py`：环境变量 `SANDBOX_SOCK` 有值就走服务，否则退回本地二进制
- 部署时 worker 容器挂载 `/home/xh/run:/run/sandbox:ro`，只读即可，socket 连接不受影响

实测（root 服务、容器内调用）：正常返回 `3`；除零得到 `ZeroDivisionError`；`timeout_ms 1000` 得到 `killed_reason "timeout"`、`wall_ms 1001`；内存超限得到 `"oom"`、峰值 `267116KB`，且 `sandbox_error` 为 `null`——说明 cgroup 限额在服务模式下确实生效。

## 已知限制

- **没有挂载 `/dev`**。容器内没有 `/dev/null` `/dev/urandom`，需要这些设备的程序会失败。
- **`/work` 是读写 bind**，宿主临时目录对容器内可写。单个文件被 16MB 限住，但可以创建多个文件、删除文件。
- **16MB 文件上限硬编码**，合法的超大文件写入也会失败，且不能通过命令行调整。位置在 `src/main.cpp` 的 `child_entry` 内。
- **CPU 上限硬编码 0.5 核**（`cpu.max = 50000 100000`），不能调。
- **cgroup 或关键隔离初始化失败时拒绝执行**。返回非空 `sandbox_error`；最近的错误及清理路径仍需在具备完整权限的 Linux 环境复测。
- **cgroup 目录清理有重试上限**。`rmdir` 遇到 `EBUSY` 最多重试 20 次、每次间隔 50ms；失败会报告 `sandbox_error` 并保留临时目录供排查。残留 cgroup 可能仍有活动进程，应先检查再处理。
- 内核 5.15 没有 `memory.peak`，峰值内存靠 `VmHWM` 采样，采样间隔 200ms，短命进程的峰值可能漏采（此时由 `ru_maxrss` 兜底，但 `ru_maxrss` 只含直接子进程）。
- 单路输出 1MB 截断，无截断标记。
- seccomp 黑名单不拦 `clone` / `fork`，进程数只靠 `pids.max` 约束。

## 实现上踩过的坑

这几条都有实测支撑，属于"知道会省几小时"的部分：

1. **proc 必须在 detach 旧根之前挂载。** 顺序为 `pivot_root → chdir / → mount proc → umount2("/.old", MNT_DETACH)`。反过来先 detach 再挂 proc 会 `EPERM`。
2. **超时不能靠 `kill(-pgid)`。** 真正干活的是新 pid namespace 的 1 号进程，宿主侧信号打不到它，必须写 `cgroup.kill`。
3. **pid namespace 不能和 `CLONE_NEWUSER` 同一次 `clone`。** 这样新 pid ns 归属于父 user namespace，之后 mount proc 会因缺少该 userns 的 `CAP_SYS_ADMIN` 而 `EPERM`。所以采用两段式：先 `clone(NEWUSER)`，子进程再 `unshare(NEWPID|...)`，然后 fork 出干活的孙进程，中间进程只负责 `waitpid` 透传退出码。
4. **5.15 上 `memory.current` 不等于进程 RSS**，只有真实 RSS 的四成左右（共享页记在别的 cgroup 账上），因此峰值内存改读每个进程的 `VmHWM`。
5. **cgroupfs 文件不支持 `fopen("wb")` 的截断语义**，写限额必须用 `open` + `write`。
6. **`write` 超 `RLIMIT_FSIZE` 返回 `EFBIG` 而非被杀。** 内核会发 `SIGXFSZ`，但 Python 3.10 默认把它置为 `SIG_IGN`，所以异常能正常抛回给 runner。
7. **`clone` 时父进程已有的 fd 会跨 exec 留给 Python。** 探针实测沙箱内能看到 `3`（out 管道）、`5`（err 管道）、`8`（sync 管道）三个多余 fd，是 `dup2` 之后原值没关。exec 前统一关闭 3–1023 解决。
8. **userns 内的 uid 0 持有全部 capability。** 探针实测进入沙箱时 `CapEff=000001ffffffffff`，意味着 `mount` / `pivot_root` 当时只有 seccomp 一层拦着。清空后才能说"即使 seccomp 漏了也没权限"。
