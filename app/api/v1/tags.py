from collections import Counter

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.host import Host
from app.models.user import User
from app.schemas.tag import TagOut

router = APIRouter(prefix="/tags", tags=["tags"])


@router.get("", response_model=list[TagOut], summary="List tags")
def list_tags(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TagOut]:
    counts: Counter[str] = Counter()
    for tags in db.scalars(select(Host.tags)).all():
        for tag in tags or []:
            counts[tag] += 1

    return [
        TagOut(name=name, host_count=count)
        for name, count in sorted(counts.items())
    ]
