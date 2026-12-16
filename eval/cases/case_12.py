"""配置加载与订单导入。"""
import json


def load_config(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def import_orders(path):
    orders = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                orders.append(json.loads(line))
            except ValueError:
                continue
    return orders


def save_orders(path, orders):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(orders, f)
    except OSError as exc:
        print(f"保存失败: {exc}")
