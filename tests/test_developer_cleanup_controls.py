"""Static safety checks for Platform Owner data-cleanup routes and screen."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_SOURCE = (ROOT / "app.py").read_text(encoding="utf-8")
BASE_SOURCE = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
TOOLS_SOURCE = (ROOT / "templates" / "developer_tools.html").read_text(encoding="utf-8")
TREE = ast.parse(APP_SOURCE)


def _route_function(endpoint):
    for node in ast.walk(TREE):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute):
                if decorator.func.attr in {"get", "post", "route"} and decorator.args:
                    if isinstance(decorator.args[0], ast.Constant) and decorator.args[0].value == endpoint:
                        return node
    raise AssertionError(f"Route not found: {endpoint}")


def _decorator_names(node):
    names = []
    for decorator in node.decorator_list:
        if isinstance(decorator, ast.Call):
            target = decorator.func
        else:
            target = decorator
        if isinstance(target, ast.Name):
            names.append(target.id)
        elif isinstance(target, ast.Attribute):
            names.append(target.attr)
    return names


def test_developer_cleanup_pages_and_mutations_are_platform_owner_only():
    for endpoint in (
        "/owner/developer-tools",
        "/owner/developer-tools/delete",
        "/owner/developer-tools/reset",
    ):
        assert "owner_required" in _decorator_names(_route_function(endpoint))


def test_developer_navigation_is_conditioned_on_owner_role():
    assert "{% if current_user.role == 'owner' %}" in BASE_SOURCE
    assert "url_for('developer_tools')" in BASE_SOURCE


def test_selective_deletion_requires_password_exact_record_and_reason():
    route = _route_function("/owner/developer-tools/delete")
    names = {node.id for node in ast.walk(route) if isinstance(node, ast.Name)}
    attributes = {node.attr for node in ast.walk(route) if isinstance(node, ast.Attribute)}
    assert {"typed_confirmation", "expected_confirmation", "reason"}.issubset(names)
    assert "check_password" in attributes
    assert "DeveloperAuditLog" in APP_SOURCE


def test_full_reset_confirmation_and_password_are_required_and_owner_is_preserved():
    route = _route_function("/owner/developer-tools/reset")
    source = ast.get_source_segment(APP_SOURCE, route)
    assert 'RESET ALL OPERATIONAL DATA' in source
    assert 'check_password' in source
    assert 'User.role != "owner"' in APP_SOURCE
    assert "Platform Owner account" in TOOLS_SOURCE


def test_reset_model_order_covers_all_operational_modules_before_parents():
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == "_reset_operational_workspace")
    assignment = next(n for n in ast.walk(node) if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "model_order" for t in n.targets))
    model_order = [elt.id for elt in assignment.value.elts]
    required = {
        "DocumentRecord", "WorkTask", "Notification", "ServiceVisit", "AssetDevice", "ServiceContract",
        "ProjectCost", "JobTask", "ProjectUpdate", "StockMovement", "PurchaseOrderItem", "PurchaseOrder",
        "InventoryItem", "Supplier", "Payment", "InvoiceItem", "InvoiceStatusHistory", "Invoice",
        "QuotationItem", "QuotationStatusHistory", "QuotationEmailLog", "Meeting", "ClientStatusHistory",
        "Project", "Quotation", "Client",
    }
    assert required.issubset(set(model_order))
    assert model_order.index("DocumentRecord") < model_order.index("Client")
    assert model_order.index("Payment") < model_order.index("Invoice")
    assert model_order.index("Invoice") < model_order.index("Quotation")
    assert model_order.index("Project") < model_order.index("Quotation")
    assert model_order.index("Quotation") < model_order.index("Client")
    assert "User" not in model_order


def test_developer_screen_has_selective_delete_full_reset_and_audit_log():
    assert "developer_delete_record" in TOOLS_SOURCE
    assert "developer_reset_workspace" in TOOLS_SOURCE
    assert "Developer audit log" in TOOLS_SOURCE
    assert "owner_password" in TOOLS_SOURCE
    assert "confirm_value" in TOOLS_SOURCE
