from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.db.session import get_db
from app.models.alert import AlertRule
from app.models.user import User
from app.schemas.alert import (
    AlertRuleCreate,
    AlertRuleList,
    AlertRuleOut,
    AlertRuleUpdate,
)
from app.services.alert_service import (
    create_rule,
    delete_rule,
    list_rules,
    update_rule,
)

rule_router = APIRouter(prefix="/alert-rules", tags=["alerts"])


def _get_rule_or_404(db: Session, rule_id: int) -> AlertRule:
    rule = db.get(AlertRule, rule_id)
    if rule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alert rule not found",
        )
    return rule


@rule_router.get("", response_model=AlertRuleList, summary="List alert rules")
def list_alert_rules(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    keyword: str | None = Query(default=None, max_length=128),
    enabled: bool | None = Query(default=None),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AlertRuleList:
    items, total = list_rules(
        db,
        page=page,
        page_size=page_size,
        keyword=keyword,
        enabled=enabled,
    )
    return AlertRuleList(items=items, total=total, page=page, page_size=page_size)


@rule_router.post(
    "",
    response_model=AlertRuleOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create alert rule",
)
def create_alert_rule(
    payload: AlertRuleCreate,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> AlertRule:
    return create_rule(db, payload)


@rule_router.get("/{rule_id}", response_model=AlertRuleOut, summary="Get alert rule")
def get_alert_rule(
    rule_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AlertRule:
    return _get_rule_or_404(db, rule_id)


@rule_router.patch("/{rule_id}", response_model=AlertRuleOut, summary="Update alert rule")
def update_alert_rule(
    rule_id: int,
    payload: AlertRuleUpdate,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> AlertRule:
    rule = _get_rule_or_404(db, rule_id)
    try:
        return update_rule(db, rule, payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None


@rule_router.delete(
    "/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete alert rule",
)
def delete_alert_rule(
    rule_id: int,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> Response:
    rule = _get_rule_or_404(db, rule_id)
    delete_rule(db, rule)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


