from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.core.security import (
    create_access_token,
    hash_password,
    verify_password,
)
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import LoginRequest, Token, UserCreate, UserOut
from app.services.audit_service import client_ip, record_audit

router = APIRouter(prefix="/auth", tags=["auth"])


def _authenticate(
    db: Session,
    username: str,
    password: str,
    request: Request,
    method: str,
) -> User:
    user = db.scalar(select(User).where(User.username == username))
    if user is None or not verify_password(password, user.password_hash):
        record_audit(
            db,
            user=None,
            action="auth.login_failed",
            resource_type="auth",
            detail={"username": username, "method": method, "reason": "bad_credentials"},
            ip=client_ip(request),
            result="failure",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        record_audit(
            db,
            user=user,
            action="auth.login_failed",
            resource_type="auth",
            resource_id=user.id,
            detail={"username": username, "method": method, "reason": "inactive"},
            ip=client_ip(request),
            result="failure",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User is inactive",
        )
    return user


def _issue_token(user: User) -> Token:
    token, expires_in = create_access_token(str(user.id), user.role)
    return Token(access_token=token, expires_in=expires_in)


@router.post("/login", response_model=Token, summary="OAuth2 password login")
def login(
    request: Request,
    form: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
) -> Token:
    user = _authenticate(db, form.username, form.password, request, "password")
    record_audit(
        db,
        user=user,
        action="auth.login",
        resource_type="auth",
        resource_id=user.id,
        detail={"username": user.username, "method": "password"},
        ip=client_ip(request),
    )
    return _issue_token(user)


@router.post("/login/json", response_model=Token, summary="JSON login")
def login_json(
    request: Request,
    payload: LoginRequest,
    db: Session = Depends(get_db),
) -> Token:
    user = _authenticate(db, payload.username, payload.password, request, "json")
    record_audit(
        db,
        user=user,
        action="auth.login",
        resource_type="auth",
        resource_id=user.id,
        detail={"username": user.username, "method": "json"},
        ip=client_ip(request),
    )
    return _issue_token(user)


@router.get("/me", response_model=UserOut, summary="Current user")
def me(current_user: User = Depends(get_current_user)) -> User:
    return current_user


@router.get("/users", response_model=list[UserOut], summary="List users (admin)")
def list_users(
    _: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> list[User]:
    return list(db.scalars(select(User).order_by(User.id)))


@router.post(
    "/users",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create user (admin)",
)
def create_user(
    payload: UserCreate,
    _: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> User:
    exists = db.scalar(select(User.id).where(User.username == payload.username))
    if exists is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username already exists",
        )

    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        role=payload.role,
        is_active=True,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username already exists",
        )
    db.refresh(user)
    return user                                                                                                                                                                                                                                                                                                                                                                                                               
