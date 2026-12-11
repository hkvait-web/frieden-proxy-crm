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
        "dashboard.view", "clients.view", "clients.manage",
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
        "quickjobs.view", "quickjobs.manage", "quickjobs.payments", "quickjobs.approve", "sales.view",
    },
    "technical": {
        "jobs.view_assigned", "jobs.update_assigned", "jobs.assign_workers", "jobs.tasks_manage_assigned",
        "services.view_assigned", "services.update_assigned", "assets.view_assigned",
        "inventory.view", "tasks.view_assigned", "tasks.update_assigned", "documents.view_assigned", "notifications.view",
        "quickjobs.view_assigned", "quickjobs.update_assigned",
    },
    "worker": {
        "jobs.view_assigned", "jobs.update_assigned", "services.view_assigned", "services.update_assigned",
        "tasks.view_assigned", "tasks.update_assigned", "documents.view_assigned", "notifications.view",
        "quickjobs.view_assigned", "quickjobs.update_assigned",
    },
}

# Hard rules that no individual grant can override.
# * Workers can never assign people to anything.
# * Only Management / Platform Owner can approve a finished repair.
ROLE_BLOCKED_PERMISSIONS = {
    "worker": {"jobs.assign", "jobs.assign_workers", "tasks.manage", "services.schedule", "quickjobs.approve"},
    "technical": {"quickjobs.approve"},
}
ASSIGNMENT_PERMISSIONS = ("jobs.assign", "jobs.assign_workers", "tasks.manage", "services.schedule")

# Management may grant operational features, but never platform-owner or
# account-provisioning powers, internal quotation approval, or permission admin.
GRANTABLE_BY_MANAGEMENT = {
    "clients.view": "View the client portfolio",
    "clients.manage": "Create and edit client profiles",
    "quotations.view": "View quotations",
    "quotations.create": "Create quotations",
    "quotations.edit": "Edit draft quotations",
    "quotations.approve": "Approve quotations and use the Pending approvals tab",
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
    "jobs.assign": "Assign ANY staff member to jobs, visits and tasks (managers)",
    "jobs.assign_workers": "Assign technicians and workers to jobs the user can access",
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
    "quickjobs.view": "View Quick Jobs (daily repairs)",
    "quickjobs.manage": "Create Quick Jobs and add charges and costs",
    "quickjobs.payments": "Record customer payments on Quick Jobs",
    "quickjobs.view_assigned": "View the repairs assigned to the person",
    "quickjobs.update_assigned": "Work on assigned repairs and send them for approval",
    "quickjobs.approve": "Approve finished repairs (Repair overview tab)",
    "sales.view": "View the Sales & profit page and Quick Job profit figures",
}

# Groups used by the access-control matrix (label, [permission keys]).
PERMISSION_GROUPS = [
    ("Clients", ["clients.view", "clients.manage"]),
    ("Quotations", ["quotations.view", "quotations.create", "quotations.edit", "quotations.approve",
                    "quotations.mark_sent", "quotations.download"]),
    ("Invoices & payments", ["invoices.view", "invoices.create", "invoices.edit", "invoices.download",
                             "invoices.update_status", "payments.view", "payments.record"]),
    ("Quick Jobs & sales", ["quickjobs.view", "quickjobs.manage", "quickjobs.payments", "quickjobs.view_assigned",
                           "quickjobs.update_assigned", "quickjobs.approve", "sales.view"]),
    ("Jobs & projects", ["jobs.view_all", "jobs.manage", "jobs.assign", "jobs.assign_workers",
                         "jobs.tasks_manage", "jobs.tasks_manage_assigned"]),
    ("Services & assets", ["services.view_all", "services.manage", "services.schedule",
                           "services.update_assigned", "assets.view", "assets.manage", "assets.view_assigned"]),
    ("Inventory & purchasing", ["inventory.view", "inventory.manage", "inventory.purchase", "inventory.issue"]),
    ("Costs & documents", ["costs.view", "costs.manage", "documents.view_all", "documents.view_assigned",
                           "documents.upload", "documents.delete"]),
    ("Tasks & reports", ["tasks.view_all", "tasks.manage", "tasks.view_assigned", "tasks.update_assigned",
                         "reports.view", "reports.export", "analytics.view", "notifications.view",
                         "employees.performance.view"]),
]

# Only the Platform Owner can hand these out; Management can delegate the rest.
OWNER_ONLY_DELEGATION = {"quotations.approve", "sales.view"}

PERMISSION_DEPENDENCIES = {
    "clients.manage": {"clients.view"},
    "quotations.create": {"quotations.view", "clients.view"},
    "quotations.edit": {"quotations.view"},
    "quotations.download": {"quotations.view"},
    "quotations.approve": {"quotations.view"},
    "quotations.mark_sent": {"quotations.view", "quotations.download"},
    "quickjobs.manage": {"quickjobs.view"},
    "quickjobs.payments": {"quickjobs.view"},
    "quickjobs.approve": {"quickjobs.view"},
    "quickjobs.update_assigned": {"quickjobs.view_assigned"},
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
}


def _json_permission_set(raw) -> set[str]:
    try:
        parsed = json.loads(raw or "[]") if isinstance(raw, str) else raw
        return {str(item) for item in parsed} if isinstance(parsed, (list, tuple, set)) else set()
    except (TypeError, ValueError):
        return set()


def extra_permissions_for(user_or_role) -> set[str]:
    """Permissions granted to a person on top of their role preset."""
    if isinstance(user_or_role, str):
        return set()
    raw = getattr(user_or_role, "extra_permissions", None)
    if raw is None:
        raw = getattr(user_or_role, "extra_permissions_json", "[]")
    return _json_permission_set(raw) & set(GRANTABLE_BY_MANAGEMENT)


def denied_permissions_for(user_or_role) -> set[str]:
    """Role-preset permissions the Platform Owner has switched off for one person."""
    if isinstance(user_or_role, str):
        return set()
    return _json_permission_set(getattr(user_or_role, "denied_permissions", "[]")) & set(GRANTABLE_BY_MANAGEMENT)


def _role_and_extras(user_or_role):
    if isinstance(user_or_role, str):
        return user_or_role, set()
    return getattr(user_or_role, "role", ""), extra_permissions_for(user_or_role)


def permissions_for(user_or_role) -> set[str]:
    """Role preset + individual grants - individual restrictions.

    Dependencies are honoured in both directions: granting a permission also
    grants what it needs, and removing a permission also removes everything
    that cannot work without it.
    """
    role, extras = _role_and_extras(user_or_role)
    defaults = ROLE_PERMISSIONS.get(role, set())
    if "*" in defaults:
        return {"*"}
    blocked = ROLE_BLOCKED_PERMISSIONS.get(role, set())
    effective = (set(defaults) | extras) - blocked
    changed = True
    while changed:
        changed = False
        for permission in tuple(effective):
            required = PERMISSION_DEPENDENCIES.get(permission, set()) - effective
            if required:
                effective.update(required)
                changed = True
    denied = denied_permissions_for(user_or_role)
    if denied:
        effective -= denied
        changed = True
        while changed:
            changed = False
            for permission in tuple(effective):
                if not PERMISSION_DEPENDENCIES.get(permission, set()) <= effective:
                    effective.discard(permission)
                    changed = True
    return effective


def has_permission(user_or_role, permission: str) -> bool:
    permissions = permissions_for(user_or_role)
    return "*" in permissions or permission in permissions


def roles_for_user(user):
    return ROLE_LABELS.get(getattr(user, "role", ""), "Unauthorised")


def blocked_for_role(role: str) -> set[str]:
    """Permissions that can never be granted to this role (shown locked in Access control)."""
    return set(ROLE_BLOCKED_PERMISSIONS.get(role, set()))
