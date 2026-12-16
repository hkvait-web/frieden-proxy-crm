"""Access boundaries for current owner tools and retired cleanup routes."""
import pytest


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/owner/developer-tools"),
    ("POST", "/owner/developer-tools/delete"),
    ("POST", "/owner/developer-tools/reset"),
])
def test_retired_workspace_cleanup_routes_are_unavailable_to_owner(owner_client, method, path):
    assert owner_client.open(path, method=method).status_code == 404


def test_worker_cannot_open_or_mutate_accounts(crm, worker_client, owner_login):
    with crm.app.app_context():
        identity = crm.User.query.filter_by(email=owner_login[0]).one().id

    assert worker_client.get("/owner/accounts").status_code == 403
    assert worker_client.post("/owner/accounts", data={
        "full_name": "Unauthorized Staff", "email": "unauthorized@example.test",
        "password": "Test-only-temporary-password", "role": "management",
    }).status_code == 403
    for action in ("role", "toggle", "reset-password", "delete"):
        assert worker_client.post(f"/owner/accounts/{identity}/{action}").status_code == 403

    with crm.app.app_context():
        assert crm.User.query.filter_by(email="unauthorized@example.test").count() == 0


def test_owner_can_open_accounts_but_cannot_change_own_role_or_remove_account(
    crm, owner_client, owner_login,
):
    with crm.app.app_context():
        identity = crm.User.query.filter_by(email=owner_login[0]).one().id

    assert owner_client.get("/owner/accounts").status_code == 200
    assert owner_client.post(f"/owner/accounts/{identity}/role", data={"role": "worker"}).status_code == 403
    assert owner_client.post(f"/owner/accounts/{identity}/toggle").status_code == 403
    assert owner_client.post(f"/owner/accounts/{identity}/delete").status_code == 403

    with crm.app.app_context():
        owner = crm.db.session.get(crm.User, identity)
        assert owner.role == "owner"
        assert owner.active


def test_owner_navigation_only_exposes_current_account_tools(owner_client, worker_client):
    owner = owner_client.get("/dashboard")
    worker_dashboard = worker_client.get("/dashboard")
    assert worker_dashboard.status_code == 302
    assert worker_dashboard.location == "/jobs"
    worker = worker_client.get("/jobs")
    assert owner.status_code == 200
    assert worker.status_code == 200
    assert b'href="/owner/accounts"' in owner.data
    assert b'href="/owner/accounts"' not in worker.data
    assert b'href="/owner/developer-tools"' not in owner.data
