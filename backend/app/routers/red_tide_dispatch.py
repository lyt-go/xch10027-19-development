"""赤潮派单路由：派单/断线重发、领单、采样、分段与整轮核销、确认消散。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.red_tide_dispatch import RedTideDispatchError, red_tide_dispatch_service

router = APIRouter(prefix="/api/red-tide-dispatch", tags=["赤潮派单"])


class DispatchPayload(BaseModel):
    alert_id: int
    operator: str = "值班员"


class TeamPayload(BaseModel):
    team: str


class SamplingPayload(BaseModel):
    team: str
    readings: dict[str, str] = Field(default_factory=dict)


def _guard(call):
    """把领域校验错误统一转成 409，让前端能拿到值班员可读的消息。"""
    try:
        return call()
    except RedTideDispatchError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/rounds")
def list_rounds() -> dict[str, Any]:
    rounds = red_tide_dispatch_service.list_rounds()
    return {"items": rounds, "total": len(rounds)}


@router.get("/rounds/{round_id}/receipt")
def get_receipt(round_id: int) -> dict[str, Any]:
    return _guard(lambda: red_tide_dispatch_service.receipt(round_id))


@router.get("/by-alert/{alert_id}/receipt")
def get_receipt_by_alert(alert_id: int) -> dict[str, Any]:
    def call():
        round_entry = red_tide_dispatch_service.find_by_alert(alert_id)
        if round_entry is None:
            raise RedTideDispatchError(f"警情R-T{alert_id}尚无派单轮次")
        return red_tide_dispatch_service.receipt(round_entry["id"])

    return _guard(call)


@router.post("/dispatch")
def dispatch(payload: DispatchPayload) -> dict[str, Any]:
    def call():
        round_entry, created = red_tide_dispatch_service.dispatch(
            payload.alert_id, operator=payload.operator
        )
        receipt = red_tide_dispatch_service.receipt(round_entry["id"])
        receipt["created"] = created
        receipt["message"] = (
            "赤潮派单已建立，两个班各一个有效工单"
            if created
            else "该警情已有派单轮次，沿用原工单，未重复派单"
        )
        return receipt

    return _guard(call)


@router.post("/retransmit")
def retransmit(payload: DispatchPayload) -> dict[str, Any]:
    return _guard(
        lambda: red_tide_dispatch_service.retransmit(
            payload.alert_id, operator=payload.operator
        )
    )


@router.post("/rounds/{round_id}/claim")
def claim(round_id: int, payload: TeamPayload) -> dict[str, Any]:
    return _guard(lambda: red_tide_dispatch_service.claim(round_id, payload.team))


@router.post("/rounds/{round_id}/sampling")
def submit_sampling(round_id: int, payload: SamplingPayload) -> dict[str, Any]:
    return _guard(
        lambda: red_tide_dispatch_service.submit_sampling(
            round_id, payload.team, readings=payload.readings
        )
    )


@router.post("/rounds/{round_id}/write-off-segment")
def write_off_segment(round_id: int, payload: TeamPayload) -> dict[str, Any]:
    return _guard(
        lambda: red_tide_dispatch_service.write_off_segment(round_id, payload.team)
    )


@router.post("/rounds/{round_id}/write-off-round")
def write_off_round(round_id: int) -> dict[str, Any]:
    return _guard(lambda: red_tide_dispatch_service.write_off_round(round_id))


@router.post("/confirm-dissipation/{alert_id}")
def confirm_dissipation(alert_id: int) -> dict[str, Any]:
    return _guard(lambda: red_tide_dispatch_service.confirm_dissipation(alert_id))
