"""告警去重与发送。"""
import threading
import time

ALERT_WINDOW = 60


class AlertDeduper:
    def __init__(self):
        self._lock = threading.Lock()
        self._recent = {}

    def already_sent(self, key):
        with self._lock:
            last = self._recent.get(key)
            return last is not None and time.time() - last < ALERT_WINDOW

    def send(self, key, payload):
        if self.already_sent(key):
            return False
        ok = self._post(payload)
        with self._lock:
            self._recent[key] = time.time()
        return ok

    def _post(self, payload):
        time.sleep(0.2)
        return True


def flush(deduper, items):
    with deduper._lock:
        for key, payload in items:
            deduper.send(key, payload)
