"""事件存储与埋点。

设计目标：
1. 零外部依赖，SQLite 单文件即可
2. 与框架无关，LangGraph / LangChain / 手写循环都能用
3. append-only，每条事件独立提交，进程崩溃不丢前序记录
4. 超长字段截断并标记，避免一条检索结果撑爆库

典型用法：
    store = EventStore("events.db")
    tracer = Tracer(store, session_id)
    tracer.user_input("杭州天气怎么样")
    with tracer.tool("get_weather", {"city": "杭州"}) as slot:
        slot["result"] = get_weather("杭州")
    tracer.model_decision("杭州今天晴，24℃", tool_calls=[])
    store.close()
"""

import json
import sqlite3
import threading
import time
from contextlib import contextmanager

MAX_PAYLOAD_BYTES = 2048

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL,
  seq        INTEGER NOT NULL,
  type       TEXT NOT NULL,
  source     TEXT NOT NULL,
  name       TEXT,
  args       TEXT,
  result     TEXT,
  latency_ms INTEGER,
  tokens     TEXT,
  error      TEXT,
  truncated  INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  UNIQUE (session_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_events_session ON events (session_id, seq);
"""

VALID_TYPES = (
    "user_input",
    "model_decision",
    "tool_call",
    "tool_result",
    "approval",
    "error",
    "node",
)


def _dump(value):
    """把任意值转成可存的字符串。返回 (文本或 None, 是否截断)。"""
    if value is None:
        return None, False

    if isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, ensure_ascii=False, default=str)

    raw = text.encode("utf-8")
    if len(raw) > MAX_PAYLOAD_BYTES:
        clipped = raw[:MAX_PAYLOAD_BYTES].decode("utf-8", errors="ignore")
        return json.dumps(
            {"truncated": True, "text": clipped}, ensure_ascii=False
        ), True
    return text, False


def _load(text):
    """读回来：能解析成对象就返回对象，否则原样返回字符串。"""
    if text is None:
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return text


class EventStore:
    """SQLite 事件仓库。线程安全（进程内），跨进程靠唯一约束兜底。"""

    def __init__(self, path="events.db"):
        self.path = str(path)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        self._db.commit()

    def close(self):
        self._db.close()

    # ---------- 写入 ----------

    def log(self, session_id, event_type, source="system", name=None,
            args=None, result=None, latency_ms=None, tokens=None, error=None):
        """追加一条事件，返回该会话内的 seq。"""
        if event_type not in VALID_TYPES:
            raise ValueError(
                "未知事件类型: %s（可选: %s）" % (event_type, ", ".join(VALID_TYPES))
            )

        args_text, a_trunc = _dump(args)
        result_text, r_trunc = _dump(result)
        tokens_text, t_trunc = _dump(tokens)

        with self._lock:
            row = self._db.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM events WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            seq = int(row[0])
            self._db.execute(
                """
                INSERT INTO events
                  (session_id, seq, type, source, name, args, result,
                   latency_ms, tokens, error, truncated, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id, seq, event_type, source, name,
                    args_text, result_text, latency_ms, tokens_text, error,
                    int(a_trunc or r_trunc or t_trunc), time.time(),
                ),
            )
            self._db.commit()
        return seq

    # ---------- 读取 ----------

    def events(self, session_id):
        rows = self._db.execute(
            "SELECT * FROM events WHERE session_id = ? ORDER BY seq",
            (session_id,),
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def sessions(self, limit=200):
        rows = self._db.execute(
            """
            SELECT session_id,
                   COUNT(*) AS steps,
                   MIN(created_at) AS started_at,
                   MAX(created_at) AS ended_at,
                   SUM(CASE WHEN type = 'tool_call' THEN 1 ELSE 0 END) AS tool_calls,
                   SUM(CASE WHEN error IS NOT NULL AND error <> '' THEN 1 ELSE 0 END) AS errors
            FROM events
            GROUP BY session_id
            ORDER BY ended_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def stats(self):
        row = self._db.execute(
            """
            SELECT COUNT(DISTINCT session_id) AS sessions,
                   COUNT(*) AS events,
                   SUM(CASE WHEN error IS NOT NULL AND error <> '' THEN 1 ELSE 0 END) AS errors
            FROM events
            """
        ).fetchone()
        sessions = row["sessions"] or 0
        events = row["events"] or 0
        return {
            "sessions": sessions,
            "events": events,
            "errors": row["errors"] or 0,
            "avg_steps": round(events / sessions, 2) if sessions else 0,
        }

    # ---------- 导出 ----------

    def export_jsonl(self, path, session_id=None):
        """导出为 JSONL，便于跨项目分享或做离线分析。"""
        sql = "SELECT * FROM events"
        params = ()
        if session_id:
            sql += " WHERE session_id = ?"
            params = (session_id,)
        sql += " ORDER BY session_id, seq"

        with open(path, "w", encoding="utf-8") as fh:
            for row in self._db.execute(sql, params):
                fh.write(json.dumps(self._row_to_dict(row), ensure_ascii=False) + "\n")

    @staticmethod
    def _row_to_dict(row):
        item = dict(row)
        for key in ("args", "result", "tokens"):
            item[key] = _load(item.get(key))
        item["truncated"] = bool(item.get("truncated"))
        return item


class Tracer:
    """按会话记录 Agent 执行步骤。所有方法都不会抛业务异常。"""

    def __init__(self, store, session_id, actor=None):
        self.store = store
        self.session_id = session_id
        self.actor = actor

    def log(self, event_type, **kwargs):
        return self.store.log(self.session_id, event_type, **kwargs)

    def user_input(self, text):
        return self.log("user_input", source="user", result={"text": text})

    def model_decision(self, content, tool_calls=None, latency_ms=None,
                       tokens=None, name=None):
        return self.log(
            "model_decision", source="agent", name=name,
            result={"content": content, "tool_calls": tool_calls or []},
            latency_ms=latency_ms, tokens=tokens,
        )

    def approval(self, name, args=None, decision=None, note=None):
        return self.log(
            "approval", source="human", name=name, args=args,
            result={"decision": decision, "note": note},
        )

    def error(self, exc):
        message = exc if isinstance(exc, str) else "%s: %s" % (type(exc).__name__, exc)
        return self.log("error", source="system", error=message)

    def node(self, name, message=None):
        return self.log("node", source="agent", name=name, result={"message": message})

    @contextmanager
    def tool(self, name, args=None):
        """包住一次工具执行，自动记录 tool_call / tool_result。

        用法：
            with tracer.tool("calculate", {"expression": "1+1"}) as slot:
                slot["result"] = calculate("1+1")
        """
        self.log("tool_call", source="agent", name=name, args=args)
        slot = {"result": None}
        started = time.perf_counter()
        try:
            yield slot
        except Exception as exc:
            self.log(
                "tool_result", source="tool", name=name,
                latency_ms=int((time.perf_counter() - started) * 1000),
                error="%s: %s" % (type(exc).__name__, exc),
            )
            raise
        else:
            error = None
            result = slot["result"]
            if isinstance(result, dict) and result.get("error"):
                error = str(result["error"])
            self.log(
                "tool_result", source="tool", name=name, result=result,
                latency_ms=int((time.perf_counter() - started) * 1000),
                error=error,
            )


def read_jsonl(path):
    """读取导出的 JSONL，返回 {session_id: [事件...]}。"""
    grouped = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            grouped.setdefault(item["session_id"], []).append(item)
    for items in grouped.values():
        items.sort(key=lambda e: e["seq"])
    return grouped
