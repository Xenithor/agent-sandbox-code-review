#!/bin/bash
# 第 5 步验证：seccomp 黑名单
cd "$(dirname "$0")/.." || exit 1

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

echo "=== 1. 危险系统调用应全部 EPERM(errno=1) ==="
run_case probe '[]' --timeout 8000 <<'PY'
import ctypes
libc = ctypes.CDLL("libc.so.6", use_errno=True)

def call(name, nr, *args):
    ctypes.set_errno(0)
    rc = libc.syscall(ctypes.c_long(nr), *[ctypes.c_long(a) if isinstance(a, int) else a for a in args])
    e = ctypes.get_errno()
    if rc == 0:
        return "ALLOWED"
    return "%s(errno=%d)" % (name, e)

def probe():
    r = {}
    r['ptrace']  = call("ptrace", 101, 0, 0, 0, 0)          # PTRACE_TRACEME
    r['bpf']     = call("bpf", 321, 0, 0, 0)
    r['keyctl']  = call("keyctl", 250, 0, 0, 0, 0, 0)
    r['mount']   = call("mount", 165, 0, 0, 0, 0, 0)
    r['setns']   = call("setns", 308, 0, 0)
    r['unshare'] = call("unshare", 272, 0x10000000)
    r['perf']    = call("perf_event_open", 298, 0, 0, 0, 0)
    return r
PY

echo ""
echo "=== 2. 正常 Python 功能不能被误伤 ==="
run_case work '[]' --timeout 8000 <<'PY'
import os, math, json, hashlib
def work():
    d = {'pid': os.getpid(), 'uid': os.getuid()}
    d['sqrt'] = round(math.sqrt(2), 6)
    d['sha'] = hashlib.sha256(b'abc').hexdigest()[:12]
    d['json'] = json.loads('{"a": [1,2,3]}')['a']
    d['cwd'] = os.getcwd()
    d['tmp_writable'] = True
    with open('/tmp/probe.txt', 'w') as f:
        f.write('ok')
    with open('/tmp/probe.txt') as f:
        d['read_back'] = f.read()
    return d
PY

echo ""
echo "=== 3. 回归：正常计算 ==="
run_case add '[1,2]' --timeout 5000 <<'PY'
def add(a, b):
    return a + b
PY

echo ""
echo "=== 4. 回归：异常捕获 ==="
run_case avg '[[]]' --timeout 5000 <<'PY'
def avg(items):
    return sum(items) / len(items)
PY

echo ""
echo "=== 5. 回归：超时 + cgroup 仍在 ==="
run_case spin '[]' --timeout 2000 <<'PY'
def spin():
    while True:
        pass
PY
