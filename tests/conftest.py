"""Shared isolated Flask application for the ERP request-level tests."""
import importlib
import sys

import pytest


@pytest.fixture
def owner_login():
    return "owner@example.test", "Test-only-owner-passphrase"


@pytest.fixture
def crm(tmp_path, monkeypatch, owner_login):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("SECRET_KEY", "x" * 40)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/t.db")
    for key in ("RAILWAY_ENVIRONMENT_ID", "RENDER", "K_SERVICE", "BOOTSTRAP_OWNER_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    sys.modules.pop("app", None)
    module = importlib.import_module("app")
    module.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    runner = module.app.test_cli_runner()
    result = runner.invoke(args=["migrate-db"])
    assert result.exit_code == 0, result.output
    email, password = owner_login
    result = runner.invoke(args=["provision-owner", "--email", email, "--name", "Pilot Test Owner"],
                           input=f"{password}\n{password}\n")
    assert result.exit_code == 0, result.output
    yield module
    with module.app.app_context():
        module.db.engine.dispose()
    sys.modules.pop("app", None)


@pytest.fixture
def owner_client(crm, owner_login):
    email, password = owner_login
    client = crm.app.test_client()
    assert client.post("/login", data={"email": email, "password": password}).status_code == 302
    return client


@pytest.fixture
def worker_client(crm):
    email, password = "worker@example.test", "Test-only-worker-passphrase"
    with crm.app.app_context():
        user = crm.User(full_name="Pilot Test Worker", email=email, role="worker")
        user.set_password(password)
        crm.db.session.add(user)
        crm.db.session.commit()
    client = crm.app.test_client()
    assert client.post("/login", data={"email": email, "password": password}).status_code == 302
    return client
