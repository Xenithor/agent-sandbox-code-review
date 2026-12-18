#!/bin/bash
# 第 3 步验证：pivot_root 之后文件系统是否与宿主隔离
cd "$(dirname "$0")/.." || exit 1

echo "=== 1. 换根效果：/ 下有什么，宿主目录是否可见 ==="
cat > /tmp/t_fs.py <<'PY'
import os
def probe():
    r = {}
    r['cwd'] = os.getcwd()
    r['root_listing'] = sorted(os.listdir('/'))
    r['see_etc_passwd'] = os.path.exists('/etc/passwd')
    r['see_home'] = os.path.exists('/home')
    r['see_root'] = os.path.exists('/root')
    r['see_review'] = os.path.exists('/home/xh/review')
    r['python3'] = os.path.exists('/usr/bin/python3')
    return r
PY
./sandbox --code-file /tmp/t_fs.py --func probe --args '[]' --timeout 5000

echo ""
echo "=== 2. 写权限：哪里能写，哪里不能 ==="
cat > /tmp/t_write.py <<'PY'
import os
def probe():
    r = {}
    targets = {'/etc/passwd': 'etc', '/usr/bin/x': 'usr',
               '/work/probe.txt': 'work', '/tmp/probe.txt': 'tmp',
               '/home/xh/evil.txt': 'home'}
    for path, name in targets.items():
        try:
            with open(path, 'w') as f:
                f.write('x')
            r[name] = 'WRITABLE'
        except Exception as e:
            r[name] = type(e).__name__
    return r
PY
./sandbox --code-file /tmp/t_write.py --func probe --args '[]' --timeout 5000

echo ""
echo "=== 3. 回归：正常计算 ==="
cat > /tmp/t_add.py <<'PY'
def add(a, b):
    return a + b
PY
./sandbox --code-file /tmp/t_add.py --func add --args '[1,2]' --timeout 5000

echo ""
echo "=== 4. 回归：异常返回 ==="
cat > /tmp/t_div.py <<'PY'
def avg(items):
    return sum(items) / len(items)
PY
./sandbox --code-file /tmp/t_div.py --func avg --args '[[]]' --timeout 5000

echo ""
echo "=== 5. 回归：超时 ==="
cat > /tmp/t_loop.py <<'PY'
def spin():
    while True:
        pass
PY
./sandbox --code-file /tmp/t_loop.py --func spin --args '[]' --timeout 2000

echo ""
echo "=== 6. 回归：网络仍然断开 ==="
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
        return type(e).__name__
PY
./sandbox --code-file /tmp/t_net.py --func probe --args '[]' --timeout 8000
