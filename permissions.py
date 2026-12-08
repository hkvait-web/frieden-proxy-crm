"""Role presets plus tightly scoped per-user permission grants."""
from __future__ import annotations
import json

ROLE_LABELS = {
    "owner": "Platform Owner",
    "management": "Management",
    "technical": "Technical Team",
    "worker": "Worker",
}

ROLE_PERMISSIONS = {
    "owner": {"*"},
    "management": {
        "dashboard.view", "clients.view", "clients.manage", "settings.company.manage", "finance.audit.view", "finance.payment.reverse",
        "quotations.view", "quotations.create", "quotations.edit",
        "quotations.approve", "quotations.mark_sent", "quotations.download",
        "invoices.view", "invoices.create", "invoices.edit", "invoices.download",
        "invoices.update_status", "payments.view", "payments.record",
        "reports.view", "reports.export",
        "jobs.view_all", "jobs.manage", "jobs.assign", "jobs.assign_workers", "jobs.tasks_manage",
        "services.view_all", "services.manage", "services.schedule", "services.update_assigned",
        "assets.view", "assets.manage", "users.permissions_manage",
        "analytics.view", "inventory.view", "inventory.manage", "inventory.purchase", "inventory.issue",
        "costs.view", "costs.manage", "documents.view_all", "documents.upload", "documents.delete",
        "tasks.view_all", "tasks.manage", "notifications.view", "employees.performance.view",
    },
    "technical": {
        "jobs.view_assigned", "jobs.update_assigned", "jobs.assign_workers", "jobs.tasks_manage_assigned",
        "services.view_assigned", "services.update_assigned", "assets.view_assigned",
        "inventory.view", "tasks.view_assigned", "tasks.update_assigned", "documents.view_assigned", "notifications.view",
    },
    "worker": {
        "jobs.view_assigned", "jobs.update_assigned", "services.view_assigned", "services.update_assigned",
        "tasks.view_assigned", "tasks.update_assigned", "documents.view_assigned", "notifications.view",
    },
}

# Management may grant operational features, but never platform-owner or
# account-provisioning powers, internal quotation approval, or permission admin.
GRANTABLE_BY_MANAGEMENT = {
    "clients.view": "View the client portfolio",
    "clients.manage": "Create and edit client profiles",
    "quotations.view": "View quotations",
    "quotations.create": "Create quotations",
    "quotations.edit": "Edit draft quotations",
    "quotations.mark_sent": "Record that a downloaded quotation was sent externally",
    "quotations.download": "Download quotation PDFs",
    "invoices.view": "View invoices",
    "invoices.create": "Create invoices",
    "invoices.edit": "Edit draft invoices",
    "invoices.download": "Download invoice PDFs",
    "invoices.update_status": "Update invoice status",
    "payments.view": "View payment records",
    "payments.record": "Record customer payments",
    "jobs.view_all": "View all jobs, not only assigned jobs",
    "jobs.manage": "Manage job details",
    "jobs.assign": "Assign technical leads and workers",
    "jobs.assign_workers": "Assign workers to jobs the user can access",
    "jobs.tasks_manage": "Create and manage job tasks",
    "jobs.tasks_manage_assigned": "Manage tasks on assigned jobs",
    "services.view_all": "View all service contracts and visits",
    "services.manage": "Create and edit service/AMC contracts",
    "services.schedule": "Schedule service visits",
    "services.update_assigned": "Update assigned service visits",
    "assets.view": "View equipment and asset records",
    "assets.manage": "Create and edit equipment and asset records",
    "assets.view_assigned": "View assets linked to assigned jobs or service visits",
    "reports.view": "View management reports",
    "reports.export": "Export reports and records",
    "analytics.view": "View management analytics dashboards",
    "inventory.view": "View inventory and stock balances",
    "inventory.manage": "Create and edit inventory items and suppliers",
    "inventory.purchase": "Create and receive purchase orders",
    "inventory.issue": "Record stock issues, returns and adjustments",
    "costs.view": "View project costs and profitability",
    "costs.manage": "Record and edit project costs",
    "documents.view_all": "View the complete document library",
    "documents.view_assigned": "View documents linked to assigned jobs",
    "documents.upload": "Upload project and customer documents",
    "documents.delete": "Delete documents from the library",
    "tasks.view_all": "View all company tasks",
    "tasks.manage": "Create, assign and manage company tasks",
    "tasks.view_assigned": "View tasks assigned to the employee",
    "tasks.update_assigned": "Update assigned task status",
    "notifications.view": "View personal notifications",
    "employees.performance.view": "View employee workload and performance summaries",
    "settings.company.manage": "Manage company identity, document defaults and bank details",
    "finance.audit.view": "View immutable financial audit history",
    "finance.payment.reverse": "Reverse a recorded payment with an audit reason",
}

PERMISSION_DEPENDENCIES = {
    "clients.manage": {"clients.view"},
    "quotations.create": {"quotations.view", "clients.view"},
    "quotations.edit": {"quotations.view"},
    "quotations.download": {"quotations.view"},
    "quotations.mark_sent": {"quotations.view", "quotations.download"},
    "invoices.create": {"invoices.view", "clients.view"},
    "invoices.edit": {"invoices.view"},
    "invoices.download": {"invoices.view"},
    "invoices.update_status": {"invoices.view"},
    "payments.view": {"invoices.view"},
    "payments.record": {"invoices.view", "payments.view"},
    "jobs.manage": {"jobs.view_all"},
    "jobs.assign": {"jobs.view_all"},
    "jobs.assign_workers": {"jobs.view_assigned"},
    "jobs.tasks_manage": {"jobs.view_all"},
    "jobs.tasks_manage_assigned": {"jobs.view_assigned"},
    "services.manage": {"services.view_all"},
    "services.schedule": {"services.view_all"},
    "services.update_assigned": {"services.view_assigned"},
    "assets.manage": {"assets.view"},
    "assets.view_assigned": {"services.view_assigned"},
    "reports.export": {"reports.view"},
    "inventory.manage": {"inventory.view"},
    "inventory.purchase": {"inventory.view"},
    "inventory.issue": {"inventory.view"},
    "costs.manage": {"costs.view"},
    "documents.upload": {"documents.view_assigned"},
    "documents.delete": {"documents.view_all"},
    "tasks.manage": {"tasks.view_all"},
    "tasks.update_assigned": {"tasks.view_assigned"},
    "finance.payment.reverse": {"payments.view", "payments.record"},
}


def extra_permissions_for(user_or_role) -> set[str]:
    if isinstance(user_or_role, str):
        return set()
    raw = getattr(user_or_role, "extra_permissions", None)
    if raw is None:
        raw = getattr(user_or_role, "extra_permissions_json", "[]")
    try:
        parsed = json.loads(raw or "[]") if isinstance(raw, str) else raw
        extras = {str(item) for item in parsed} if isinstance(parsed, (list, tuple, set)) else set()
    except (TypeError, ValueError):
        extras = set()
    return extras & set(GRANTABLE_BY_MANAGEMENT)


def _role_and_extras(user_or_role):
    if isinstance(user_or_role, str):
        return user_or_role, set()
    return getattr(user_or_role, "role", ""), extra_permissions_for(user_or_role)


def permissions_for(user_or_role) -> set[str]:
    role, extras = _role_and_extras(user_or_role)
    defaults = ROLE_PERMISSIONS.get(role, set())
    if "*" in defaults:
        return {"*"}
    effective = set(defaults) | extras
    changed = True
    while changed:
        changed = False
        for permission in tuple(effective):
            required = PERMISSION_DEPENDENCIES.get(permission, set()) - effective
            if required:
                effective.update(required)
                changed = True
    return effective


def has_permission(user_or_role, permission: str) -> bool:
    permissions = permissions_for(user_or_role)
    return "*" in permissions or permission in permissions


def roles_for_user(user):
    return ROLE_LABELS.get(getattr(user, "role", ""), "Unauthorised")
