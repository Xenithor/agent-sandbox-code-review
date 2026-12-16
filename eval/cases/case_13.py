"""购物车结算、订单落库与对账。"""


def effective_rate(coupon_rate, member_rate):
    return coupon_rate * member_rate


def money(value):
    return round(value, 2)


class Cart:
    def __init__(self):
        self.items = []

    def add(self, product_id, qty, unit_price):
        self.items.append(
            {"product_id": product_id, "qty": qty, "unit_price": unit_price}
        )

    def remove(self, product_id):
        self.items = [i for i in self.items if i["product_id"] != product_id]

    def total(self):
        amount = 0.0
        for item in self.items:
            amount += item["unit_price"] * item["qty"]
        return amount

    def summary(self):
        return {"count": len(self.items), "amount": self.total()}


class OrderRepository:
    def __init__(self, conn):
        self.conn = conn

    def save(self, user_id, amount, items):
        self.conn.execute(
            "INSERT INTO orders (user_id, amount) VALUES (?, ?)",
            (user_id, amount),
        )
        self.conn.commit()
        order_id = self.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        for item in items:
            self.conn.execute(
                "INSERT INTO order_items (order_id, product_id, qty, unit_price) "
                "VALUES (?, ?, ?, ?)",
                (order_id, item["product_id"], item["qty"], item["unit_price"]),
            )
        self.conn.commit()
        return order_id

    def load(self, order_id):
        head = self.conn.execute(
            "SELECT id, user_id, amount FROM orders WHERE id = ?",
            (order_id,),
        ).fetchone()
        lines = self.conn.execute(
            "SELECT product_id, qty, unit_price FROM order_items WHERE order_id = ?",
            (order_id,),
        ).fetchall()
        return {"head": head, "lines": lines}

    def update_amount(self, order_id, amount):
        self.conn.execute(
            "UPDATE orders SET amount = ? WHERE id = ?",
            (amount, order_id),
        )
        self.conn.commit()


class CheckoutService:
    def __init__(self, conn):
        self.repo = OrderRepository(conn)

    def checkout(self, user_id, cart, coupon_rate, member_rate):
        if not cart.items:
            return None
        amount = cart.total()
        rate = effective_rate(coupon_rate, member_rate)
        if rate <= 0 or rate > 1:
            raise ValueError("折扣率非法")
        return self.repo.save(user_id, amount * rate, cart.items)

    def adjust(self, order_id, delta):
        record = self.repo.load(order_id)
        if record["head"] is None:
            return None
        current = record["head"][2]
        target = current + delta
        if target < 0:
            self.repo.update_amount(order_id, 0.0)
        self.repo.update_amount(order_id, target)
        return target


def reconcile(orders, payments):
    mismatched = []
    by_order = {p["order_id"]: p for p in payments}
    for order in orders:
        payment = by_order.get(order["id"])
        if payment is None:
            continue
        if order["amount"] != payment["amount"]:
            mismatched.append(order["id"])
    return mismatched
