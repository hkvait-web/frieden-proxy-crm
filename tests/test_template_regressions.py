"""Template-level regression checks for routes with non-FormData GET contexts."""
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _template_environment():
    env = Environment(loader=FileSystemLoader(PROJECT_ROOT / "templates"))
    env.filters["category_label"] = lambda value: {
        "new": "New lead", "yellow": "Follow-up", "green": "Business won", "red": "At risk"
    }.get(value, str(value or "New lead"))
    return env


def _base_context():
    today = date.today()
    return {
        "current_user": SimpleNamespace(is_authenticated=True, role="management", full_name="Test Manager"),
        "session": {},
        "csrf_token": lambda: "test-csrf-token",
        "today": today,
        "current_year": today.year,
        "clients_count": 0,
        "role_labels": {"management": "Management"},
        "can_access": lambda _permission: True,
        "get_flashed_messages": lambda **_kwargs: [],
        "url_for": lambda _endpoint, **_kwargs: "#",
        "request": SimpleNamespace(endpoint="new_invoice", args={}),
    }


def test_new_invoice_template_renders_with_plain_empty_mapping():
    """A GET request must render even when its form data is an ordinary empty dict."""
    context = _base_context()
    context.update({
        "clients": [],
        "quotes": [],
        "selected_quote": None,
        "form_data": {},
    })
    rendered = _template_environment().get_template("invoice_form.html").render(**context)
    assert "Create an" in rendered
    assert "Invoice items" in rendered
    assert "Save invoice draft" in rendered


def test_invoice_form_explains_advance_receipt_and_auto_project_reference():
    context = _base_context()
    context.update({"clients": [], "quotes": [], "selected_quote": None, "selected_project": None, "form_data": {}})
    rendered = _template_environment().get_template("invoice_form.html").render(**context)
    assert "Enter only an amount already received" in rendered
    assert 'name="project_reference"' in rendered
    assert 'readonly' in rendered


def test_payment_ledger_displays_advance_and_regular_payment_type():
    rendered = _template_environment().get_template("payments.html").render(
        **_base_context(), payments=[], search="", selected_method="", selected_type="", start_date=None, end_date=None, totals=[], currency_summaries=[], can_record=True
    )
    assert "Advances paid during invoice creation" in rendered


def test_payment_type_forward_migration_is_present():
    source = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    assert 'add_missing_columns("payment"' in source
    assert "payment_type\": \"VARCHAR(20) NOT NULL DEFAULT 'Payment'\"" in source


def test_every_application_template_compiles():
    env = _template_environment()
    template_dir = PROJECT_ROOT / "templates"
    template_names = sorted(path.name for path in template_dir.glob("*.html"))
    assert len(template_names) >= 25
    for template_name in template_names:
        env.get_template(template_name)


def test_six_new_modules_are_reachable_from_navigation_and_have_templates():
    base = (PROJECT_ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    expected = {
        "inventory": "Inventory & stock",
        "purchase_orders": "Purchase orders",
        "profitability": "Project profitability",
        "documents": "Document library",
        "tasks": "Tasks & follow-ups",
        "team_performance": "Employee workload",
    }
    for endpoint, label in expected.items():
        assert f"url_for('{endpoint}')" in base
        assert label in base
    for template_name in ("inventory.html", "purchase_orders.html", "profitability.html", "documents.html", "tasks.html", "team_performance.html", "notifications.html"):
        assert (PROJECT_ROOT / "templates" / template_name).is_file()


def test_document_library_stores_file_bytes_in_database_and_defers_them_in_list_query():
    source = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    assert "file_data = db.Column(db.LargeBinary, nullable=False)" in source
    assert "DocumentRecord.query.options(load_only(" in source
    assert "DocumentRecord.file_data" not in source.split("DocumentRecord.query.options(load_only(", 1)[1].split("))", 1)[0]


def test_dashboard_has_finance_inventory_profitability_and_workload_views():
    dashboard = (PROJECT_ROOT / "templates" / "dashboard.html").read_text(encoding="utf-8")
    for feature in ("Finance & collections", "Monthly LKR collections", "Stock requiring attention", "Estimated gross profitability", "Tasks & employee workload"):
        assert feature in dashboard
    assert "collected_month_payment_count" in dashboard


def test_all_named_url_for_endpoints_exist_in_application_source():
    import ast
    import re
    source = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    function_names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    referenced = set(re.findall(r"url_for\(['\"]([^'\"]+)", source)) - {"static"}
    assert referenced.issubset(function_names), sorted(referenced - function_names)


def test_new_operations_routes_have_authentication_or_permission_guards():
    import ast
    source = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    expected = {
        "inventory", "purchase_orders", "receive_purchase_order", "profitability", "create_project_cost",
        "documents", "document_download", "document_delete", "tasks", "update_work_task_status",
        "notifications", "mark_notification_read", "team_performance",
    }
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in expected:
            found[node.name] = [ast.unparse(decorator) for decorator in node.decorator_list]
    assert expected == set(found)
    for name, decorators in found.items():
        assert any(
            token in decorator
            for decorator in decorators
            for token in ("login_required", "permission_required")
        ), f"{name} has no visible authentication/permission decorator"


def test_worker_document_upload_requires_an_assigned_project_link():
    source = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    assert 'if not has_permission(current_user, "documents.view_all"):' in source
    assert 'if not project or not project_visible_to_user(project, current_user):' in source


def test_purchase_orders_can_be_linked_to_projects_and_validate_currency():
    source = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    template = (PROJECT_ROOT / "templates" / "purchase_orders.html").read_text(encoding="utf-8")
    assert 'project_id = request.form.get("project_id", type=int)' in source
    assert 'project_id=project.id if project else None' in source
    assert 'project.source_quotation.currency != currency' in source
    assert 'name="project_id"' in template


def test_zero_minimum_stock_does_not_create_false_low_stock_alerts():
    source = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    assert "threshold > 0 and Decimal(str(self.stock_qty or 0)) <= threshold" in source
    assert "InventoryItem.minimum_stock > 0" in source


def test_document_list_defers_database_blob_until_download():
    source = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    deferred_columns = source.split("DocumentRecord.query.options(load_only(", 1)[1].split("))", 1)[0]
    assert "DocumentRecord.file_data" not in deferred_columns
    assert "io.BytesIO(document.file_data)" in source


def test_overview_renders_with_empty_portfolio_and_all_six_modules_enabled():
    from datetime import date
    from types import SimpleNamespace
    env = _template_environment()
    common = _base_context()
    common.update({
        "current_user": SimpleNamespace(is_authenticated=True, role="management", full_name="Test Manager", email="manager@example.com", id=1, avatar_data=None),
        "request": SimpleNamespace(endpoint="dashboard", args={}),
        "unread_notifications_count": 0,
    })
    context = {
        **common,
        "total": 0, "new_leads": 0, "green": 0, "yellow": 0, "red": 0,
        "donut_gradient": "conic-gradient(#ddd 0 100%)", "relationship_segments": [
            {"label": "New Lead", "count": 0, "percent": 0, "color": "#888"},
            {"label": "Follow-up", "count": 0, "percent": 0, "color": "#888"},
            {"label": "Business Won", "count": 0, "percent": 0, "color": "#888"},
            {"label": "At Risk", "count": 0, "percent": 0, "color": "#888"},
        ],
        "followups": [], "quotation_followups": [], "recent_clients": [],
        "overdue_count": 0, "active_projects": 0, "won_projects": 0,
        "pending_quote_count": 0, "accepted_quote_count": 0, "pending_quote_values": [],
        "accepted_quote_values": [], "expired_quote_count": 0,
        "outstanding_invoice_count": 0, "overdue_invoice_count": 0, "outstanding_invoice_values": [],
        "active_job_count": 0, "overdue_job_count": 0, "job_status_rows": [("Awarded", 0), ("Completed", 0)],
        "job_status_max": 1, "active_contract_count": 0, "expiring_contract_count": 0,
        "upcoming_service_visits": [], "service_due_count": 0, "active_asset_count": 0,
        "collected_month_values": [], "collected_month_payment_count": 0,
        "total_inventory_items": 0, "can_view_management_analytics": True,
        "monthly_collection_chart": [], "open_work_task_count": 0, "overdue_work_task_count": 0,
        "low_stock_items": [], "active_purchase_order_count": 0, "inventory_value_rows": [],
        "profitability_summaries": [], "upcoming_work_tasks": [], "my_open_task_count": 0,
    }
    rendered = env.get_template("dashboard.html").render(**context)
    assert "Business" in rendered and "pipeline" in rendered
    assert "Monthly LKR collections" in rendered
    assert "Estimated gross profitability" in rendered


def test_all_six_module_templates_render_empty_states():
    from datetime import date
    env = _template_environment()
    base = _base_context()
    base.update({
        "current_user": SimpleNamespace(is_authenticated=True, role="management", full_name="Test Manager", email="manager@example.com", id=1, avatar_data=None),
        "request": SimpleNamespace(endpoint="inventory", args={}),
        "unread_notifications_count": 0,
    })
    contexts = {
        "inventory.html": dict(items=[], suppliers=[], movements=[], low_stock_items=[], search="", can_manage=True, can_issue=True, projects=[]),
        "purchase_orders.html": dict(orders=[], suppliers=[], items=[], projects=[], form_data={}, form_lines=[]),
        "profitability.html": dict(rows=[], totals={}),
        "documents.html": dict(documents=[], search="", clients=[], projects=[], quotations=[], invoices=[], contracts=[], assets=[], can_upload=True, can_delete=True),
        "tasks.html": dict(tasks=[], selected_status="", users=[], projects=[], clients=[], can_manage=True),
        "notifications.html": dict(notifications=[]),
        "team_performance.html": dict(results=[]),
    }
    for template_name, specific in contexts.items():
        rendered = env.get_template(template_name).render(**base, **specific)
        assert "FRIEDEN PROXY" in rendered, template_name
