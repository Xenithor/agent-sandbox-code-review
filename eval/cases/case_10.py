"""账户余额操作。"""
import sqlite3


def connect():
    return sqlite3.connect("app.db")


def get_balance(conn, account_no):
    row = conn.execute(
        "SELECT balance FROM accounts WHERE account_no = ?",
        (account_no,),
    ).fetchone()
    return row[0] if row else 0


def update_balance(conn, account_no, balance):
    conn.execute(
        "UPDATE accounts SET balance = ? WHERE account_no = ?",
        (balance, account_no),
    )
    conn.commit()


def transfer(conn, from_no, to_no, amount):
    src = get_balance(conn, from_no)
    dst = get_balance(conn, to_no)
    update_balance(conn, from_no, src - amount)
    update_balance(conn, to_no, dst + amount)
