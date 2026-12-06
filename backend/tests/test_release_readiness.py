from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from sqlalchemy import Connection, text

from app.core import release_readiness
from app.routers import health
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


def app_for_health() -> FastAPI:
    app = FastAPI()
    app.include_router(health.router, prefix="/api/v1")
    return app


def install_panxiao_schema(connection: Connection) -> None:
    migrations = ScriptDirectory(str(release_readiness._MIGRATIONS))
    with Operations.context(MigrationContext.configure(connection)):
        for revision in ("x2y3z4a5b6c7", "y3z4a5b6c7d8"):
            migrations.get_revision(revision).module.upgrade()
        from app.models.report_document import ReportDocument
        ReportDocument.__table__.create(connection)
        for revision in ('z4a5b6c7d8e9','a5b6c7d8e9f0','b6c7d8e9f0a1','c7d8e9f0a1b2','d8e9f0a1b2c3',
                         'e9f0a1b2c3d4','f0a1b2c3d4e5','g1b2c3d4e5f6','h2c3d4e5f6g7'):
            migrations.get_revision(revision).module.upgrade()


@pytest.mark.parametrize(("fault", "expected"), [
    ("ready", None),
    ("version", "SCHEMA_VERSION_MISMATCH"),
    ("table", "REQUIRED_SCHEMA_MISSING"),
    ("announcement_table", "REQUIRED_SCHEMA_MISSING"),
    ("shared_quote_table", "REQUIRED_SCHEMA_MISSING"),
    ("shared_batch_unique", "REQUIRED_SCHEMA_MISSING"),
    ("constraint", "REQUIRED_SCHEMA_MISSING"),
    ("trigger_missing", "REQUIRED_SCHEMA_MISSING"),
    ("trigger_disabled", "REQUIRED_SCHEMA_MISSING"),
    ("redis", "REQUIRED_REDIS_UNAVAILABLE"),
    ("report_enabled", "REQUIRED_SCHEMA_MISSING"),
])
async def test_readiness_uses_real_postgresql_schema(isolated_pg, monkeypatch, fault, expected):
    sessions, _ = isolated_pg
    monkeypatch.setattr(release_readiness, "async_engine", sessions.kw["bind"])
    monkeypatch.setattr(release_readiness.settings, "enable_create_all", False)
    monkeypatch.setattr(release_readiness.settings, "enable_report_chat_rate_limit", True)
    monkeypatch.setattr(release_readiness.settings, "enable_report_pdf", False)
    monkeypatch.setattr(release_readiness.settings, "enable_report_rag", fault == "report_enabled")
    monkeypatch.setattr(release_readiness, "get_redis",
                        lambda: SimpleNamespace(ping=AsyncMock(side_effect=RuntimeError("secret") if fault == "redis" else None,
                                                               return_value=True)))
    head = release_readiness.image_head()
    async with sessions.begin() as db:
        connection = await db.connection()
        await connection.run_sync(install_panxiao_schema)
        await db.execute(text("CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY)"))
        await db.execute(text("INSERT INTO alembic_version VALUES (:revision)"),
                         {"revision": "wrong_head" if fault == "version" else head})
        ddl = {
            "table": "DROP TABLE chat_evidence_snapshots",
            "announcement_table": "DROP TABLE company_announcements",
            "shared_quote_table": "DROP TABLE shared_daily_quotes",
            "shared_batch_unique": "ALTER TABLE shared_daily_batches DROP CONSTRAINT shared_daily_batches_trade_date_key",
            "constraint": "ALTER TABLE chat_turns DROP CONSTRAINT uq_chat_turn_owner_session_client",
            "trigger_missing": "DROP TRIGGER chat_evidence_immutable ON chat_evidence_snapshots",
            "trigger_disabled": "ALTER TABLE chat_evidence_snapshots DISABLE TRIGGER chat_evidence_immutable",
        }
        if fault in ddl:
            await db.execute(text(ddl[fault]))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_for_health()), base_url="http://test") as api:
        response = await api.get("/api/v1/health/ready")
    assert response.headers["Cache-Control"] == "no-store"
    if expected:
        assert response.status_code == 503
        assert response.json()["reason_code"] == expected
        assert "secret" not in response.text
    else:
        assert response.status_code == 200
        assert response.json()["status"] == "ready"
        assert response.json()["schema_version"] == head


async def test_strict_readiness_fails_while_legacy_health_reports_degraded(monkeypatch):
    unreachable = SimpleNamespace(connect=Mock(side_effect=OSError("private database URL")))
    monkeypatch.setattr(release_readiness, "async_engine", unreachable)
    monkeypatch.setattr(health, "async_engine", unreachable)
    monkeypatch.setattr(health, "get_redis", lambda: None)
    monkeypatch.setattr(release_readiness.settings, "enable_create_all", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_for_health()), base_url="http://test") as api:
        live = await api.get("/api/v1/health")
        strict = await api.get("/api/v1/health/ready")
    assert live.status_code == 200 and live.json()["status"] == "degraded"
    assert strict.status_code == 503 and strict.json()["reason_code"] == "DATABASE_UNAVAILABLE"
    assert "private database URL" not in strict.text
