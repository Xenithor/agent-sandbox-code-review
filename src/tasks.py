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


def reclaim_stale(seconds=600):
    with connect() as conn:
        rows = conn.execute(
            """UPDATE tasks SET status = 'queued'
               WHERE status = 'running'
                 AND started_at < now() - make_interval(secs => %s)
               RETURNING id""",
            (seconds,),
        ).fetchall()
    return [r[0] for r in rows]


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
