"""Integration checks for a disposable local PostgreSQL server."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import os
from threading import Barrier, Event, current_thread
from time import monotonic, sleep
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, inspect, text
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


def test_gated_migration_upgrades_legacy_schema_and_retires_its_owner_password(pilot_db, monkeypatch):
    crm, app, owner_email, legacy_password = pilot_db
    old_session = app.test_client()
    assert old_session.post("/login", base_url="https://localhost", data={
        "email": owner_email, "password": legacy_password,
    }).status_code == 302
    with app.app_context():
        account_id = crm.User.query.filter_by(email=owner_email).one().id
        customer = crm.Client(company_name="Legacy synthetic customer")
        crm.db.session.add(customer)
        crm.db.session.commit()
        customer_id = customer.id
        with crm.db.engine.begin() as connection:
            connection.execute(text('ALTER TABLE "user" DROP COLUMN session_generation'))
            connection.execute(text("DROP TABLE backup_event"))

    commit = "a" * 40
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", commit)
    monkeypatch.setenv("APP_APPROVED_RELEASE_SHA", "b" * 40)
    runner = app.test_cli_runner()
    rejected = runner.invoke(args=["railway-release-db"])
    assert rejected.exit_code == 1
    assert "Release blocked" in rejected.output
    with app.app_context():
        schema = inspect(crm.db.engine)
        assert "backup_event" not in schema.get_table_names()
        assert "session_generation" not in {column["name"] for column in schema.get_columns("user")}
    client = app.test_client()
    assert client.get("/healthz", base_url="https://localhost").status_code == 503

    monkeypatch.setenv("APP_APPROVED_RELEASE_SHA", commit)
    for _ in range(2):
        migrated = runner.invoke(args=["railway-release-db"])
        assert migrated.exit_code == 0, migrated.output
    assert client.get("/healthz", base_url="https://localhost").status_code == 200
    assert old_session.get("/owner/accounts", base_url="https://localhost").status_code == 302
    with app.app_context():
        assert crm.BackupEvent.query.count() == 0
        assert crm.db.session.get(crm.Client, customer_id).company_name == "Legacy synthetic customer"
        account = crm.db.session.get(crm.User, account_id)
        assert account.session_generation == ""
        assert account.check_password(legacy_password)

    def sign_in(password):
        return client.post("/login", base_url="https://localhost",
                           data={"email": owner_email, "password": password})

    assert sign_in(legacy_password).status_code == 200
    with client.session_transaction(base_url="https://localhost") as session:
        assert "_user_id" not in session

    args = ["rotate-owner-password", "--email", owner_email]
    reused = runner.invoke(args=args, input=f"{legacy_password}\n{legacy_password}\n")
    assert reused.exit_code == 1
    assert "different from the current password" in reused.output
    new_password = "rotated-test-only-owner-password"
    rotated = runner.invoke(args=args, input=f"{new_password}\n{new_password}\n")
    assert rotated.exit_code == 0, rotated.output
    assert sign_in(legacy_password).status_code == 200
    assert sign_in(new_password).status_code == 302
    with client.session_transaction(base_url="https://localhost") as session:
        assert session["_user_id"] == str(account_id)


@pytest.mark.parametrize(("operation", "insert_into"), [
    ("payment", "INSERT INTO quick_job_entry "),
    ("invoice", "INSERT INTO invoice "),
])
def test_repair_charge_deletion_waits_and_rechecks_state(pilot_db, operation, insert_into):
    crm, app, owner_email, password = pilot_db
    with app.app_context():
        job = crm.QuickJob(customer_name="Synthetic walk-in", item_description="Synthetic equipment",
                           status="Completed")
        charge = crm.QuickJobEntry(job=job, entry_type="Charge", description="Repair",
                                   amount=Decimal("100"))
        crm.db.session.add(charge)
        crm.db.session.commit()
        job_id, charge_id = job.id, charge.id
        engine = crm.db.engine

    write_in_flight = Event()
    deletion_attempted_lock = Event()
    release_write = Event()
    deletion_connection = {}

    def observe_sql(conn, cursor, statement, params, context, executemany):
        thread = current_thread().name
        if thread.startswith("repair-write") and statement.startswith(insert_into):
            write_in_flight.set()
            assert release_write.wait(timeout=20), "Repair write test did not release its transaction"
        if thread.startswith("deletion") and "FROM quick_job " in statement.replace("\n", " ") and "FOR UPDATE" in statement:
            deletion_connection["pid"] = conn.connection.driver_connection.info.backend_pid
            deletion_attempted_lock.set()

    def post(path, data=None):
        with app.test_client() as client:
            login = client.post("/login", base_url="https://localhost", data={
                "email": owner_email, "password": password,
            })
            assert login.status_code == 302
            return client.post(path, base_url="https://localhost", data=data)

    event.listen(engine, "before_cursor_execute", observe_sql)
    try:
        with (ThreadPoolExecutor(max_workers=1, thread_name_prefix="repair-write") as write_pool,
              ThreadPoolExecutor(max_workers=1, thread_name_prefix="deletion") as delete_pool):
            if operation == "payment":
                write = write_pool.submit(post, f"/quick-jobs/{job_id}/entries",
                                          {"entry_type": "Payment", "amount": "75", "method": "Cash"})
            else:
                write = write_pool.submit(post, f"/quick-jobs/{job_id}/create-invoice")
            try:
                assert write_in_flight.wait(timeout=10)
                deletion = delete_pool.submit(post, f"/quick-jobs/entries/{charge_id}/delete")
                assert deletion_attempted_lock.wait(timeout=10), "Deletion did not lock the repair"
                deadline = monotonic() + 5
                with engine.connect() as connection:
                    while not connection.execute(
                        text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"),
                        {"pid": deletion_connection["pid"]},
                    ).scalar_one():
                        assert monotonic() < deadline, "Deletion did not wait for the repair writer"
                        sleep(0.02)
            finally:
                release_write.set()
            assert write.result(timeout=10).status_code == 302
            assert deletion.result(timeout=10).status_code == 302
    finally:
        event.remove(engine, "before_cursor_execute", observe_sql)

    with app.app_context():
        job = crm.db.session.get(crm.QuickJob, job_id)
        amounts = [(row.entry_type, row.amount) for row in job.entries]
        if operation == "payment":
            assert amounts == [("Charge", Decimal("100")), ("Payment", Decimal("75"))]
            assert job.balance == Decimal("25")
        else:
            assert amounts == [("Charge", Decimal("100"))]
            assert job.invoice.subtotal == Decimal("100")
            assert sum(item.amount for item in job.invoice.items) == Decimal("100")
