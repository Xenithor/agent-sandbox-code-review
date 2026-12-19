"""任务入队、领取与回写。"""
from psycopg.types.json import Jsonb

from src.db import connect

CLAIM_SQL = """
UPDATE tasks SET status = 'running', started_at = now(), attempts = attempts + 1
WHERE id = (
    SELECT id FROM tasks
    WHERE status = 'queued'
    ORDER BY id
    FOR UPDATE SKIP LOCKED
    LIMIT 1
)
RETURNING id, kind, payload, attempts
"""

FIELDS = ("id", "kind", "status", "attempts", "result", "error",
          "created_at", "started_at", "finished_at")


def enqueue(kind, payload):
    with connect() as conn:
        row = conn.execute(
            "INSERT INTO tasks (kind, payload) VALUES (%s, %s) RETURNING id",
            (kind, Jsonb(payload)),
        ).fetchone()
    return row[0]


def claim():
    with connect() as conn:
        row = conn.execute(CLAIM_SQL).fetchone()
    if row is None:
        return None
    return {"id": row[0], "kind": row[1], "payload": row[2], "attempts": row[3]}


def finish(task_id, result=None, error=None):
    with connect() as conn:
        conn.execute(
            """UPDATE tasks
               SET status = %s, result = %s, error = %s, finished_at = now()
               WHERE id = %s""",
            ("failed" if error else "done",
             Jsonb(result) if result is not None else None,
             error, task_id),
        )


# 超时后放回队列的次数上限。claim 时 attempts 已自增，所以比的是自增后的值。
MAX_ATTEMPTS = 3


def requeue(task_id, note, max_attempts=MAX_ATTEMPTS):
    """超时任务放回队列；已到重试上限才判 failed。"""
    with connect() as conn:
        row = conn.execute(
            """UPDATE tasks
               SET status = CASE WHEN attempts >= %s THEN 'failed' ELSE 'queued' END,
                   error = %s,
                   started_at = NULL,
                   finished_at = CASE WHEN attempts >= %s THEN now() ELSE NULL END
               WHERE id = %s
               RETURNING status, attempts""",
            (max_attempts, note, max_attempts, task_id),
        ).fetchone()
    return {"status": row[0], "attempts": row[1]}


def reclaim_stale(seconds=600, max_attempts=MAX_ATTEMPTS):
    """回收超时的 running 任务；已到重试上限的判 failed，否则放回队列。

    返回 {"requeued": [...], "failed": [...]}。不检查 attempts 的话，
    worker 反复在同一任务上崩溃会把它无限捞回来。
    """
    with connect() as conn:
        rows = conn.execute(
            """UPDATE tasks
               SET status = CASE WHEN attempts >= %s THEN 'failed' ELSE 'queued' END,
                   error = CASE WHEN attempts >= %s THEN '被回收：已达重试上限' ELSE error END,
                   started_at = NULL,
                   finished_at = CASE WHEN attempts >= %s THEN now() ELSE NULL END
               WHERE status = 'running'
                 AND started_at < now() - make_interval(secs => %s)
               RETURNING id, status""",
            (max_attempts, max_attempts, max_attempts, seconds),
        ).fetchall()
    out = {"requeued": [], "failed": []}
    for tid, status in rows:
        out["requeued" if status == "queued" else "failed"].append(tid)
    return out


def get(task_id):
    with connect() as conn:
        row = conn.execute(
            "SELECT %s FROM tasks WHERE id = %%s" % ", ".join(FIELDS),
            (task_id,),
        ).fetchone()
    return dict(zip(FIELDS, row)) if row else None


def stats():
    with connect() as conn:
        rows = conn.execute("SELECT status, COUNT(*) FROM tasks GROUP BY status").fetchall()
    return {r[0]: r[1] for r in rows}
