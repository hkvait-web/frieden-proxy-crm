"""Pure business calculations shared by invoices, payments and service reports."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from calendar import monthrange
from datetime import date

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value) -> Decimal:
    try:
        result = Decimal(str(value if value not in (None, "") else "0").replace(",", "").strip())
    except (InvalidOperation, ValueError):
        raise ValueError("Enter a valid monetary amount.")
    if not result.is_finite() or result < 0:
        raise ValueError("Amounts must be finite and cannot be negative.")
    return result.quantize(CENT, rounding=ROUND_HALF_UP)


def calculate_discount(subtotal, discount_type="fixed", discount_value=0) -> Decimal:
    subtotal = money(subtotal)
    value = money(discount_value)
    discount_type = (discount_type or "fixed").strip().lower()
    if discount_type == "percent":
        if value > Decimal("100"):
            raise ValueError("Percentage discount cannot exceed 100%.")
        return (subtotal * value / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
    if discount_type != "fixed":
        raise ValueError("Select a percentage or fixed discount.")
    if value > subtotal:
        raise ValueError("Fixed discount cannot exceed the invoice subtotal.")
    return value


def invoice_balance(subtotal, discount, advance, recorded_payments=0) -> Decimal:
    subtotal, discount, advance, recorded_payments = map(money, (subtotal, discount, advance, recorded_payments))
    due = subtotal - discount - advance - recorded_payments
    if due < ZERO:
        raise ValueError("Payments cannot exceed the invoice total.")
    return due.quantize(CENT)


def add_calendar_months(source_date: date, months: int) -> date:
    """Add calendar months while clamping month-end dates (31 Jan -> 28 Feb)."""
    if not isinstance(source_date, date) or isinstance(months, bool) or int(months) < 0:
        raise ValueError("Provide a valid date and non-negative month interval.")
    if int(months) == 0:
        return source_date
    month_index = source_date.month - 1 + int(months)
    year = source_date.year + month_index // 12
    month = month_index % 12 + 1
    day = min(source_date.day, monthrange(year, month)[1])
    return date(year, month, day)


def next_service_date(from_date: date, frequency: str):
    """Return the next recurring visit date; on-call contracts are unscheduled."""
    month_interval = {
        "Monthly": 1,
        "Bi-Monthly": 2,
        "Quarterly": 3,
        "Half-Yearly": 6,
        "Annually": 12,
    }.get((frequency or "").strip())
    return add_calendar_months(from_date, month_interval) if month_interval else None


def invoice_total_paid(advance_amount, additional_payments, advance_receipts=0) -> Decimal:
    """Count advance once, supporting both legacy invoices and receipt-backed advances."""
    advance_amount = money(advance_amount)
    additional_payments = money(additional_payments)
    advance_receipts = money(advance_receipts)
    advance = advance_receipts if advance_receipts > ZERO else advance_amount
    return (advance + additional_payments).quantize(CENT, rounding=ROUND_HALF_UP)


def stock_balance_after(current_qty, movement_qty, movement_type):
    """Calculate stock after a validated inventory movement."""
    current = Decimal(str(current_qty or "0"))
    quantity = Decimal(str(movement_qty or "0"))
    if not current.is_finite() or not quantity.is_finite() or current < 0 or quantity <= 0:
        raise ValueError("Stock and movement quantities must be finite; movement quantity must be positive.")
    movement_type = (movement_type or "").strip()
    if movement_type in {"Receipt", "Return", "Adjustment In", "Opening"}:
        return (current + quantity).quantize(Decimal("0.001"))
    if movement_type in {"Issue", "Adjustment Out"}:
        if quantity > current:
            raise ValueError("Insufficient stock for this movement.")
        return (current - quantity).quantize(Decimal("0.001"))
    raise ValueError("Unknown stock movement type.")


def weighted_average_cost(current_qty, current_cost, received_qty, received_cost):
    """Return weighted-average unit cost after a stock receipt."""
    current = Decimal(str(current_qty or "0"))
    old_cost = Decimal(str(current_cost or "0"))
    received = Decimal(str(received_qty or "0"))
    new_cost = Decimal(str(received_cost or "0"))
    if min(current, old_cost, received, new_cost) < 0 or not all(v.is_finite() for v in (current, old_cost, received, new_cost)):
        raise ValueError("Stock quantities and costs must be finite and non-negative.")
    if received <= 0:
        raise ValueError("Received quantity must be greater than zero.")
    total_qty = current + received
    if total_qty <= 0:
        return Decimal("0.00")
    total_value = current * old_cost + received * new_cost
    return (total_value / total_qty).quantize(CENT, rounding=ROUND_HALF_UP)


def project_profitability(project_value, cost_values):
    """Return value, recorded costs, gross profit and margin for one currency."""
    value = money(project_value)
    costs = sum((money(item) for item in cost_values), ZERO)
    profit = (value - costs).quantize(CENT, rounding=ROUND_HALF_UP)
    margin = (profit / value * Decimal("100")) if value > ZERO else None
    return {"revenue": value, "cost": costs, "profit": profit, "margin": margin}
