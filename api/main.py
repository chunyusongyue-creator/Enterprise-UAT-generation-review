"""FastAPI application: routes, timing, errors and the built React shell."""
from __future__ import annotations

import json
import re
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import os

from uat_services import control, paths, run_lock, scheduler

from . import errors

_TIMING_LOCK = threading.Lock()
_TIMING_FILE = paths.OUTPUT_DIR / "_web_api_timing.jsonl"
_TIMING_MAX_BYTES = 5 * 1024 * 1024


def _record_timing(entry: dict) -> None:
    """Lightweight request timing to locate slow history switching later."""
    try:
        with _TIMING_LOCK:
            paths.ensure_dir(paths.OUTPUT_DIR)
            try:
                if _TIMING_FILE.is_file() and _TIMING_FILE.stat().st_size > _TIMING_MAX_BYTES:
                    _TIMING_FILE.replace(_TIMING_FILE.with_suffix(".jsonl.1"))
            except OSError:
                pass
            with _TIMING_FILE.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _install_middleware(app: FastAPI) -> None:
    _RUN_PATH = re.compile(r"^/api/(?:runs|tasks)/([^/]+)(?:/|$)")
    _WRITE_METHODS = {"POST", "PATCH", "PUT", "DELETE"}

    @app.middleware("http")
    async def run_write_lock(request: Request, call_next):
        # One exclusive write scope per Run, enforced for every mutating API.
        # Different Runs never block each other.
        match = _RUN_PATH.match(request.url.path)
        if request.method in _WRITE_METHODS and match:
            run_id = match.group(1)
            if run_id not in ("", "system") and not run_id.startswith("_"):
                try:
                    with run_lock.run_lock(run_id, purpose=request.url.path):
                        return await call_next(request)
                except run_lock.RunBusyError as exc:
                    return JSONResponse(status_code=409, content={
                        "error": {"code": "RUN_WRITE_BUSY",
                                  "message": "该 Run 正在被另一个写操作处理，请稍后重试。",
                                  "detail": str(exc)}})
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173",
                       "http://127.0.0.1:8765", "http://localhost:8765"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*", "X-UAT-Client"],
        expose_headers=["X-Process-Time-Ms"],
    )

    @app.middleware("http")
    async def timing(request: Request, call_next):
        started = time.perf_counter()
        response = await call_next(request)
        elapsed = (time.perf_counter() - started) * 1000.0
        response.headers["X-Process-Time-Ms"] = "%.1f" % elapsed
        if request.url.path.startswith("/api/") and request.url.path not in (
                "/api/config/health", "/api/tasks"):
            route = request.scope.get("route")
            template = getattr(route, "path", request.url.path)
            _record_timing({
                "at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "method": request.method,
                "route": template,
                "status": response.status_code,
                "ms": round(elapsed, 1),
                "client": str(request.headers.get("x-uat-client") or "default")[:64],
            })
        return response


def _install_handlers(app: FastAPI) -> None:
    @app.exception_handler(errors.ApiError)
    async def api_error_handler(_request: Request, exc: errors.ApiError):
        return JSONResponse(status_code=exc.status_code, content={
            "error": {"code": exc.code, "message": exc.message, "detail": exc.detail}})

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={
            "error": {"code": "VALIDATION_ERROR",
                      "message": "请求参数校验失败。",
                      "detail": [{ "loc": list(item.get("loc") or []),
                                   "msg": str(item.get("msg") or "")}
                                 for item in exc.errors()]}})

    @app.exception_handler(KeyError)
    async def key_handler(_request: Request, exc: KeyError):
        return JSONResponse(status_code=404, content={
            "error": {"code": "NOT_FOUND", "message": "资源不存在：%s" % (exc.args[0] if exc.args else "")}})

    @app.exception_handler(Exception)
    async def unhandled_handler(_request: Request, exc: Exception):
        return JSONResponse(status_code=500, content={
            "error": {"code": "INTERNAL_ERROR",
                      "message": "%s: %s" % (type(exc).__name__, str(exc)[:500])}})


def _frontend_dist():
    dist = paths.PROJECT_ROOT / "frontend" / "dist"
    return dist if (dist / "index.html").is_file() else None


def _install_frontend(app: FastAPI) -> None:
    dist = _frontend_dist()
    if dist is None:
        @app.get("/")
        def placeholder():
            return {"app": "Bank AI UAT V2 API",
                    "message": "前端尚未构建。请运行 start_v2.ps1（会自动构建 frontend）。",
                    "docs": "/api/docs"}
        return
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise errors.not_found("接口不存在：/%s" % full_path, "API_NOT_FOUND")
        candidate = (dist / full_path).resolve()
        if full_path and paths.is_within(candidate, dist) and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(dist / "index.html"))


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    paths.ensure_runtime_dirs()
    scheduler.start_worker()
    try:
        yield
    finally:
        scheduler.stop_worker()


def create_app() -> FastAPI:
    paths.ensure_runtime_dirs()
    # The Streamlit app and ai_main.py load the project .env.  The FastAPI
    # process must do the same, otherwise in-process AI Chat / clarification
    # checks see no provider credential even though generation workers do.
    try:
        from dotenv import load_dotenv
        load_dotenv(paths.PROJECT_ROOT / ".env", override=False)
    except (ImportError, OSError):
        pass
    # Every in-process model client (AI Chat, clarification validation,
    # independent scoring) checks the same admission file before each call.
    os.environ.setdefault("UAT_REQUEST_GATE", "1")
    os.environ["UAT_MODEL_ADMISSION_FILE"] = str(control.control_path())
    app = FastAPI(
        title="Bank AI UAT V2 API",
        version="2.1.0",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=_lifespan,
    )
    _install_middleware(app)
    _install_handlers(app)

    from .routers import (cases, chat, config, export, extras, quality, runs,
                          scoring, system, tasks, uploads, workspaces)
    for module in (config, uploads, workspaces, tasks, runs, cases, chat, quality,
                   export, scoring, system, extras):
        app.include_router(module.router)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "service": "bank-ai-uat-v2",
                "ai_main": paths.AI_MAIN_FILE.is_file(),
                "frontend_built": _frontend_dist() is not None,
                "local_only": True}

    _install_frontend(app)
    return app


app = create_app()


def run() -> None:
    import uvicorn
    import os
    host = os.environ.get("UAT_WEB_HOST", "127.0.0.1")
    port = int(os.environ.get("UAT_WEB_PORT", "8765"))
    uvicorn.run("api.main:app", host=host, port=port, reload=False, log_level="info")


if __name__ == "__main__":
    run()
