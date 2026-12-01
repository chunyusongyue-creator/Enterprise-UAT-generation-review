"""Global task/stop control and real system monitoring."""
from __future__ import annotations

from fastapi import APIRouter

from uat_services import control, monitor, scheduler

from .. import errors
from ..schemas import GlobalStopIn, LimitsIn

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/status")
def get_status() -> dict:
    return monitor.status()


@router.get("/monitor")
def get_monitor() -> dict:
    return monitor.monitor()


@router.post("/stop-all")
def stop_all(payload: GlobalStopIn | None = None) -> dict:
    reason = (payload.reason if payload else "") or "operator stop"
    result = scheduler.request_stop_all_graceful(reason)
    return {"ok": True, **result, "status": monitor.status()}


@router.post("/emergency-stop")
def emergency_stop(payload: GlobalStopIn | None = None) -> dict:
    reason = (payload.reason if payload else "") or "emergency stop"
    result = scheduler.stop_all(reason)
    return {"ok": True, **result, "status": monitor.status()}


@router.post("/block-models")
def block_models(payload: GlobalStopIn | None = None) -> dict:
    """Block NEW model requests without terminating running processes."""
    reason = (payload.reason if payload else "") or "operator block"
    state = control.block(reason, stop_scope="new_requests")
    return {"ok": True, "control": state, "status": monitor.status()}


@router.post("/allow-models")
def allow_models() -> dict:
    result = scheduler.allow_models()
    return {"ok": True, **result, "status": monitor.status()}


@router.patch("/limits")
def set_limits(payload: LimitsIn) -> dict:
    if (payload.concurrency_limit is None and payload.codebuddy_limit is None
            and payload.task_time_limit_minutes is None):
        raise errors.bad_request("没有提交任何限制项。", "EMPTY_LIMITS")
    state = control.set_limits(
        concurrency_limit=payload.concurrency_limit,
        codebuddy_limit=payload.codebuddy_limit,
        task_time_limit_minutes=payload.task_time_limit_minutes)
    return {"ok": True, "control": state, "status": monitor.status()}


@router.get("/queue")
def get_queue() -> dict:
    return scheduler.snapshot()
