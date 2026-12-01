"""UI-independent production service layer shared by Streamlit and FastAPI.

Every module here must stay importable without Streamlit, FastAPI or any web
framework: the same functions are used by ``app.py`` and by ``api/``.
"""
from __future__ import annotations

__all__ = [
    "paths",
    "task_context",
    "pipeline_launch",
    "task_manager",
    "run_index",
    "run_detail",
    "case_store",
    "clarification",
    "quality_read",
]
