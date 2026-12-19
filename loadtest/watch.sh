#!/bin/bash
# 实时监视沙箱服务：活跃连接、沙箱进程数、服务内存、cgroup 残留、系统负载
# 用法：bash loadtest/watch.sh [间隔秒数]
SOCK=${SOCK:-/home/xh/run/sandbox.sock}
INTERVAL=${1:-1}

while true; do
    ts=$(date +%H:%M:%S)
    conns=$(ss -x 2>/dev/null | grep -c "$SOCK")
    sb=$(pgrep -c -x sandbox 2>/dev/null || true)
    pid=$(pgrep -f "service.py" | head -1)
    mem=$(ps -o rss= -p "$pid" 2>/dev/null | awk '{printf "%.0f", $1/1024}')
    cg=$(ls -d /sys/fs/cgroup/sandbox/sb-* 2>/dev/null | wc -l)
    load=$(cut -d' ' -f1-3 /proc/loadavg)
    printf '%s  连接=%-4s 沙箱进程=%-3s 服务内存=%-5sMB cgroup残留=%-3s 负载=%s\n' \
        "$ts" "$conns" "${sb:-0}" "${mem:-0}" "$cg" "$load"
    sleep "$INTERVAL"
done
