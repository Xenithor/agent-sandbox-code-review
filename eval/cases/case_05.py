import sqlite3


def init_db(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT, role TEXT)")
    conn.commit()


def find_user(conn, name):
    query = "SELECT id, name, role FROM users WHERE name = '" + name + "'"
    return conn.execute(query).fetchone()


def find_users_by_role(conn, role):
    return conn.execute("SELECT id, name FROM users WHERE role = ?", (role,)).fetchall()


def delete_user(conn, name):
    conn.execute(f"DELETE FROM users WHERE name = '{name}'")
    conn.commit()
