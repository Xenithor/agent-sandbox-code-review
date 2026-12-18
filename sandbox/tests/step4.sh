#!/bin/bash
# 第 4 步验证：cgroup v2 是否真的限制了进程数、内存、CPU
cd "$(dirname "$0")/.." || exit 1

# 用唯一临时文件，避免 root/xh 交叉执行时的权限冲突
run_case() {
    local func="$1" args="$2"; shift 2
    local f
    f=$(mktemp /tmp/sbx-XXXXXX.py) || return 1
    cat > "$f"
    ./sandbox --code-file "$f" --func "$func" --args "$args" "$@"
    local rc=$?
    rm -f "$f"
    return $rc
}

echo "=== 1. fork 炸弹：pids.max=64 应该拦在 63 个左右 ==="
run_case bomb '[]' --timeout 8000 --pids 64 <<'PY'
import os, time
def bomb():
    kids = []
    try:
        for i in range(200):
            pid = os.fork()
            if pid == 0:
                time.sleep(2)
                os._exit(0)
            kids.append(pid)
        return 'no_limit_reached:%d' % len(kids)
    except OSError as e:
        return 'OSError after %d children: %s' % (len(kids), e)
PY

echo ""
echo "=== 2. 内存超限：memory.max=128MB，申请 400MB 应该被杀 ==="
run_case eat '[]' --timeout 15000 --memory-mb 128 <<'PY'
def eat():
    chunks = []
    try:
        for i in range(40):
            chunks.append(bytearray(10 * 1024 * 1024))
        return 'no_limit:%dMB' % (len(chunks) * 10)
    except MemoryError:
        return 'MemoryError after %dMB' % (len(chunks) * 10)
PY

echo ""
echo "=== 3. CPU 限 50%：3 秒墙钟，cpu_ms 应约为 1500 ==="
run_case spin '[]' --timeout 9000 <<'PY'
import time
def spin():
    t0 = time.time()
    n = 0
    while time.time() - t0 < 3:
        n += 1
    return n
PY

echo ""
echo "=== 4. 回归：正常计算 ==="
run_case add '[1,2]' --timeout 5000 <<'PY'
def add(a, b):
    return a + b
PY

echo ""
echo "=== 5. 回归：文件系统仍然隔离 ==="
run_case probe '[]' --timeout 5000 <<'PY'
import os
def probe():
    return {'see_home': os.path.exists('/home'),
            'see_etc': os.path.exists('/etc/passwd'),
            'root': sorted(os.listdir('/'))}
PY
