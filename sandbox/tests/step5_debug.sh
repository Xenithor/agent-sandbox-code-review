#!/bin/bash
# 对比 uid 映射：nobody(65534) vs 真 root(0)，看 /tmp 与 /proc 是否恢复
cd "$(dirname "$0")/.." || exit 1

PROBE='
import os

def try_write(path):
    try:
        with open(path, "w") as f:
            f.write("x")
        return "ok"
    except OSError as e:
        return "FAIL errno=%s(%s)" % (e.errno, e.strerror)

def probe():
    r = {}
    r["uid"] = os.getuid()
    try:
        r["tmp_mode"] = oct(os.stat("/tmp").st_mode)
        r["tmp_uid"] = os.stat("/tmp").st_uid
    except OSError as e:
        r["tmp"] = "FAIL %s" % e
    r["write_tmp"] = try_write("/tmp/px.txt")
    r["write_work"] = try_write("/work/pw.txt")
    try:
        with open("/proc/self/status") as f:
            r["proc_ok"] = True
    except OSError as e:
        r["proc_ok"] = "FAIL errno=%s" % e.errno
    try:
        st = os.stat("/work")
        r["work_ino"] = st.st_ino
    except OSError as e:
        r["work_ino"] = "FAIL"
    return r
'

run() {
    local label="$1"; shift
    local f
    f=$(mktemp /tmp/sbx-XXXXXX.py)
    printf '%s' "$PROBE" > "$f"
    echo "=== $label ==="
    ./sandbox --code-file "$f" --func probe --args '[]' --timeout 8000 "$@"
    echo ""
    rm -f "$f"
}

run "A. 默认：uid 0 -> nobody(65534)"              --no-seccomp
run "B. --uid-root：uid 0 -> 真 root(0)"          --no-seccomp --uid-root
run "C. --uid-root + seccomp 全开"                --uid-root
