"""商品接口。"""
from models import build_product


def get_product(conn, product_id):
    row = conn.execute(
        "SELECT id, name, price, stock FROM products WHERE id = ?",
        (product_id,),
    ).fetchone()
    if row is None:
        return None
    product = build_product(row)
    return {
        "id": product.id,
        "name": product.name,
        "price": product.price,
        "stock": row[3],
    }


def list_products(conn):
    rows = conn.execute("SELECT id, name, price, stock FROM products").fetchall()
    return [build_product(row) for row in rows]
