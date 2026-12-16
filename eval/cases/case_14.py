"""带 TTL 的内存缓存。"""
import threading
import time

DEFAULT_TTL = 300


class TTLCache:
    def __init__(self, ttl=DEFAULT_TTL):
        self.ttl = ttl
        self._data = {}
        self._lock = threading.RLock()

    def get(self, key):
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            value, expire_at = entry
            if time.time() > expire_at:
                del self._data[key]
                return None
            return value

    def set(self, key, value):
        with self._lock:
            self._data[key] = (value, time.time() + self.ttl)

    def get_or_load(self, key, loader):
        cached = self.get(key)
        if cached is not None:
            return cached
        value = loader(key)
        self.set(key, value)
        return value

    def refresh(self, key, loader):
        with self._lock:
            value = loader(key)
            self._data[key] = (value, time.time() + self.ttl)
            return value

    def clear(self):
        self._data.clear()

    def stats(self):
        with self._lock:
            return {"size": len(self._data), "ttl": self.ttl}
