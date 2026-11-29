"""赤潮派查续办路由：赤潮预警 → 派查单 → 污染源排查受理/回执/批次关闭。

本路由在 main.py 中先于通用资源路由（/api/{module}/{entry_id}）注册，
固定路径不会被动态模块路由抢占。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.schemas import ActionResult
from app.services.dispatch import dispatch_service
from app.services import service_for

router = APIRouter(prefix="/api", tags=["赤潮派查续办"])


class DispatchSubmitPayload(BaseModel):
    red_tide_id: int
    submitted_by: str | None = None


class DispatchAcceptPayload(BaseModel):
    dispatch_no: str
    accepted_by: str
    sea_area: str | None = None


class BatchClosePayload(BaseModel):
    note: str | None = None
    values: dict[str, Any] = Field(default_factory=dict)


@router.post("/red-tide/dispatch", response_model=ActionResult)
def submit_dispatch(payload: DispatchSubmitPayload) -> ActionResult:
    """值班员从赤潮记录提交派查单；同事件重试幂等，只恢复原编号。"""
    order, message = dispatch_service.submit_dispatch(
        payload.red_tide_id, payload.submitted_by
    )
    return ActionResult(ok=order is not None, message=message, entry=order)


@router.get("/red-tide/dispatch")
def list_dispatch(status: str | None = None) -> dict[str, Any]:
    """派查单清单：值班页与排查页刷新后据此核对现场是否已接手。"""
    items = dispatch_service.list_orders(status=status)
    return {"items": items, "total": len(items)}


@router.get("/red-tide/dispatch/by-event/{red_tide_id}")
def get_dispatch_by_event(red_tide_id: int) -> dict[str, Any]:
    """按赤潮事件身份查询派查状态；未派查时 dispatched=False。"""
    order = dispatch_service.get_order_by_event(red_tide_id)
    if order is None:
        return {
            "dispatched": False,
            "order": None,
            "message": f"赤潮事件 {red_tide_id} 尚未提交派查单",
        }
    return {"dispatched": True, "order": order, "message": order["guidance"]}


@router.get("/red-tide/dispatch/{order_id}")
def get_dispatch(order_id: int) -> dict[str, Any]:
    order = dispatch_service.get_order_by_id(order_id)
    if order is None:
        return {"ok": False, "message": f"派查单 {order_id} 不存在", "order": None}
    return {"ok": True, "message": order["guidance"], "order": order}


@router.post("/red-tide/dispatch/accept")
def accept_dispatch(payload: DispatchAcceptPayload) -> dict[str, Any]:
    """污染源排查现场按派查编号受理，生成排查记录与现场回执。"""
    order, pollution, message = dispatch_service.accept_dispatch(
        payload.dispatch_no.strip(), payload.accepted_by, payload.sea_area
    )
    return {
        "ok": order is not None,
        "message": message,
        "order": order,
        "pollution": pollution,
    }


@router.post("/pollution-source/dispatch-batch/{entry_id}/close", response_model=ActionResult)
def close_dispatch_batch(entry_id: int, payload: BatchClosePayload) -> ActionResult:
    """关闭异常批次：受理记录归档，现场回执与实际接手人继续留存、可查。"""
    service = service_for("pollution_source")
    entry, message = service.close_dispatch_batch(entry_id, payload.note)
    return ActionResult(ok=entry is not None, message=message, entry=entry)
