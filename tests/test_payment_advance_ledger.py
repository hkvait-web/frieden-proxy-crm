from pathlib import Path
from datetime import date
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parents[1]
APP_SOURCE = (ROOT / "app.py").read_text(encoding="utf-8")


def test_legacy_advance_backfill_is_versioned_and_skips_existing_advance_receipts():
    assert '"invoice-advance-receipts-v1"' in APP_SOURCE
    assert 'Invoice.advance_payment > 0' in APP_SOURCE
    assert 'invoice_id=legacy_invoice.id, payment_type="Advance"' in APP_SOURCE
    assert 'payment_type="Advance"' in APP_SOURCE
    assert 'advance_receipt.receipt_ref = f"FP/RCPT/' in APP_SOURCE
    assert "the invoice date is used for historical reporting" in APP_SOURCE


def test_new_invoice_creation_records_advance_as_a_payment_receipt():
    create_block = APP_SOURCE.split('def new_invoice():', 1)[1].split('@app.route("/invoices/<int:invoice_id>")', 1)[0]
    assert 'if advance > 0:' in create_block
    assert 'payment_type="Advance"' in create_block
    assert 'db.session.add(advance_receipt)' in create_block
    assert 'advance_receipt.receipt_ref = f"FP/RCPT/' in create_block
    assert 'added to the Payments ledger' in create_block


def test_payment_homepage_summarises_advance_and_other_receipts_separately():
    assert 'active_totals_query = query.filter(Payment.is_reversed.is_(False))' in APP_SOURCE
    assert 'advance_totals = active_totals_query.filter(Payment.payment_type == "Advance")' in APP_SOURCE
    assert 'regular_totals = active_totals_query.filter(Payment.payment_type != "Advance")' in APP_SOURCE
    assert 'receipt_type = request.args.get("type", "").strip()' in APP_SOURCE
    assert 'query = query.filter(Payment.payment_type == receipt_type)' in APP_SOURCE
    template = Environment(loader=FileSystemLoader(ROOT / "templates")).get_template("payments.html")
    base = {
        "current_user": SimpleNamespace(is_authenticated=True, role="management", full_name="Test Manager"),
        "session": {}, "csrf_token": lambda: "csrf", "today": date(2026, 12, 3),
        "current_year": 2026, "clients_count": 1, "role_labels": {"management": "Management"},
        "can_access": lambda _key: True, "get_flashed_messages": lambda **_kwargs: [],
        "url_for": lambda endpoint, **_kwargs: f"/{endpoint}",
        "request": SimpleNamespace(endpoint="payments", args={}),
    }
    client = SimpleNamespace(company_name="ABC Test Company")
    invoice = SimpleNamespace(
        client=client, project_name="CCTV Installation", display_ref="FP/INV/2026/00001",
        currency="LKR",
    )
    advance_payment = SimpleNamespace(
        id=1, receipt_ref="FP/RCPT/2026/00001", payment_date=date(2026, 12, 3),
        invoice=invoice, invoice_id=1, payment_type="Advance", method="Bank transfer",
        reference="DEP-001", amount=50000,
    )
    rendered = template.render(
        **base, payments=[advance_payment], search="", selected_method="", start_date=None, end_date=None,
        totals=[("LKR", 125000)], selected_type="",
        currency_summaries=[{"currency": "LKR", "total": 125000, "advance": 50000, "regular": 75000}],
        can_record=True,
    )
    assert "ADVANCE RECEIVED · LKR" in rendered
    assert "50,000.00" in rendered
    assert "LATER PAYMENTS · LKR" in rendered
    assert "75,000.00" in rendered
    assert 'name="type"' in rendered
    assert "Advance receipts" in rendered
    assert "FP/RCPT/2026/00001" in rendered
    assert "ABC Test Company" in rendered
    assert "Advance" in rendered


def test_invoice_balance_and_total_paid_do_not_double_count_ledger_backed_advance():
    from operations import invoice_balance, invoice_total_paid
    assert invoice_balance("200000", "0", "50000", "0") == 150000
    assert invoice_total_paid("50000", "25000", "50000") == 75000


def test_dashboard_counts_receipts_not_currency_buckets():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    dashboard = (ROOT / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert "collected_month_payment_count = Payment.query.filter(" in source
    assert "collected_month_payment_count=collected_month_payment_count" in source
    assert "Receipts recorded this month" in dashboard


def test_personal_notifications_include_assigned_service_visits():
    assert "assigned_visits = ServiceVisit.query.filter(" in APP_SOURCE
    assert '"Service visit " + state' in APP_SOURCE
    assert 'f"service-visit-{state}:{visit.id}:{today.isoformat()}"' in APP_SOURCE
