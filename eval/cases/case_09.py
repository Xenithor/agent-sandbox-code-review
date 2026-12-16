"""商品查询接口。"""
import sqlite3


def connect():
    return sqlite3.connect("app.db")


def get_product(conn, product_id):
    return conn.execute(
        "SELECT id, name, price, stock, created_at FROM products WHERE id = ?",
        (product_id,),
    ).fetchone()


def list_products(conn, limit=20):
    return conn.execute(
        "SELECT id, name, price FROM products LIMIT ?",
        (limit,),
    ).fetchall()


def list_products_by_category(conn, category):
    return conn.execute(
        "SELECT id, name, price, stock FROM products WHERE category = ?",
        (category,),
    ).fetchall()


def render_product(row):
    pid, name, price, stock, _created = row
    return {"id": pid, "name": name, "price": price, "stock": stock}


def render_card(row):
    pid, name, price = row
    return {"id": pid, "name": name, "price": price}
