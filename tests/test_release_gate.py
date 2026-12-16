"""Managed web processes require explicit, commit-specific approvals."""
from pathlib import Path
import runpy

import pytest


@pytest.mark.parametrize(("provider", "commit_key"), [
    ("RAILWAY_ENVIRONMENT_ID", "RAILWAY_GIT_COMMIT_SHA"),
    ("RENDER", "RENDER_GIT_COMMIT"),
])
def test_managed_startup_requires_an_exact_approved_commit(monkeypatch, provider, commit_key):
    for key in ("RAILWAY_ENVIRONMENT_ID", "RAILWAY_GIT_COMMIT_SHA", "RENDER",
                "RENDER_GIT_COMMIT", "APP_APPROVED_RELEASE_SHA"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(provider, "synthetic-environment")
    on_starting = runpy.run_path(str(Path(__file__).resolve().parents[1] / "gunicorn.conf.py"))["on_starting"]

    with pytest.raises(RuntimeError, match="Release blocked"):
        on_starting(None)
    monkeypatch.setenv(commit_key, "a" * 40)
    monkeypatch.setenv("APP_APPROVED_RELEASE_SHA", "b" * 40)
    with pytest.raises(RuntimeError, match="Release blocked"):
        on_starting(None)
    monkeypatch.setenv("APP_APPROVED_RELEASE_SHA", "a" * 40)
    on_starting(None)
