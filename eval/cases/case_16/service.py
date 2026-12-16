"""下单服务。"""
from repo import connect, insert_items, insert_order


def place_order(user_id, items):
    conn = connect()
    try:
        amount = 0.0
        for item in items:
            amount += item["price"] * item["qty"]
        order_id = insert_order(conn, user_id, amount)
        insert_items(conn, order_id, items)
        return order_id
    finally:
        conn.close()
