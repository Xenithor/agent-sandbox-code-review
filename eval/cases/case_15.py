"""简单的后台任务队列。"""
import queue
import threading


class TaskQueue:
    def __init__(self, workers=2):
        self._queue = queue.Queue()
        self._workers = []
        self._stop = threading.Event()
        for _ in range(workers):
            t = threading.Thread(target=self._run, daemon=True)
            t.start()
            self._workers.append(t)

    def submit(self, fn, *args, **kwargs):
        self._queue.put((fn, args, kwargs))

    def _run(self):
        while not self._stop.is_set():
            try:
                fn, args, kwargs = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                fn(*args, **kwargs)
            except Exception:
                return
            finally:
                self._queue.task_done()

    def join(self):
        self._queue.join()

    def stop(self):
        self._stop.set()


def process_batch(rows, handler):
    results = []
    for row in rows:
        try:
            results.append(handler(row))
        except Exception as exc:
            results.append({"error": str(exc)})
    return results
