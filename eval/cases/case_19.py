"""分页查询。"""
import sqlite3


def connect():
    return sqlite3.connect("orders.db")


def page_bounds(page, size, total):
    start = (page - 1) * size
    end = start + size
    if end > total:
        end = total
    return start, end


def list_page(conn, page, size, status):
    total = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE status = ?",
        (status,),
    ).fetchone()[0]
    start, end = page_bounds(page, size, total)
    rows = conn.execute(
        "SELECT id, amount FROM orders WHERE status = ? LIMIT ? OFFSET ?",
        (status, end - start, start),
    ).fetchall()
    return {"total": total, "rows": rows, "page": page}


def count_all(conn):
    return conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
