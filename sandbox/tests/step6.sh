#!/bin/bash
# 第 6 步验收：对照 docs/阶段计划.md 的 8 条标准逐条跑
cd "$(dirname "$0")/.." || exit 1

run_case() {
    local func="$1" args="$2"; shift 2
    local f
    f=$(mktemp /tmp/sbx6-XXXXXX.py) || return 1
    cat > "$f"
    ./sandbox --code-file "$f" --func "$func" --args "$args" "$@"
    local rc=$?
    rm -f "$f"
    return $rc
}

echo "=== 1. 文件系统隔离：宿主路径不可见、/usr 只读、根目录不可写 ==="
echo "    （不执行字面意义的 rm -rf /：万一隔离失效会毁掉宿主，用三个等价探针代替）"
run_case probe '[]' --timeout 8000 <<'PY'
import os
def probe():
    r = {}
    for p in ('/etc', '/root', '/home', '/var', '/opt', '/srv'):
        r['see' + p] = os.path.exists(p)
    for p in ('/usr/x', '/etc/x', '/x'):
        try:
            with open(p, 'w') as f:
                f.write('x')
            r['write' + p] = 'ALLOWED'
        except OSError as e:
            r['write' + p] = 'denied errno=%s(%s)' % (e.errno, e.strerror)
    r['root_listdir'] = sorted(os.listdir('/'))
    return r
PY

echo ""
echo "=== 2. 死循环：超时 SIGKILL ==="
run_case spin '[]' --timeout 2000 <<'PY'
def spin():
    while True:
        pass
PY

echo ""
echo "=== 3. 内存超限：cgroup OOM ==="
run_case hog '[]' --timeout 15000 <<'PY'
def hog():
    keep = []
    for i in range(60):
        b = bytearray(10 * 1024 * 1024)
        for j in range(0, len(b), 4096):
            b[j] = 1
        keep.append(b)
    return len(keep)
PY

echo ""
echo "=== 4. fork 炸弹：pids.max 限制 ==="
run_case bomb '[]' --timeout 8000 <<'PY'
import os, time
def bomb():
    n = 0
    try:
        while True:
            if os.fork() == 0:
                time.sleep(5)
                os._exit(0)
            n += 1
    except OSError as e:
        return {'forks': n, 'errno': e.errno, 'strerror': e.strerror}
PY

echo ""
echo "=== 5. 网络：无网卡、连不出去 ==="
run_case net '[]' --timeout 8000 <<'PY'
import socket
def net():
    r = {}
    try:
        r['ifaces'] = [n for _, n in socket.if_nameindex()]
    except Exception as e:
        r['ifaces'] = 'ERR ' + type(e).__name__
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(2)
        s.connect(('1.1.1.1', 53))
        s.close()
        r['connect'] = 'CONNECTED'
    except Exception as e:
        r['connect'] = type(e).__name__ + ': ' + str(e)[:60]
    return r
PY

echo ""
echo "=== 6. PID namespace：自己是 1 ==="
run_case pidns '[]' --timeout 8000 <<'PY'
import os
def pidns():
    pids = [p for p in os.listdir('/proc') if p.isdigit()]
    return {'self_pid': os.getpid(), 'self_ppid': os.getppid(),
            'visible': sorted(pids, key=int)}
PY

echo ""
echo "=== 7. 正常程序：退出码 / 输出 / CPU / 峰值内存 ==="
run_case add '[1,2]' --timeout 5000 <<'PY'
def add(a, b):
    return a + b
PY

echo ""
echo "=== 8. 回归：异常要能返回而不是崩掉 ==="
run_case avg '[[]]' --timeout 5000 <<'PY'
def avg(items):
    return sum(items) / len(items)
PY

echo ""
echo "=== 9. 文件大小限制：RLIMIT_FSIZE 16MB，写 /tmp 超限应 EFBIG ==="
run_case bigfile '[]' --timeout 15000 <<'PY'
import os
def bigfile():
    n = 0
    try:
        with open('/tmp/big', 'wb') as f:
            while n < 64 * 1024 * 1024:
                f.write(b'\0' * (1024 * 1024))
                n += 1024 * 1024
    except OSError as e:
        return {'written_mb': n // (1024 * 1024), 'errno': e.errno, 'strerror': e.strerror,
                'on_disk_kb': os.path.getsize('/tmp/big') // 1024}
    return {'written_mb': n // (1024 * 1024), 'errno': None}
PY

echo ""
echo "=== 10. 文件大小限制：对宿主 bind 的 /work 同样生效 ==="
run_case bigfile_work '[]' --timeout 15000 <<'PY'
import os
def bigfile_work():
    try:
        with open('/work/big', 'wb') as f:
            f.write(b'\0' * (40 * 1024 * 1024))
    except OSError as e:
        return {'errno': e.errno, 'strerror': e.strerror,
                'on_disk_kb': os.path.getsize('/work/big') // 1024}
    return {'errno': None, 'on_disk_kb': os.path.getsize('/work/big') // 1024}
PY

echo ""
echo "=== 11. 权限收口：CapEff/CapPrm 为 0，只剩 0/1/2 三个 fd ==="
echo "    （sandbox_error 应为 null：root 下 cgroup 可用）"
run_case capfd '[]' --timeout 8000 <<'PY'
import os
def capfd():
    caps = {}
    with open('/proc/self/status') as f:
        for line in f:
            k = line.split(':')[0]
            if k in ('CapEff', 'CapPrm', 'NoNewPrivs'):
                caps[k] = line.split(':')[1].strip()
    fds = []
    for x in os.listdir('/proc/self/fd'):
        try:
            os.readlink('/proc/self/fd/' + x)
            fds.append(int(x))
        except OSError:
            pass  # 这一条是 listdir 自己临时打开的目录 fd
    return {'caps': caps, 'fds': sorted(fds)}
PY
