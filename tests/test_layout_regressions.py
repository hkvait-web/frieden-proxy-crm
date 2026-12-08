"""Regression guards for the operations page layout classes."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "static" / "app.css").read_text(encoding="utf-8")
BASE = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")


def _has_rule(selector: str) -> bool:
    return selector in CSS


def test_amc_and_shared_operations_layouts_have_real_grid_rules():
    for selector in (
        ".ops-kpi-grid {",
        ".ops-section {",
        ".ops-detail-grid {",
        ".service-visit-line {",
        ".service-visit-update {",
        ".service-status {",
        ".heading-count {",
        ".quote-form-layout {",
        ".invoice-totals-inputs {",
    ):
        assert _has_rule(selector), f"Missing layout rule: {selector}"


def test_overview_operations_widgets_have_layout_rules():
    for selector in (
        ".operations-overview-grid {",
        ".operations-upcoming-grid {",
        ".operations-metric-grid {",
        ".operations-metric {",
        ".operations-finance-strip {",
        ".job-status-chart {",
        ".job-status-chart-row {",
        ".job-status-track {",
        ".job-status-fill {",
        ".finance-currency-list {",
    ):
        assert _has_rule(selector), f"Missing dashboard rule: {selector}"


def test_invoice_line_items_use_their_own_four_column_layout():
    assert ".invoice-item-row {" in CSS
    assert "minmax(130px,1fr) 38px" in CSS


def test_layouts_include_tablet_and_mobile_breakpoints():
    assert "@media (max-width: 1100px)" in CSS
    assert "@media (max-width: 720px)" in CSS
    assert "@media (max-width: 390px)" in CSS


def test_stylesheet_cache_version_is_bumped():
    assert "filename='app.css') }}?v=21" in BASE


def test_financial_audit_panel_keeps_filters_and_long_text_inside_borders():
    audit = (ROOT / "templates" / "financial_audit.html").read_text(encoding="utf-8")
    for marker in ("financial-audit-panel", "financial-audit-filter-bar", "financial-audit-table"):
        assert marker in audit
    for selector in (
        ".financial-audit-panel {",
        ".financial-audit-filter-bar {",
        ".financial-audit-table th,",
        "overflow-wrap: anywhere;",
        "@media (max-width: 600px)",
    ):
        assert selector in CSS


def test_maintenance_pages_have_scoped_overflow_and_wrapping_rules():
    expected_templates = {
        "company_settings.html": "company-settings-panel",
        "backup_center.html": "backup-center-panel",
        "system_monitor.html": "system-monitor-panel",
        "security_events.html": "security-events-panel",
    }
    for filename, marker in expected_templates.items():
        template = (ROOT / "templates" / filename).read_text(encoding="utf-8")
        assert marker in template, f"Missing scoped layout class in {filename}"
    for selector in (
        ".company-settings-panel,",
        ".backup-center-panel,",
        ".system-monitor-panel,",
        ".security-events-panel {",
        ".system-monitor-table-wrap,",
        ".security-events-table-wrap,",
        "overflow-wrap: anywhere;",
    ):
        assert selector in CSS, f"Missing maintenance layout rule: {selector}"


def test_sidebar_scroll_position_is_preserved_across_navigation():
    js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    assert "frieden_proxy_sidebar_scroll_top" in js
    assert "sessionStorage.setItem(sidebarScrollKey" in js
    assert "sessionStorage.getItem(sidebarScrollKey)" in js
    assert "sidebar.scrollTop = Math.max(0, Number(savedSidebarTop) || 0)" in js
    assert "sidebar.scrollTop += linkRect.bottom - sidebarRect.bottom" in js


def test_navigation_script_cache_version_is_bumped():
    assert "filename='app.js') }}?v=4" in BASE
