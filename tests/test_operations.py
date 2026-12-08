from decimal import Decimal
import pytest

from datetime import date
from operations import (money, calculate_discount, invoice_balance, invoice_total_paid,
                        add_calendar_months, next_service_date)


def test_money_rounds_to_two_decimal_places():
    assert money("1,234.567") == Decimal("1234.57")
    assert money(12) == Decimal("12.00")


@pytest.mark.parametrize("value", ["not-a-number", "NaN", "Infinity", "-1"])
def test_money_rejects_invalid_or_negative_amounts(value):
    with pytest.raises(ValueError):
        money(value)


def test_percentage_discount_is_calculated_from_subtotal():
    assert calculate_discount("192500", "percent", "10") == Decimal("19250.00")


def test_fixed_discount_is_retained_as_entered():
    assert calculate_discount("192500", "fixed", "80000") == Decimal("80000.00")


@pytest.mark.parametrize("subtotal,kind,value", [
    ("100", "percent", "101"),
    ("100", "fixed", "101"),
    ("100", "unknown", "1"),
])
def test_discount_validation(subtotal, kind, value):
    with pytest.raises(ValueError):
        calculate_discount(subtotal, kind, value)


def test_invoice_balance_includes_discount_advance_and_recorded_payments():
    assert invoice_balance("192500", "80000", "95000", "0") == Decimal("17500.00")
    assert invoice_balance("192500", "19250", "50000", "25000") == Decimal("98250.00")


def test_invoice_balance_rejects_overpayment():
    with pytest.raises(ValueError):
        invoice_balance("100", "0", "50", "51")


def test_invoice_total_paid_counts_legacy_advance_when_no_advance_receipt_exists():
    assert invoice_total_paid("95000", "25000", "0") == Decimal("120000.00")


def test_invoice_total_paid_does_not_double_count_receipt_backed_advance():
    assert invoice_total_paid("95000", "25000", "95000") == Decimal("120000.00")


def test_calendar_month_addition_clamps_month_end_and_handles_leap_year():
    assert add_calendar_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_calendar_months(date(2024, 1, 31), 1) == date(2024, 2, 29)


@pytest.mark.parametrize("frequency,expected", [
    ("Monthly", date(2026, 2, 28)),
    ("Bi-Monthly", date(2026, 3, 31)),
    ("Quarterly", date(2026, 4, 30)),
    ("Half-Yearly", date(2026, 7, 31)),
    ("Annually", date(2027, 1, 31)),
    ("On Call", None),
])
def test_service_frequency_calculates_correct_next_visit(frequency, expected):
    assert next_service_date(date(2026, 1, 31), frequency) == expected


def test_service_contract_on_call_does_not_generate_automatic_visit():
    assert next_service_date(date(2026, 1, 1), "On Call") is None


def test_stock_receipt_and_return_increase_available_quantity():
    from operations import stock_balance_after
    assert stock_balance_after("10", "2.5", "Receipt") == Decimal("12.500")
    assert stock_balance_after("10", "1", "Return") == Decimal("11.000")


def test_stock_issue_and_adjustment_reduce_available_quantity():
    from operations import stock_balance_after
    assert stock_balance_after("10", "2.25", "Issue") == Decimal("7.750")
    assert stock_balance_after("10", "1", "Adjustment Out") == Decimal("9.000")


def test_stock_movement_rejects_insufficient_or_invalid_quantity():
    from operations import stock_balance_after
    with pytest.raises(ValueError):
        stock_balance_after("2", "3", "Issue")
    with pytest.raises(ValueError):
        stock_balance_after("2", "0", "Receipt")
    with pytest.raises(ValueError):
        stock_balance_after("2", "1", "Unknown")


def test_weighted_average_cost_after_stock_receipt():
    from operations import weighted_average_cost
    assert weighted_average_cost("10", "100", "10", "200") == Decimal("150.00")
    assert weighted_average_cost("0", "0", "5", "250") == Decimal("250.00")


def test_project_profitability_calculates_gross_profit_and_margin():
    from operations import project_profitability
    result = project_profitability("1500000", ["700000", "150000", "50000"])
    assert result["revenue"] == Decimal("1500000.00")
    assert result["cost"] == Decimal("900000.00")
    assert result["profit"] == Decimal("600000.00")
    assert result["margin"] == Decimal("40")


def test_zero_revenue_project_has_no_divide_by_zero_margin():
    from operations import project_profitability
    result = project_profitability("0", ["100"])
    assert result["profit"] == Decimal("-100.00")
    assert result["margin"] is None
