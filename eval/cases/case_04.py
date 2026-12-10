import threading


class Counter:
    def __init__(self):
        self.value = 0
        self.lock = threading.Lock()

    def increment(self):
        with self.lock:
            self.value += 1


class Stats:
    def __init__(self):
        self.total = 0
        self.count = 0

    def record(self, value):
        self.total += value
        self.count += 1

    def average(self):
        if self.count == 0:
            return 0
        return self.total / self.count


def run_parallel(stats, values, workers=4):
    threads = [threading.Thread(target=stats.record, args=(v,)) for v in values]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return stats.average()
