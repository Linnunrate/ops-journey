import os

os.environ["DATABASE_URL"] = os.getenv(
    "TEST_DATABASE_URL",
    "mysql+pymysql://ops:ops_dev_pw@127.0.0.1:3306/ops_test?charset=utf8mb4",
)
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["DINGTALK_WEBHOOK"] = ""
os.environ["WECOM_WEBHOOK"] = ""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401  (register all tables on Base.metadata)
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.user import User

TEST_DATABASE_URL = os.environ["DATABASE_URL"]
engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
TestingSessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)

ADMIN_PASSWORD = "admin123456"
VIEWER_PASSWORD = "viewer12345"
OPERATOR_PASSWORD = "operator12345"


@pytest.fixture()
def db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    session = TestingSessionLocal()
    session.add_all(
        [
            User(
                username="admin",
                password_hash=hash_password(ADMIN_PASSWORD),
                role="admin",
                is_active=True,
            ),
            User(
                username="operator",
                password_hash=hash_password(OPERATOR_PASSWORD),
                role="operator",
                is_active=True,
            ),
            User(
                username="viewer",
                password_hash=hash_password(VIEWER_PASSWORD),
                role="viewer",
                is_active=True,
            ),
        ]
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client(db):
    def _get_db():
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login",
        data={"username": username, "password": password},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture()
def admin_headers(client):
    return _login(client, "admin", ADMIN_PASSWORD)


@pytest.fixture()
def viewer_headers(client):
    return _login(client, "viewer", VIEWER_PASSWORD)


@pytest.fixture()
def operator_headers(client):
    return _login(client, "operator", OPERATOR_PASSWORD)
