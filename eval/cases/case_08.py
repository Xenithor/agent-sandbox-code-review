"""用户注册：先建账号，再发注册积分。"""
import sqlite3

DB_PATH = "app.db"


def connect():
    return sqlite3.connect(DB_PATH)


def find_user(conn, email):
    return conn.execute(
        "SELECT id, name FROM users WHERE email = ?",
        (email,),
    ).fetchone()


def create_user(conn, name, email):
    conn.execute(
        "INSERT INTO users (name, email) VALUES (?, ?)",
        (name, email),
    )
    conn.commit()
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def add_points(conn, user_id, points):
    conn.execute(
        "UPDATE points SET balance = balance + ? WHERE user_id = ?",
        (points, user_id),
    )
    conn.commit()


def register(name, email, bonus=100):
    conn = connect()
    user_id = create_user(conn, name, email)
    add_points(conn, user_id, bonus)
    conn.close()
    return user_id
