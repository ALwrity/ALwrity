import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.subscription.routes import preflight, subscriptions
from config.payment_policy import development_payment_bypass_enabled
from middleware.auth_middleware import get_current_user
from models.subscription_models import APIProvider, Base, UserSubscription
from services.database import get_db
from services.subscription.pricing_service import PricingService


@pytest.fixture(autouse=True)
def clean_payment_environment(monkeypatch):
    for name in (
        "SKIP_PAYMENT",
        "ALWRITY_RUNTIME_MODE",
        "ENVIRONMENT",
        "APP_ENV",
        "RENDER",
        "RAILWAY_ENVIRONMENT",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def subscription_app():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    create_session = sessionmaker(bind=engine)

    def test_database():
        with create_session() as session:
            yield session

    app = FastAPI()
    app.include_router(subscriptions.router, prefix="/api/subscription")
    app.include_router(preflight.router, prefix="/api/subscription")
    app.dependency_overrides[get_db] = test_database
    with TestClient(app) as client:
        yield app, client, create_session
    engine.dispose()


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({}, False),
        ({"SKIP_PAYMENT": "false"}, False),
        ({"SKIP_PAYMENT": "true"}, False),
        ({"SKIP_PAYMENT": "true", "ALWRITY_RUNTIME_MODE": "development"}, True),
        ({"SKIP_PAYMENT": " true ", "APP_ENV": "local"}, True),
        ({"SKIP_PAYMENT": "true", "ENVIRONMENT": "development", "APP_ENV": "production"}, False),
        ({"SKIP_PAYMENT": "true", "ALWRITY_RUNTIME_MODE": "production", "ENVIRONMENT": "development"}, False),
        ({"SKIP_PAYMENT": "true", "ENVIRONMENT": "development", "RENDER": "true"}, False),
        ({"SKIP_PAYMENT": "true", "ENVIRONMENT": "development", "RAILWAY_ENVIRONMENT": "production"}, False),
    ],
)
def test_payment_bypass_is_local_and_opt_in(monkeypatch, settings, expected):
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    assert development_payment_bypass_enabled() is expected


@pytest.mark.parametrize(("skip_payment", "environment", "allowed"), [
    ("true", "development", True),
    ("false", "development", False),
    ("true", "production", False),
])
def test_new_user_status_preflight_and_usage_agree(
    monkeypatch, subscription_app, skip_payment, environment, allowed
):
    monkeypatch.setenv("SKIP_PAYMENT", skip_payment)
    monkeypatch.setenv("ENVIRONMENT", environment)
    app, client, create_session = subscription_app
    app.dependency_overrides[get_current_user] = lambda: {"id": "new-user"}

    status = client.get("/api/subscription/status/new-user")
    assert status.status_code == 200
    access = status.json()["data"]
    assert access["active"] is allowed
    assert access["can_use_api"] is allowed
    assert access["plan"] == ("development" if allowed else "none")

    check = client.post(
        "/api/subscription/preflight-check",
        json={"operations": [{"provider": "gemini", "operation_type": "llm_call"}]},
    )
    assert check.status_code == 200
    assert check.json()["data"]["can_proceed"] is allowed

    with create_session() as session:
        can_use_provider, _, _ = PricingService(session).check_usage_limits(
            "new-user", APIProvider.GEMINI
        )
        assert session.query(UserSubscription).count() == 0
    assert can_use_provider is allowed


def test_payment_bypass_still_requires_authorized_user(monkeypatch, subscription_app):
    monkeypatch.setenv("SKIP_PAYMENT", "true")
    monkeypatch.setenv("ENVIRONMENT", "development")
    app, client, _ = subscription_app

    assert client.get("/api/subscription/status/new-user").status_code == 401

    app.dependency_overrides[get_current_user] = lambda: {"id": "other-user"}
    assert client.get("/api/subscription/status/new-user").status_code == 403
