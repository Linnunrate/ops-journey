from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.alert import AlertRule
from app.schemas.alert import AlertRuleCreate, AlertRuleUpdate


def list_rules(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    keyword: str | None = None,
    enabled: bool | None = None,
) -> tuple[list[AlertRule], int]:
    filters = []
    if keyword and keyword.strip():
        filters.append(AlertRule.name.ilike(f"%{keyword.strip()}%"))
    if enabled is not None:
        filters.append(AlertRule.enabled == enabled)

    count_stmt = select(func.count()).select_from(AlertRule)
    list_stmt = select(AlertRule)
    if filters:
        count_stmt = count_stmt.where(*filters)
        list_stmt = list_stmt.where(*filters)

    total = int(db.scalar(count_stmt) or 0)
    items = list(
        db.scalars(
            list_stmt.order_by(AlertRule.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return items, total


def create_rule(db: Session, payload: AlertRuleCreate) -> AlertRule:
    rule = AlertRule(**payload.model_dump())
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


def update_rule(db: Session, rule: AlertRule, payload: AlertRuleUpdate) -> AlertRule:
    data = payload.model_dump(exclude_unset=True)
    if any(value is None for value in data.values()):
        raise ValueError("字段不能为 null")
    for key, value in data.items():
        setattr(rule, key, value)
    db.commit()
    db.refresh(rule)
    return rule


def delete_rule(db: Session, rule: AlertRule) -> None:
    db.delete(rule)
    db.commit()
