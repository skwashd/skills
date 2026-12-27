from console.orders import order_rows


def test_order_rows_keeps_one_row_per_order():
    orders = [{"id": 1, "customer": "Acme", "amount_cents": 1250, "notes": "x"}]
    assert order_rows(orders) == [{"id": 1, "customer": "Acme", "amount_cents": 1250}]
