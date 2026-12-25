"""Runtime configuration for Khagaria Smart Cashbook."""

from __future__ import annotations

import os


def get_mode() -> str:
    """Return 'production' or 'demo'. Default is production for real office use."""
    raw = (os.environ.get("CASHBOOK_MODE") or "production").strip().lower()
    return "demo" if raw == "demo" else "production"


def is_demo() -> bool:
    return get_mode() == "demo"


def is_production() -> bool:
    return get_mode() == "production"
