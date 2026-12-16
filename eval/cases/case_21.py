"""运行时配置。"""
import json
import threading

DEFAULTS = {"timeout": 30, "retries": 3}


class ConfigStore:
    def __init__(self, path):
        self.path = path
        self._data = dict(DEFAULTS)
        self._lock = threading.Lock()

    def load(self):
        with open(self.path, encoding="utf-8") as f:
            self._data = json.load(f)

    def update(self, values):
        with self._lock:
            self._data.update(values)

    def get(self, key, default=None):
        return self._data.get(key, default)

    def snapshot(self):
        return self._data

    def reset(self):
        self._data = dict(DEFAULTS)

    def merged(self, extra):
        result = dict(self._data)
        result.update(extra)
        return result
