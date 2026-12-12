"""内容评分内核的 HTTP 面（挂在 ``content_optimizer.router`` 下）。

路径全部写完整前缀，和本模块既有路由风格一致：``/api/content-optimizer/scoring/...``。
载荷统一 camelCase，字段名与前端评分卡一致。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ....core.database import get_session
from ...online_products import service as op_service
from . import contract, service as scoring_service, spec

router = APIRouter(tags=["content-optimizer"])


class ScoreBody(BaseModel):
    ids: list[int] = Field(default_factory=list)
    skus: list[str] = Field(default_factory=list)
    refresh: bool = False


class PlanBody(BaseModel):
    id: int | None = None
    sku: str | None = None
    codes: list[str] = Field(default_factory=list)
    refresh: bool = False


class RecheckBody(BaseModel):
    id: int
    before: dict[str, Any] | None = None


class ContractPlanBody(BaseModel):
    ids: list[int] = Field(default_factory=list)
    modules: list[str] = Field(default_factory=list)
    maxActions: int | None = None


class ContractRecheckBody(BaseModel):
    ids: list[int] = Field(default_factory=list)
    before: dict[str, Any] | None = None


def _one(session: Session, item_id: int | None, sku: str | None) -> dict[str, Any]:
    if item_id is not None:
        row = op_service.find_by_id(session, item_id)
    elif sku:
        rows = scoring_service.resolve_items(session, skus=[sku])
        row = rows[0] if rows else None
    else:
        row = None
    if not row:
        raise HTTPException(404, "商品不存在，或该 offer_id 不在本地商品库中。")
    return row


@router.post("/api/content-optimizer/scoring/score")
def score_batch(body: ScoreBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    """批量评分：官方分组照抄，公式分与缺口并行给出。"""
    if not body.ids and not body.skus:
        raise HTTPException(400, "ids 与 skus 至少给一个。")
    return scoring_service.score_batch(session, body.ids, body.skus, refresh=body.refresh)


@router.get("/api/content-optimizer/scoring/score/{item_id}")
def score_one(item_id: int, refresh: bool = False,
              session: Session = Depends(get_session)) -> dict[str, Any]:
    row = _one(session, item_id, None)
    return scoring_service.score_item(session, row, refresh=refresh)


@router.post("/api/content-optimizer/scoring/plan")
def plan(body: PlanBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    """补分计划：按真实增量排序，expectedGain 用官方公式重算。"""
    row = _one(session, body.id, body.sku)
    return scoring_service.plan_item(session, row, body.codes, refresh=body.refresh)


@router.post("/api/content-optimizer/scoring/recheck")
def recheck(body: RecheckBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    """复测：重拉评分，与 before（缺省用缓存里的上一次）对比。"""
    row = _one(session, body.id, None)
    return scoring_service.recheck_item(session, row, body.before)


@router.get("/api/content-optimizer/scoring/spec")
def scoring_spec() -> dict[str, Any]:
    """评分口径（档位表 + 等级 + 动作类型），供前端图例与提示文案复用。"""
    return {
        "ruleVersion": spec.RULE_VERSION,
        "maxTotal": spec.TOTAL_MAX_POINTS,
        "modules": [
            {"key": key, "name": spec.module_name(key), "maxPoints": spec.module_max_points(key)}
            for key in spec.MODULE_ORDER
        ],
        "mediaTiers": [dict(row) for row in spec.MEDIA_TIER_TABLE],
        "textTiers": [dict(row) for row in spec.TEXT_TIER_TABLE],
        "attributeTiers": [dict(row) for row in spec.ATTRIBUTE_TIER_TABLE],
        "grades": [dict(row) for row in spec.GRADE_TABLE],
        "actions": [
            {"type": key, "label": spec.ACTION_LABELS[key], "auto": key in spec.AUTO_ACTIONS}
            for key in spec.ACTION_TYPES
        ],
    }


# ---------------------------------------------------------------------------
# 前端契约路径（与 /scoring/* 共用同一套 service，不复制业务逻辑）
# ---------------------------------------------------------------------------

@router.post("/api/content-optimizer/score")
def contract_score(body: ScoreBody, session: Session = Depends(get_session)) -> dict[str, Any]:
    """批量评分：前端 ``ScoreResponse``（items + summary）。"""
    if not body.ids and not body.skus:
        raise HTTPException(400, "ids 与 skus 至少给一个。")
    result = scoring_service.score_batch(session, body.ids, body.skus, refresh=body.refresh)
    items = [contract.score_item(card) for card in result.get("items") or []]
    return {
        "items": items,
        "summary": contract.summary(items),
        "errors": result.get("errors") or [],
    }


@router.get("/api/content-optimizer/score/{item_id}")
def contract_score_one(item_id: int, refresh: bool = False,
                       session: Session = Depends(get_session)) -> dict[str, Any]:
    row = _one(session, item_id, None)
    return contract.score_item(scoring_service.score_item(session, row, refresh=refresh))


@router.post("/api/content-optimizer/plan")
def contract_plan(body: ContractPlanBody,
                  session: Session = Depends(get_session)) -> dict[str, Any]:
    """批量提拉计划：按模块过滤、按增量截断，结构与 ``ScorePlanResponse`` 对齐。"""
    if not body.ids:
        return {"items": [], "expectedGainTotal": 0.0,
                "byModule": {key: 0.0 for key in spec.MODULE_KEYS}}
    result = scoring_service.plan_batch(session, body.ids, body.modules, body.maxActions)
    payload = contract.plan_response(result.get("items") or [])
    payload["errors"] = result.get("errors") or []
    return payload


@router.post("/api/content-optimizer/recheck")
def contract_recheck(body: ContractRecheckBody,
                     session: Session = Depends(get_session)) -> dict[str, Any]:
    """批量复测：强制回拉官方，before 取客户端传入或服务端缓存总分。"""
    if not body.ids:
        return {"items": []}
    result = scoring_service.recheck_batch(session, body.ids, body.before)
    return {"items": result.get("items") or [], "errors": result.get("errors") or []}


class AutoOptimizeBody(BaseModel):
    ids: list[int] = Field(default_factory=list)
    skus: list[str] = Field(default_factory=list)
    modules: list[str] = Field(default_factory=list)
    dryRun: bool = False


@router.post("/api/content-optimizer/auto-optimize")
def contract_auto_optimize(body: AutoOptimizeBody,
                           session: Session = Depends(get_session)) -> dict[str, Any]:
    """一键优化：评分 → 自动缺口 → 直接启动 AI 生成并提交 Ozon（无需人工勾选）。"""
    if not body.ids and not body.skus:
        raise HTTPException(400, "ids 与 skus 至少给一个。")
    try:
        return scoring_service.auto_optimize(
            session, body.ids, body.skus, body.modules, dry_run=body.dryRun,
        )
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
