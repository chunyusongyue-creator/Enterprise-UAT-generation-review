"""FastAPI service layer for the enterprise React workbench.

No bank rule, validator, repair or prompt lives here: routers call the shared
production services in ``uat_services`` / ``src.uat_chat``, which in turn call
``ai_main.py`` through the existing detached pipeline supervisor.
"""
from __future__ import annotations

__all__ = ["main", "create_app"]


def create_app():
    from .main import create_app as _create_app
    return _create_app()
