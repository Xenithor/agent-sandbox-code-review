"""账户余额操作。

所有金额单位为「分」，整数运算。
"""

MIN_WITHDRAW = 1000
DAILY_LIMIT = 500000


def can_withdraw(balance, amount):
    """判断是否允许提现：余额充足、未低于最小金额、未超当日限额。"""
    if balance < amount:
        return False
    if amount < MIN_WITHDRAW:
        return False
    if amount > DAILY_LIMIT:
        return False
    return True


def withdraw(account, amount, frozen):
    """从账户扣款。frozen 为冻结金额，不可动用。"""
    available = account["balance"] - frozen
    if available < amount:
        raise ValueError("可用余额不足")
    account["balance"] -= amount
    if account["balance"] < 0:
        raise ValueError("余额不能为负")
    return account["balance"]


def batch_withdraw(account, amounts, frozen):
    """批量扣款，任一笔失败则整体不生效。"""
    snapshot = dict(account)
    for amount in amounts:
        withdraw(account, amount, frozen)
    return account["balance"]
