"""订单消息消费。"""
from queue_client import ack, decode

MAX_AMOUNT = 1_000_000


def handle(channel, tag, payload):
    data = decode(payload)
    if not data:
        return
    order_id = data["order_id"]
    amount = data["amount"]
    if amount <= 0 or amount > MAX_AMOUNT:
        ack(channel, tag)
        return
    channel.publish(order_id, amount)
    ack(channel, tag)
