"""任务表的连接与建表。"""
import os

import psycopg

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


def connect():
    return psycopg.connect(DSN, autocommit=False)


def init_schema():
    with connect() as conn:
        conn.execute(TABLE_SQL)
        conn.execute(INDEX_SQL)
