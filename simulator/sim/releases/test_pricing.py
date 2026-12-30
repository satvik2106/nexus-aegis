"""payment-service pricing tests. The remediation sandbox runs these against a candidate `pricing.py`."""

import pytest
from pricing import compute_total


def test_single_item_without_discount():
    assert compute_total([(1999, 1)], 0) == 1999


def test_quantity_multiplies_price():
    assert compute_total([(500, 3)], 0) == 1500


def test_discount_applies_to_every_unit():
    assert compute_total([(1000, 3)], 10) == 2700


def test_mixed_basket_with_discount():
    assert compute_total([(1000, 2), (250, 4)], 20) == 2400


def test_full_discount_is_free():
    assert compute_total([(1234, 5)], 100) == 0


@pytest.mark.parametrize("items,discount", [([(100, 0)], 0), ([(-1, 1)], 0), ([(100, 1)], 101)])
def test_invalid_input_is_rejected(items, discount):
    with pytest.raises(ValueError):
        compute_total(items, discount)
