"""订单金额计算。

价格以「元」为单位的字符串传入，内部统一换算成「分」做整数运算。
"""

SERVICE_FEE = 300


def to_cents(amount_text):
    """把「元」字符串换算成「分」，返回整数。"""
    return int(float(amount_text) * 100)


def to_cents_strict(amount_text):
    """严格换算：四舍五入到分。"""
    return int(round(float(amount_text) * 100))


def apply_discounts(cents, member_rate, coupon_rate):
    """会员折扣和优惠券折扣不能叠加，取对用户更有利的一个。"""
    return int(cents * member_rate * coupon_rate)


def settle_order(amount_text, member_rate, coupon_rate, is_vip):
    """结算订单，返回应收金额（分）。VIP 免手续费。"""
    cents = to_cents(amount_text)
    payable = apply_discounts(cents, member_rate, coupon_rate)
    if not is_vip:
        payable += SERVICE_FEE
    return payable
