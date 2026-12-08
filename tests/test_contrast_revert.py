from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "static" / "app.css").read_text(encoding="utf-8")
BASE = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")

def test_contrast_override_block_is_removed():
    assert "Contrast and legibility refinement" not in CSS
    assert "rgba(255, 250, 243, .25)" not in CSS

def test_layout_stabilization_rules_are_preserved():
    assert "Layout stabilization — v13" in CSS
    assert ".ops-kpi-grid {" in CSS
    assert ".operations-overview-grid {" in CSS
    assert ".invoice-item-row {" in CSS

def test_base_uses_precontrast_shell_with_fresh_cache_key():
    assert "auth-session-pending" in BASE
    assert "filename='app.css') }}?v=21" in BASE
