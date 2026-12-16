"""任务出队与应答。"""
import json


def decode(payload):
    try:
        return json.loads(payload)
    except ValueError:
        return {}


def ack(channel, tag):
    channel.basic_ack(delivery_tag=tag)


def nack(channel, tag, requeue=True):
    channel.basic_nack(delivery_tag=tag, requeue=requeue)
