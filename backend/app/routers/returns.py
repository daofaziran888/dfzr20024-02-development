"""归还工作台路由：馆员归还签收与库房上架交接。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.returns import return_service

router = APIRouter(prefix="/api/return", tags=["归还工作台"])


class ReceivePayload(BaseModel):
    lend_id: int
    returned_count: int = Field(description="本次实际归还册数")
    condition: str = Field(description="归还时的保存情况")
    librarian: str | None = None
    client_token: str | None = Field(default=None, description="幂等令牌，中断重试时复用")


class KeeperPayload(BaseModel):
    keeper: str | None = None
    location_id: int | None = None


class ReassignPayload(BaseModel):
    new_location_id: int
    keeper: str | None = None


class TempHoldingPayload(BaseModel):
    temp_location_id: int
    keeper: str | None = None


def _result(entry: dict[str, Any] | None, message: str) -> dict[str, Any]:
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.get("/workbench")
def workbench() -> dict[str, Any]:
    """归还工作台：同一调阅的实归册数与待上架册分开展示。"""
    return return_service.workbench()


@router.get("/receipts")
def receipts(lend_id: int | None = None) -> list[dict[str, Any]]:
    """归还回执列表（分次归还各自保留实归册数与签收时间）。"""
    return return_service.list_receipts(lend_id)


@router.get("/handovers")
def handovers(status: str | None = None) -> list[dict[str, Any]]:
    """上架交接单列表，库房按交接单看实物去向。"""
    return return_service.list_handovers(status)


@router.get("/availability")
def availability() -> list[dict[str, Any]]:
    """下次调阅可借册数：未上架实物不计入可借。"""
    return return_service.availability()


@router.post("/receive")
def receive_return(payload: ReceivePayload) -> dict[str, Any]:
    """馆员签收归还：产生回执与上架交接单，幂等。"""
    result, message = return_service.receive_return(
        lend_id=payload.lend_id,
        returned_count=payload.returned_count,
        condition=payload.condition,
        librarian=payload.librarian or "",
        client_token=payload.client_token,
    )
    return {"ok": result is not None, "message": message, "data": result}


@router.post("/handovers/{handover_id}/claim")
def claim_handover(handover_id: int, payload: KeeperPayload) -> dict[str, Any]:
    """库房人员领取交接单。"""
    entry, message = return_service.claim_handover(handover_id, payload.keeper or "")
    return _result(entry, message)


@router.post("/handovers/{handover_id}/shelve")
def shelve_handover(handover_id: int, payload: KeeperPayload) -> dict[str, Any]:
    """库房签收实际架号/层号，完成上架并恢复可借册数。"""
    entry, message = return_service.shelve_handover(
        handover_id, payload.keeper or "", payload.location_id)
    return _result(entry, message)


@router.post("/handovers/{handover_id}/reassign")
def reassign_handover(handover_id: int, payload: ReassignPayload) -> dict[str, Any]:
    """冲突后来一方改配正式架位。"""
    entry, message = return_service.reassign_handover(
        handover_id, payload.new_location_id, payload.keeper or "")
    return _result(entry, message)


@router.post("/handovers/{handover_id}/temp-holding")
def temp_holding(handover_id: int, payload: TempHoldingPayload) -> dict[str, Any]:
    """接收实物进入临时交接位（只登记暂存，不是上架）。"""
    entry, message = return_service.accept_temp_holding(
        handover_id, payload.temp_location_id, payload.keeper or "")
    return _result(entry, message)


@router.get("/handovers/{handover_id}/conflicts")
def conflict_check(handover_id: int) -> dict[str, Any]:
    """核对所选架位能否继续办理，以及哪一方必须先改配或接收暂存。"""
    return return_service.conflict_check(handover_id)
