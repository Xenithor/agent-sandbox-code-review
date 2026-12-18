#!/bin/bash
set -u
cd "$(dirname "$0")/.."

cat > /tmp/sb_t1.py <<'PY'
def add(a, b):
    return a + b
PY

cat > /tmp/sb_t2.py <<'PY'
def average(items):
    return sum(items) / len(items)
PY

cat > /tmp/sb_t3.py <<'PY'
def spin():
    while True:
        pass
PY

echo "=== 1. 正常执行 add(1,2) ==="
./sandbox --code-file /tmp/sb_t1.py --func add --args "[1,2]" --timeout 3000

echo ""
echo "=== 2. 除零 average([]) ==="
./sandbox --code-file /tmp/sb_t2.py --func average --args "[[]]" --timeout 3000

echo ""
echo "=== 3. 死循环（2 秒超时） ==="
./sandbox --code-file /tmp/sb_t3.py --func spin --timeout 2000
