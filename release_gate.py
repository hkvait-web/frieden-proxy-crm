"""Require explicit authorization for an exact managed Git release."""
import os
import re


def require_approved_release(commit):
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or commit != os.getenv("APP_APPROVED_RELEASE_SHA"):
        raise RuntimeError("Release blocked. An operator must approve this exact Git commit.")
