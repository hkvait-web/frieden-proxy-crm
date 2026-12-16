"""Integration checks for a disposable local PostgreSQL server."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import os
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


@pytest.fixture
def pilot_db(monkeypatch):
    value = os.getenv("FRIEDEN_TEST_POSTGRES_URL")
    if not value:
        pytest.skip("The disposable PostgreSQL service is not configured.")
    url = make_url(value)
    if (url.drivername != "postgresql+psycopg"
            or url.host not in {"localhost", "127.0.0.1"}
            or url.database != "frieden_pilot_test"):
        pytest.fail("Use the dedicated loopback PostgreSQL test database.")

    admin_engine = create_engine(url)
    schema = f"pilot_{uuid4().hex}"
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        isolated = url.update_query_dict({"options": f"-csearch_path={schema}"})
        monkeypatch.setenv("DATABASE_URL", isolated.render_as_string(hide_password=False))
        monkeypatch.setenv("SECRET_KEY", "test-only-pilot-signing-key" * 2)
        monkeypatch.setenv("APP_ENV", "production")
        monkeypatch.setenv("COOKIE_SECURE", "true")
        monkeypatch.delenv("BOOTSTRAP_OWNER_PASSWORD", raising=False)
        import app as crm

        app = crm.create_app()
        app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        runner = app.test_cli_runner()
        for _ in range(2):
            result = runner.invoke(args=["migrate-db"])
            assert result.exit_code == 0, result.output
        password = "test-only-owner-passphrase"
        owner_email = "owner@example.test"
        result = runner.invoke(
            args=["provision-owner", "--email", owner_email, "--name", "Test Owner"],
            input=f"{password}\n{password}\n",
        )
        assert result.exit_code == 0, result.output
        yield crm, app, owner_email, password
        with app.app_context():
            crm.db.engine.dispose()
    finally:
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


def test_migrates_and_serializes_invoice_payments(pilot_db):
    crm, app, owner_email, password = pilot_db
    with app.app_context():
        assert crm.AppMigration.query.count() == 3
        assert crm.BackupEvent.query.count() == 0
        customer = crm.Client(company_name="Synthetic customer")
        invoice = crm.Invoice(client=customer, project_name="Synthetic project",
                              bill_to_name=customer.company_name, status="Issued",
                              subtotal=Decimal("100"), balance_due=Decimal("100"))
        crm.db.session.add(invoice)
        crm.db.session.commit()
        invoice_id = invoice.id

    start = Barrier(2)

    def pay():
        with app.test_client() as client:
            result = client.post("/login", base_url="https://localhost", data={
                "email": owner_email, "password": password,
            })
            assert result.status_code == 302
            start.wait(timeout=20)
            result = client.post(f"/invoices/{invoice_id}/payments",
                                 base_url="https://localhost",
                                 data={"amount": "75", "method": "Cash"})
            assert result.status_code == 302

    with ThreadPoolExecutor(max_workers=2) as executor:
        attempts = [executor.submit(pay) for _ in range(2)]
        for attempt in attempts:
            attempt.result(timeout=30)

    with app.app_context():
        assert crm.db.session.get(crm.Invoice, invoice_id).balance_due == Decimal("25")
        assert [p.amount for p in crm.Payment.query.filter_by(invoice_id=invoice_id)] == [Decimal("75")]
