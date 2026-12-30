"""payment-service pricing, release 1.4.4: per-line discounts (refactor)."""


def compute_total(items: list[tuple[int, int]], discount_percent: int) -> int:
    """Order total in cents. items: (unit price in cents, quantity)."""
    if not 0 <= discount_percent <= 100:
        raise ValueError("discount must be between 0 and 100")
    subtotal = 0
    discount = 0
    for price, qty in items:
        if price < 0 or qty < 1:
            raise ValueError("invalid line item")
        subtotal += price * qty
        discount += price * qty * discount_percent // 100
    return subtotal - discount
