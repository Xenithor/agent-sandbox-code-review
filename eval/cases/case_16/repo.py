"""订单持久化。"""
import sqlite3


def connect():
    return sqlite3.connect("shop.db")


def insert_order(conn, user_id, amount):
    conn.execute(
        "INSERT INTO orders (user_id, amount) VALUES (?, ?)",
        (user_id, amount),
    )
    conn.commit()
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def insert_items(conn, order_id, items):
    for item in items:
        conn.execute(
            "INSERT INTO order_items (order_id, product_id, qty) VALUES (?, ?, ?)",
            (order_id, item["product_id"], item["qty"]),
        )
    conn.commit()
