"""任务表的连接池与建表。"""
import os
from contextlib import contextmanager

import psycopg  # noqa: F401  保留以便外部 from src.db import connect 的调用方无感
from psycopg_pool import ConnectionPool

DSN = os.getenv("DATABASE_URL", "postgresql://review@127.0.0.1:5434/review")

TABLE_SQL = """
CREATE TABLE IF NOT EXISTS tasks (
  id          BIGSERIAL PRIMARY KEY,
  kind        TEXT NOT NULL,
  payload     JSONB NOT NULL,
  status      TEXT NOT NULL DEFAULT 'queued',
  attempts    INT NOT NULL DEFAULT 0,
  result      JSONB,
  error       TEXT,
  created_at  TIMESTAMPTZ DEFAULT now(),
  started_at  TIMESTAMPTZ,
  finished_at TIMESTAMPTZ
)
"""

INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_tasks_queued ON tasks (id) WHERE status = 'queued'
"""

_pool = None


def _get_pool():
    global _pool
    # 每个请求新连一次在并发下会打满 max_connections（实测 300 并发出现
    # "sorry, too many clients already"，吞吐卡在约 53 QPS）
    if _pool is None:
        _pool = ConnectionPool(
            DSN,
            min_size=1,
            max_size=8,
            timeout=5,
            kwargs={"autocommit": False},
            open=True,
        )
    return _pool


@contextmanager
def connect():
    with _get_pool().connection() as conn:
        yield conn


def init_schema():
    with connect() as conn:
        conn.execute(TABLE_SQL)
        conn.execute(INDEX_SQL)
