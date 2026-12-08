from types import SimpleNamespace
import json

from permissions import ROLE_LABELS, extra_permissions_for, has_permission, permissions_for


def user(role, extras=None):
    return SimpleNamespace(role=role, extra_permissions=json.dumps(extras or []))


def test_owner_is_superuser():
    assert has_permission("owner", "accounts.manage")
    assert has_permission("owner", "quotations.approve")
    assert has_permission("owner", "users.permissions_manage")


def test_management_has_commercial_and_job_access_but_not_account_control():
    assert has_permission("management", "clients.manage")
    assert has_permission("management", "quotations.create")
    assert has_permission("management", "quotations.approve")
    assert has_permission("management", "quotations.mark_sent")
    assert has_permission("management", "jobs.view_all")
    assert has_permission("management", "jobs.assign")
    assert not has_permission("management", "accounts.manage")


def test_technical_team_default_access_is_job_scoped():
    assert has_permission("technical", "jobs.view_assigned")
    assert has_permission("technical", "jobs.update_assigned")
    assert has_permission("technical", "jobs.assign_workers")
    assert not has_permission("technical", "clients.manage")
    assert not has_permission("technical", "quotations.approve")
    assert not has_permission("technical", "users.permissions_manage")


def test_worker_default_access_is_job_scoped():
    assert has_permission("worker", "jobs.view_assigned")
    assert has_permission("worker", "jobs.update_assigned")
    assert not has_permission("worker", "jobs.assign_workers")
    assert not has_permission("worker", "quotations.mark_sent")
    assert not has_permission("worker", "clients.manage")


def test_management_can_delegate_additional_features_to_individual_worker():
    employee = user("worker", ["quotations.view", "quotations.download", "invoices.view"])
    assert has_permission(employee, "jobs.view_assigned")
    assert has_permission(employee, "quotations.view")
    assert has_permission(employee, "quotations.download")
    assert has_permission(employee, "invoices.view")
    assert not has_permission(employee, "quotations.approve")
    assert not has_permission(employee, "users.permissions_manage")
    assert not has_permission(employee, "accounts.manage")


def test_unknown_or_privileged_permissions_in_database_are_ignored():
    employee = user("worker", ["accounts.manage", "users.permissions_manage", "quotations.approve", "made.up.permission"])
    assert extra_permissions_for(employee) == set()
    assert not has_permission(employee, "accounts.manage")
    assert not has_permission(employee, "users.permissions_manage")
    assert not has_permission(employee, "quotations.approve")


def test_malformed_custom_permissions_fail_closed():
    employee = SimpleNamespace(role="worker", extra_permissions="not-json")
    assert extra_permissions_for(employee) == set()
    assert not has_permission(employee, "clients.view")


def test_role_labels_are_client_facing():
    assert ROLE_LABELS["management"] == "Management"
    assert ROLE_LABELS["technical"] == "Technical Team"
    assert ROLE_LABELS["worker"] == "Worker"


def test_granting_quotation_creation_adds_required_read_access():
    employee = user("worker", ["quotations.create"])
    assert has_permission(employee, "quotations.create")
    assert has_permission(employee, "quotations.view")
    assert has_permission(employee, "clients.view")


def test_management_can_only_delegate_permissions_it_is_allowed_to_grant():
    from permissions import GRANTABLE_BY_MANAGEMENT
    assert "quotations.download" in GRANTABLE_BY_MANAGEMENT
    assert "invoices.download" in GRANTABLE_BY_MANAGEMENT
    assert "jobs.assign_workers" in GRANTABLE_BY_MANAGEMENT
    assert "quotations.approve" not in GRANTABLE_BY_MANAGEMENT
    assert "users.permissions_manage" not in GRANTABLE_BY_MANAGEMENT
    assert "accounts.manage" not in GRANTABLE_BY_MANAGEMENT


def test_management_delegation_cannot_grant_platform_owner_or_privilege_controls():
    from permissions import GRANTABLE_BY_MANAGEMENT
    forbidden = {"accounts.manage", "users.permissions_manage", "users.create", "users.delete", "quotations.approve"}
    assert forbidden.isdisjoint(GRANTABLE_BY_MANAGEMENT)


def test_management_has_all_six_new_module_permissions():
    expected = {
        "analytics.view", "inventory.view", "inventory.manage", "inventory.purchase", "inventory.issue",
        "costs.view", "costs.manage", "documents.view_all", "documents.upload", "tasks.view_all",
        "tasks.manage", "notifications.view", "employees.performance.view",
    }
    assert expected.issubset(permissions_for("management"))


def test_technical_and_worker_have_restricted_operational_defaults():
    for role in ("technical", "worker"):
        assert has_permission(role, "tasks.view_assigned")
        assert has_permission(role, "tasks.update_assigned")
        assert has_permission(role, "documents.view_assigned")
        assert has_permission(role, "notifications.view")
        assert not has_permission(role, "inventory.manage")
        assert not has_permission(role, "costs.view")
        assert not has_permission(role, "employees.performance.view")


def test_inventory_and_document_delegations_gain_required_dependencies():
    employee = user("worker", ["inventory.issue", "documents.upload", "tasks.manage"])
    assert has_permission(employee, "inventory.view")
    assert has_permission(employee, "documents.view_assigned")
    assert has_permission(employee, "tasks.view_all")


def test_management_cannot_delegate_account_or_platform_owner_controls():
    from permissions import GRANTABLE_BY_MANAGEMENT
    forbidden = {"accounts.manage", "users.permissions_manage", "users.create", "users.delete", "*"}
    assert forbidden.isdisjoint(GRANTABLE_BY_MANAGEMENT)
