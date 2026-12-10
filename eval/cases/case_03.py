import sqlite3


class Cache:
    def __init__(self, db_path):
        self.conn = sqlite3.connect(db_path)

    def get(self, key):
        cursor = self.conn.cursor()
        cursor.execute("SELECT value FROM cache WHERE key = ?", (key,))
        row = cursor.fetchone()
        return row[0] if row else None

    def put(self, key, value):
        cursor = self.conn.cursor()
        cursor.execute("INSERT INTO cache VALUES (?, ?)", (key, value))
        self.conn.commit()

    def dump(self, path):
        cursor = self.conn.cursor()
        cursor.execute("SELECT key, value FROM cache")
        out = open(path, "w", encoding="utf-8")
        for key, value in cursor:
            out.write(f"{key}={value}\n")
        out.close()


def safe_divide(a, b):
    try:
        return a / b
    except Exception:
        return None
