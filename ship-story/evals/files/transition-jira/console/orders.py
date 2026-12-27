"""Order exports for the admin console."""


def order_rows(orders):
    """Return one dict per order, ready to serialise."""
    return [
        {"id": order["id"], "customer": order["customer"], "amount_cents": order["amount_cents"]}
        for order in orders
    ]
