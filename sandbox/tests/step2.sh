#!/bin/bash
# 第 2 步验证：namespace 隔离是否生效
cd "$(dirname "$0")/.." || exit 1

echo "=== 1. PID namespace：自己是不是 pid 1 ==="
cat > /tmp/t_pid.py <<'PY'
import os
def probe():
    pids = [p for p in os.listdir('/proc') if p.isdigit()]
    return {'self_pid': os.getpid(), 'self_ppid': os.getppid(),
            'visible_pids': len(pids), 'sample': sorted(pids, key=int)[:8]}
PY
./sandbox --code-file /tmp/t_pid.py --func probe --args '[]' --timeout 5000

echo ""
echo "=== 2. NET namespace：能不能连外网 ==="
cat > /tmp/t_net.py <<'PY'
import socket
def probe():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(2)
        s.connect(('1.1.1.1', 53))
        s.close()
        return 'CONNECTED'
    except Exception as e:
        return type(e).__name__ + ': ' + str(e)[:60]
PY
./sandbox --code-file /tmp/t_net.py --func probe --args '[]' --timeout 8000

echo ""
echo "=== 3. USER namespace：沙箱内看到的是 root 吗 ==="
cat > /tmp/t_uid.py <<'PY'
import os
def probe():
    return {'uid': os.getuid(), 'gid': os.getgid(),
            'cwd': os.getcwd(), 'uname': os.uname().nodename}
PY
./sandbox --code-file /tmp/t_uid.py --func probe --args '[]' --timeout 5000

echo ""
echo "=== 4. 回归：正常计算不能坏 ==="
cat > /tmp/t_add.py <<'PY'
def add(a, b):
    return a + b
PY
./sandbox --code-file /tmp/t_add.py --func add --args '[1,2]' --timeout 5000

echo ""
echo "=== 5. 回归：异常要能正常返回 ==="
cat > /tmp/t_div.py <<'PY'
def avg(items):
    return sum(items) / len(items)
PY
./sandbox --code-file /tmp/t_div.py --func avg --args '[[]]' --timeout 5000

echo ""
echo "=== 6. 回归：超时仍要能杀掉 ==="
cat > /tmp/t_loop.py <<'PY'
def spin():
    while True:
        pass
PY
./sandbox --code-file /tmp/t_loop.py --func spin --args '[]' --timeout 2000
