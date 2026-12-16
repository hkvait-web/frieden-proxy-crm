"""End-to-end checks for approvals, one-click invoicing, quick jobs, sales,
purchase orders and the access-control matrix (runs the real Flask app on SQLite)."""
import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
OWNER = ("owner@example.test", "Test-only-owner-passphrase")
STAFF_PW = "StaffPassw0rd-long-1"


@pytest.fixture()
def crm(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("SECRET_KEY", "x" * 40)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/t.db")
    monkeypatch.syspath_prepend(str(ROOT))
    for name in ("app", "permissions", "operations", "relationship_engine", "documents_pdf"):
        sys.modules.pop(name, None)
    module = importlib.import_module("app")
    module.app.config["WTF_CSRF_ENABLED"] = False
    runner = module.app.test_cli_runner()
    migration = runner.invoke(args=["migrate-db"])
    assert migration.exit_code == 0, migration.output
    result = runner.invoke(
        args=["provision-owner", "--email", OWNER[0], "--name", "Pilot Test Owner"],
        input=f"{OWNER[1]}\n{OWNER[1]}\n",
    )
    assert result.exit_code == 0, result.output
    yield module
    sys.modules.pop("app", None)


def signed_in(crm, email, password):
    client = crm.app.test_client()
    assert client.post("/login", data={"email": email, "password": password}).status_code == 302
    return client


def add_user(crm, role, email):
    with crm.app.app_context():
        user = crm.User(full_name=role.title(), email=email, role=role, active=True)
        user.set_password(STAFF_PW)
        crm.db.session.add(user)
        crm.db.session.commit()
        return user.id


def make_accepted_quote(crm, owner):
    with crm.app.app_context():
        client = crm.Client(company_name="Hellmann Mas", contact_name="Mr Atapattu", address="Colombo")
        crm.db.session.add(client)
        crm.db.session.commit()
        client_id = client.id
    r = owner.post("/quotations/new", data={
        "client_id": client_id, "project_name": "CCTV install", "currency": "LKR",
        "item_description[]": ["IP camera", "NVR"], "item_quantity[]": ["4", "1"], "item_unit_price[]": ["25000", "80000"],
        "item_discount_type[]": ["percent", "fixed"], "item_discount_value[]": ["0", "5000"],
    })
    assert r.status_code == 302
    with crm.app.app_context():
        quote_id = crm.Quotation.query.one().id
    assert owner.post(f"/quotations/{quote_id}/submit").status_code == 302
    return quote_id


def test_quotation_flow_with_owner_self_approval_and_one_click_invoice(crm):
    owner = signed_in(crm, *OWNER)
    quote_id = make_accepted_quote(crm, owner)
    # Appears in the Pending approvals tab, and the nav shows it
    page = owner.get("/approvals").get_data(as_text=True)
    assert "CCTV install" in page and "Approve" in page
    # The owner prepared it AND can approve it (previously blocked)
    assert owner.post(f"/quotations/{quote_id}/approve", data={"next": "/approvals"}).status_code == 302
    assert owner.post(f"/quotations/{quote_id}/mark-sent", data={}).status_code == 302
    assert owner.post(f"/quotations/{quote_id}/status", data={"status": "Accepted"}).status_code == 302
    with crm.app.app_context():
        assert crm.db.session.get(crm.Quotation, quote_id).status == "Accepted"
    r = owner.post(f"/quotations/{quote_id}/create-invoice")
    assert r.status_code == 302
    with crm.app.app_context():
        invoice = crm.Invoice.query.one()
        assert invoice.status == "Issued"
        assert float(invoice.subtotal) == 180000.0 and float(invoice.discount_amount) == 5000.0
        assert float(invoice.balance_due) == 175000.0
        invoice_id = invoice.id
    # A second click does not create a duplicate
    owner.post(f"/quotations/{quote_id}/create-invoice")
    with crm.app.app_context():
        assert crm.Invoice.query.count() == 1
    for url in (f"/invoices/{invoice_id}/pdf", f"/quotations/{quote_id}/pdf"):
        r = owner.get(url)
        assert r.status_code == 200 and r.data.startswith(b"%PDF")


def test_non_owner_cannot_approve_own_quotation_but_owner_can_approve_for_them(crm):
    add_user(crm, "management", "mgr@example.com")
    mgr = signed_in(crm, "mgr@example.com", STAFF_PW)
    with crm.app.app_context():
        client = crm.Client(company_name="Acme")
        crm.db.session.add(client)
        crm.db.session.commit()
        cid = client.id
    mgr.post("/quotations/new", data={"client_id": cid, "project_name": "Wiring", "currency": "LKR",
                                      "item_description[]": ["Cable"], "item_quantity[]": ["1"], "item_unit_price[]": ["100"],
                                      "item_discount_type[]": ["percent"], "item_discount_value[]": ["0"]})
    with crm.app.app_context():
        qid = crm.Quotation.query.one().id
    mgr.post(f"/quotations/{qid}/submit")
    mgr.post(f"/quotations/{qid}/approve")
    with crm.app.app_context():
        assert crm.db.session.get(crm.Quotation, qid).status == "Pending Approval"
    owner = signed_in(crm, *OWNER)
    owner.post(f"/quotations/{qid}/approve")
    with crm.app.app_context():
        assert crm.db.session.get(crm.Quotation, qid).status == "Approved"


def test_return_to_draft(crm):
    owner = signed_in(crm, *OWNER)
    qid = make_accepted_quote(crm, owner)
    owner.post(f"/quotations/{qid}/return-to-draft", data={"note": "fix prices"})
    with crm.app.app_context():
        assert crm.db.session.get(crm.Quotation, qid).status == "Draft"


def test_purchase_order_with_new_supplier_and_new_items(crm):
    owner = signed_in(crm, *OWNER)
    r = owner.post("/purchase-orders", data={
        "supplier_id": "", "new_supplier_name": "Cable House", "currency": "LKR",
        "item_id": ["", ""], "new_item_name": ["CAT6 cable", ""], "new_item_unit": ["m", ""],
        "quantity": ["300", ""], "unit_cost": ["85", ""],
    }, follow_redirects=True)
    assert r.status_code == 200 and "created" in r.get_data(as_text=True)
    with crm.app.app_context():
        order = crm.PurchaseOrder.query.one()
        assert order.supplier.name == "Cable House" and float(order.total_value) == 25500.0
        order_id = order.id
    assert owner.get(f"/purchase-orders/{order_id}/pdf").data.startswith(b"%PDF")
    # an item row with quantity 0 gives a clear message and keeps the form
    r = owner.post("/purchase-orders", data={"supplier_id": "", "new_supplier_name": "Cable House", "currency": "LKR",
                                             "item_id": [""], "new_item_name": ["Plugs"], "new_item_unit": ["pcs"],
                                             "quantity": ["0"], "unit_cost": ["5"]})
    text = r.get_data(as_text=True)
    assert r.status_code == 200 and "Plugs" in text and "must be a finite positive" in text
    with crm.app.app_context():
        assert crm.PurchaseOrder.query.count() == 1 and crm.InventoryItem.query.filter_by(name="Plugs").count() == 0


def test_quick_job_charges_payments_profit_and_sales(crm):
    owner = signed_in(crm, *OWNER)
    r = owner.post("/quick-jobs/new", data={"customer_name": "Nimal", "item_description": "8ch DVR",
                                            "initial_charge_amount": "12000", "initial_charge_description": "Repair",
                                            "advance_amount": "2000", "advance_method": "Cash"})
    assert r.status_code == 302
    with crm.app.app_context():
        job = crm.QuickJob.query.one()
        job_id = job.id
        assert float(job.charged) == 12000 and float(job.paid) == 2000
    owner.post(f"/quick-jobs/{job_id}/entries", data={"entry_type": "Charge", "description": "Power supply", "amount": "3000"})
    owner.post(f"/quick-jobs/{job_id}/entries", data={"entry_type": "Cost", "description": "PSU part", "amount": "1800"})
    owner.post(f"/quick-jobs/{job_id}/entries", data={"entry_type": "Payment", "amount": "99999", "method": "Cash"})  # too much
    owner.post(f"/quick-jobs/{job_id}/entries", data={"entry_type": "Payment", "amount": "13000", "method": "Cash"})
    with crm.app.app_context():
        job = crm.db.session.get(crm.QuickJob, job_id)
        assert float(job.charged) == 15000 and float(job.cost) == 1800 and float(job.paid) == 15000
        assert float(job.profit) == 13200 and job.payment_state == "Paid"
    sales = owner.get("/sales?period=today").get_data(as_text=True)
    assert "13,200.00" in sales and "15,000.00" in sales
    assert owner.get(f"/quick-jobs/{job_id}/bill.pdf").data.startswith(b"%PDF")
    assert owner.get("/quick-jobs").status_code == 200


def test_access_control_matrix_grants_and_removes(crm):
    tech_id = add_user(crm, "technical", "tech@example.com")
    mgr_id = add_user(crm, "management", "mgr@example.com")
    tech = signed_in(crm, "tech@example.com", STAFF_PW)
    # technical team only sees the repairs assigned to them, never sales or approvals
    assert tech.get("/quick-jobs").status_code == 200
    assert tech.get("/quick-jobs/new").status_code == 403
    assert tech.get("/approvals").status_code == 403
    assert tech.get("/sales").status_code == 403
    owner = signed_in(crm, *OWNER)
    owner.post("/team/permissions", data={"user_id": tech_id, "permissions": ["quickjobs.view", "quickjobs.manage"]})
    assert tech.get("/quick-jobs").status_code == 200
    # still no profit view or payments
    assert tech.get("/sales").status_code == 403
    # the owner can switch a management default OFF for one person
    mgr = signed_in(crm, "mgr@example.com", STAFF_PW)
    assert mgr.get("/payments").status_code == 200
    owner.post("/team/permissions", data={"user_id": mgr_id, "permissions": ["clients.view", "quotations.view"]})
    assert mgr.get("/payments").status_code == 403
    assert mgr.get("/invoices").status_code == 403
    # and reset restores role defaults
    owner.post("/team/permissions", data={"user_id": mgr_id, "reset": "1"})
    assert mgr.get("/payments").status_code == 200


def test_management_cannot_delegate_owner_only_permissions(crm):
    add_user(crm, "management", "mgr@example.com")
    worker_id = add_user(crm, "worker", "w@example.com")
    mgr = signed_in(crm, "mgr@example.com", STAFF_PW)
    r = mgr.post("/team/permissions", data={"user_id": worker_id, "permissions": ["quotations.approve"]})
    assert r.status_code == 403


def test_existing_database_without_new_column_is_upgraded(crm, tmp_path, monkeypatch):
    from sqlalchemy import inspect, text
    with crm.app.app_context():
        with crm.db.engine.begin() as conn:
            conn.execute(text('ALTER TABLE "user" DROP COLUMN denied_permissions'))
        assert "denied_permissions" not in {c["name"] for c in inspect(crm.db.engine).get_columns("user")}
    sys.modules.pop("app", None)
    again = importlib.import_module("app")
    with again.app.app_context():
        assert "denied_permissions" not in {c["name"] for c in inspect(again.db.engine).get_columns("user")}
    result = again.app.test_cli_runner().invoke(args=["migrate-db"])
    assert result.exit_code == 0, result.output
    with again.app.app_context():
        assert "denied_permissions" in {c["name"] for c in inspect(again.db.engine).get_columns("user")}
        assert again.User.query.filter_by(role="owner").one().email == OWNER[0]


def test_accept_and_invoice_in_one_step_from_approved_quotation(crm):
    owner = signed_in(crm, *OWNER)
    quote_id = make_accepted_quote(crm, owner)
    assert owner.post(f"/quotations/{quote_id}/approve").status_code == 302
    page = owner.get(f"/quotations/{quote_id}").get_data(as_text=True)
    assert "Accept &amp; create invoice" in page
    r = owner.post(f"/quotations/{quote_id}/accept-and-invoice")
    assert r.status_code == 302 and "/invoices/" in r.headers["Location"]
    with crm.app.app_context():
        assert crm.db.session.get(crm.Quotation, quote_id).status == "Accepted"
        assert crm.Invoice.query.count() == 1
        assert crm.Project.query.filter_by(quotation_id=quote_id).count() == 1
    # clicking again does not duplicate anything
    owner.post(f"/quotations/{quote_id}/accept-and-invoice")
    with crm.app.app_context():
        assert crm.Invoice.query.count() == 1


def new_repair(owner, **extra):
    data = {"customer_name": "Nimal", "item_description": "8ch DVR", "fault_description": "No power"}
    data.update(extra)
    return owner.post("/quick-jobs/new", data=data)


def test_quick_job_requires_customer_name_or_company(crm):
    owner = signed_in(crm, *OWNER)
    with crm.app.app_context():
        client = crm.Client(company_name="Hellmann Mas")
        crm.db.session.add(client); crm.db.session.commit(); client_id = client.id
    bad = new_repair(owner, customer_name="")
    assert bad.status_code == 200  # form shown again with an error
    with crm.app.app_context():
        assert crm.QuickJob.query.count() == 0
    ok = new_repair(owner, customer_name="", client_id=client_id)
    assert ok.status_code == 302
    with crm.app.app_context():
        assert crm.QuickJob.query.one().customer_name == "Hellmann Mas"


def test_repair_goes_from_technician_to_manager_approval_to_invoice(crm):
    tech_id = add_user(crm, "technical", "tech@example.com")
    add_user(crm, "management", "mgr@example.com")
    owner = signed_in(crm, *OWNER)
    tech = signed_in(crm, "tech@example.com", STAFF_PW)
    mgr = signed_in(crm, "mgr@example.com", STAFF_PW)
    assert new_repair(owner, technician_id=tech_id).status_code == 302
    with crm.app.app_context():
        job_id = crm.QuickJob.query.one().id
    owner.post(f"/quick-jobs/{job_id}/entries", data={"entry_type": "Charge", "description": "Power supply", "amount": "4500"})
    owner.post(f"/quick-jobs/{job_id}/entries", data={"entry_type": "Payment", "amount": "1500", "method": "Cash"})

    # the technician sees the job, but not the money, and cannot approve
    page = tech.get(f"/quick-jobs/{job_id}").get_data(as_text=True)
    assert "Send to approval" in page and "4,500.00" not in page
    assert tech.post(f"/quick-jobs/{job_id}/approve").status_code == 403
    # work notes are required before sending
    tech.post(f"/quick-jobs/{job_id}/send-for-approval", data={"work_done": ""})
    with crm.app.app_context():
        assert crm.QuickJob.query.one().status == "Received"
    tech.post(f"/quick-jobs/{job_id}/progress", data={"status": "In Repair", "work_done": "Replaced PSU"})
    tech.post(f"/quick-jobs/{job_id}/send-for-approval", data={"work_done": "Replaced PSU and tested"})
    with crm.app.app_context():
        assert crm.QuickJob.query.one().status == "Pending Approval"
    # a manager cannot jump the queue by editing status, and cannot deliver before approval
    owner.post(f"/quick-jobs/{job_id}/update", data={"status": "Completed", "technician_id": tech_id})
    owner.post(f"/quick-jobs/{job_id}/update", data={"status": "Delivered", "technician_id": tech_id})
    with crm.app.app_context():
        assert crm.QuickJob.query.one().status == "Pending Approval"
    # Repair overview tab shows it to the manager
    overview = mgr.get("/approvals?tab=repairs").get_data(as_text=True)
    assert "Repair overview" in overview and "Replaced PSU and tested" in overview
    assert mgr.post(f"/quick-jobs/{job_id}/invoice") .status_code in (404, 405)
    # an invoice cannot be made before approval
    mgr.post(f"/quick-jobs/{job_id}/create-invoice")
    with crm.app.app_context():
        assert crm.Invoice.query.count() == 0
    # manager approves -> completed and automatically listed as ready to invoice
    assert mgr.post(f"/quick-jobs/{job_id}/approve", data={"next": "/approvals?tab=repairs"}).status_code == 302
    with crm.app.app_context():
        job = crm.QuickJob.query.one()
        assert job.status == "Completed" and job.approved_by_id
    assert "Create invoice" in mgr.get("/quick-jobs").get_data(as_text=True)
    assert "Create invoice" in mgr.get("/approvals?tab=repairs").get_data(as_text=True)
    # one click makes the invoice from the charges; the 1,500 already paid is carried over
    r = mgr.post(f"/quick-jobs/{job_id}/create-invoice")
    assert r.status_code == 302 and "/invoices/" in r.headers["Location"]
    mgr.post(f"/quick-jobs/{job_id}/create-invoice")  # no duplicate
    with crm.app.app_context():
        inv = crm.Invoice.query.one()
        assert float(inv.subtotal) == 4500 and float(inv.advance_payment) == 1500 and float(inv.balance_due) == 3000
        assert inv.status == "Partially Paid" and len(inv.items) == 1
        assert crm.QuickJob.query.one().invoice_id == inv.id
    # charges and payments are now locked on the repair (record them on the invoice)
    owner.post(f"/quick-jobs/{job_id}/entries", data={"entry_type": "Charge", "amount": "999"})
    with crm.app.app_context():
        assert len(crm.QuickJob.query.one().entries) == 2
    # sales are not double counted: the invoice is left out, the repair ledger is used
    sales = owner.get("/sales?period=year").get_data(as_text=True)
    assert "4,500.00" in sales and "9,000.00" not in sales


def test_technician_can_only_see_own_repairs_and_manager_must_be_a_different_person(crm):
    tech_id = add_user(crm, "technical", "tech@example.com")
    other_id = add_user(crm, "technical", "other@example.com")
    owner = signed_in(crm, *OWNER)
    new_repair(owner, technician_id=tech_id)
    with crm.app.app_context():
        job_id = crm.QuickJob.query.one().id
    other = signed_in(crm, "other@example.com", STAFF_PW)
    assert other.get(f"/quick-jobs/{job_id}").status_code == 403
    assert other.post(f"/quick-jobs/{job_id}/send-for-approval", data={"work_done": "x" * 10}).status_code == 403
    # the manager returns a repair with a reason; the technician sees it
    tech = signed_in(crm, "tech@example.com", STAFF_PW)
    tech.post(f"/quick-jobs/{job_id}/send-for-approval", data={"work_done": "Done and tested"})
    owner.post(f"/quick-jobs/{job_id}/return", data={"note": ""})
    with crm.app.app_context():
        assert crm.QuickJob.query.one().status == "Pending Approval"  # reason required
    owner.post(f"/quick-jobs/{job_id}/return", data={"note": "Fan still noisy"})
    with crm.app.app_context():
        assert crm.QuickJob.query.one().status == "In Repair"
    assert "Fan still noisy" in tech.get(f"/quick-jobs/{job_id}").get_data(as_text=True)


def make_job(crm, owner):
    make_accepted_quote(crm, owner)
    with crm.app.app_context():
        quote = crm.Quotation.query.one()
    owner.post(f"/quotations/{quote.id}/approve")
    owner.post(f"/quotations/{quote.id}/mark-sent", data={})
    owner.post(f"/quotations/{quote.id}/status", data={"status": "Accepted"})
    with crm.app.app_context():
        return crm.Project.query.one().id


def test_manager_can_assign_anyone_but_worker_cannot(crm):
    mgr_id = add_user(crm, "management", "mgr@example.com")
    other_mgr = add_user(crm, "management", "mgr2@example.com")
    worker_id = add_user(crm, "worker", "w@example.com")
    owner = signed_in(crm, *OWNER)
    project_id = make_job(crm, owner)
    mgr = signed_in(crm, "mgr@example.com", STAFF_PW)
    # a manager can make another manager the lead and a manager the worker
    r = mgr.post(f"/jobs/{project_id}/assign", data={"assigned_technical_id": other_mgr, "assigned_worker_id": mgr_id})
    assert r.status_code == 302
    with crm.app.app_context():
        project = crm.db.session.get(crm.Project, project_id)
        assert project.assigned_technical_id == other_mgr and project.assigned_worker_id == mgr_id
    # a manager can give anyone a task, including a manager
    mgr.post(f"/jobs/{project_id}/tasks", data={"title": "Site survey", "assigned_to_id": other_mgr})
    with crm.app.app_context():
        assert crm.JobTask.query.one().assigned_to_id == other_mgr
    # workers cannot assign, whatever they are granted
    worker = signed_in(crm, "w@example.com", STAFF_PW)
    assert worker.post(f"/jobs/{project_id}/assign", data={"assigned_technical_id": worker_id}).status_code == 403
    owner.post("/team/permissions", data={"user_id": worker_id, "permissions": ["jobs.assign", "jobs.assign_workers", "tasks.manage"]})
    assert worker.post(f"/jobs/{project_id}/assign", data={"assigned_technical_id": worker_id}).status_code == 403
    assert worker.post("/tasks", data={"title": "x", "assigned_to_id": mgr_id}).status_code == 403


def test_manager_can_save_access_for_a_technician(crm):
    """Regression: saving used to return 403 because the form re-submits the technician's own abilities."""
    tech_id = add_user(crm, "technical", "tech@example.com")
    add_user(crm, "management", "mgr@example.com")
    mgr = signed_in(crm, "mgr@example.com", STAFF_PW)
    page = mgr.get(f"/team/permissions?user_id={tech_id}")
    assert page.status_code == 200 and "Role matrix" in page.get_data(as_text=True)
    from permissions import ROLE_PERMISSIONS, GRANTABLE_BY_MANAGEMENT
    current = sorted(set(ROLE_PERMISSIONS["technical"]) & set(GRANTABLE_BY_MANAGEMENT))
    r = mgr.post("/team/permissions", data={"user_id": tech_id, "permissions": current + ["quotations.view"]})
    assert r.status_code == 302
    with crm.app.app_context():
        assert "quotations.view" in crm.User.query.get(tech_id).extra_permissions


def test_provisioning_refuses_second_owner(crm):
    result = crm.app.test_cli_runner().invoke(
        args=["provision-owner", "--email", "second@example.test", "--name", "Second Owner"],
        input=f"{OWNER[1]}\n{OWNER[1]}\n",
    )
    assert result.exit_code == 1
    assert "already exists" in result.output
    with crm.app.app_context():
        assert crm.User.query.filter_by(role="owner").count() == 1


def test_password_reset_revokes_existing_session(crm):
    staff_id = add_user(crm, "management", "staff-reset@example.test")
    staff = signed_in(crm, "staff-reset@example.test", STAFF_PW)
    owner = signed_in(crm, *OWNER)

    assert owner.post(f"/owner/accounts/{staff_id}/reset-password", data={
        "temporary_password": "New-test-only-passphrase",
    }).status_code == 302
    response = staff.get("/dashboard")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


@pytest.mark.parametrize("database_url,signing_key,secure,expected", [
    ("", "x" * 40, "true", "PostgreSQL DATABASE_URL"),
    ("sqlite://", "x" * 40, "true", "PostgreSQL DATABASE_URL"),
    ("postgresql://db.example.test/isolated", "", "true", "SECRET_KEY"),
    ("postgresql://db.example.test/isolated", "x" * 40, "false", "secure session cookies"),
])
def test_production_rejects_unsafe_configuration(
    crm, monkeypatch, database_url, signing_key, secure, expected,
):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("SECRET_KEY", signing_key)
    monkeypatch.setenv("COOKIE_SECURE", secure)
    with pytest.raises(RuntimeError, match=expected):
        crm.create_app()


def test_logical_restore_cli_refuses_existing_data_and_recovers_to_empty_database(crm, tmp_path):
    from backup_utils import export_database

    archive = tmp_path / "recovery.zip"
    with crm.app.app_context():
        export_database(crm.db.engine, crm.db.metadata, archive)

    command = [sys.executable, str(ROOT / "restore_backup.py"), str(archive),
               "--restore-into-empty-target"]
    current = subprocess.run(command, capture_output=True, text=True, timeout=30)
    assert current.returncode == 5, current.stdout + current.stderr
    assert "target database contains tables" in current.stderr
    with crm.app.app_context():
        assert crm.User.query.filter_by(role="owner").one().email == OWNER[0]

    recovered_url = f"sqlite:///{tmp_path}/recovered.db"
    restored = subprocess.run(command, env={**os.environ, "DATABASE_URL": recovered_url},
                              capture_output=True, text=True, timeout=30)
    assert restored.returncode == 0, restored.stdout + restored.stderr
    from sqlalchemy import create_engine, text

    engine = create_engine(recovered_url)
    try:
        with engine.connect() as connection:
            assert connection.execute(text('SELECT email FROM "user" WHERE role = :role'),
                                      {"role": "owner"}).scalar_one() == OWNER[0]
    finally:
        engine.dispose()
