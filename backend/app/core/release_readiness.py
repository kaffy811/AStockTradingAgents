"""Strict PostgreSQL release checks shared by the private candidate and its probe."""
from __future__ import annotations

import argparse
import asyncio
from functools import lru_cache
import logging
from pathlib import Path

from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.core.config import settings
from app.core.database import async_engine, get_redis

log = logging.getLogger(__name__)
PROBE_SECONDS = 4.0
_MIGRATIONS = Path(__file__).resolve().parents[2] / "alembic"
_REQUIRED_TABLES = (
    "app_users", "chat_sessions", "chat_messages", "chat_turns", "chat_evidence_snapshots",
    "company_announcements", "shared_daily_batches", "shared_daily_quotes",
)
_INTEGRITY = text("""
    SELECT EXISTS (
        SELECT 1 FROM pg_constraint c JOIN pg_index i ON i.indexrelid = c.conindid
        WHERE c.conrelid = to_regclass('chat_turns')
          AND c.conname = 'uq_chat_turn_owner_session_client'
          AND c.contype = 'u' AND c.convalidated AND i.indisvalid
          AND pg_get_constraintdef(c.oid) = 'UNIQUE (user_id, session_id, client_turn_id)'
    ) AND EXISTS (
        SELECT 1 FROM pg_trigger t JOIN pg_proc p ON p.oid = t.tgfoid
        WHERE t.tgrelid = to_regclass('chat_evidence_snapshots')
          AND t.tgname = 'chat_evidence_immutable' AND NOT t.tgisinternal
          AND t.tgenabled IN ('O', 'A') AND t.tgtype = 19
          AND p.proname = 'reject_chat_evidence_update'
    ) AND NOT EXISTS (
        SELECT 1 FROM (VALUES
            ('company_announcements', 'p', 'PRIMARY KEY (ts_code, announcement_id)'),
            ('shared_daily_batches', 'u', 'UNIQUE (trade_date)'),
            ('shared_daily_quotes', 'p', 'PRIMARY KEY (batch_id, ts_code)')
        ) AS required(table_name, kind, definition)
        WHERE NOT EXISTS (
            SELECT 1 FROM pg_constraint c JOIN pg_index i ON i.indexrelid = c.conindid
            WHERE c.conrelid = to_regclass(required.table_name) AND c.contype::text = required.kind
              AND c.convalidated AND i.indisvalid AND pg_get_constraintdef(c.oid) = required.definition
        )
    )
""")


@lru_cache(maxsize=1)
def image_head() -> str:
    head = ScriptDirectory(str(_MIGRATIONS)).get_current_head()
    if head is None:
        raise ValueError("migration head missing")
    return head


async def schema_error(expected: str, *, version_only: bool = False) -> str | None:
    try:
        async with async_engine.connect() as connection:
            if await connection.scalar(text("SELECT to_regclass('alembic_version')")) is None:
                return "SCHEMA_VERSION_MISMATCH"
            versions = (await connection.scalars(text("SELECT version_num FROM alembic_version"))).all()
            if versions != [expected]:
                return "SCHEMA_VERSION_MISMATCH"
            if version_only:
                return None
            tables = list(_REQUIRED_TABLES)
            if settings.enable_report_pdf or settings.enable_report_rag:
                tables.append("report_documents")
            if settings.enable_report_rag:
                tables.append("report_chunks")
            if settings.full_analysis_user_enabled:
                tables.append('full_analysis_user_jobs')
            missing = await connection.scalar(text("""
                SELECT EXISTS (
                    SELECT 1 FROM unnest(CAST(:tables AS text[])) AS required(name)
                    WHERE to_regclass(required.name) IS NULL
                )
            """), {"tables": tables})
            if missing or not await connection.scalar(_INTEGRITY):
                return "REQUIRED_SCHEMA_MISSING"
            from app.core.full_analysis_h2_schema import H2_HEAD, valid
            if expected == H2_HEAD and not await valid(connection):
                return 'H2_SCHEMA_CONTRACT_MISMATCH'
            if settings.full_analysis_user_enabled:
                guards = await connection.scalar(text("""SELECT count(*) FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
                    WHERE t.tgrelid=to_regclass('full_analysis_user_jobs') AND NOT t.tgisinternal
                    AND t.tgenabled IN ('O','A') AND p.proname='reject_full_analysis_artifact_change'
                    AND t.tgname IN ('immutable_full_analysis','immutable_full_analysis_truncate')"""))
                if guards != 2 or not settings.full_analysis_phase_id or settings.full_analysis_phase_initial_tokens is None:
                    return 'USER_ANALYSIS_ADMISSION_NOT_READY'
    except Exception as exc:
        log.warning("readiness_schema_failed error_class=%s", type(exc).__name__)
        return "DATABASE_UNAVAILABLE"
    return None


async def readiness() -> tuple[str | None, str | None]:
    if settings.enable_create_all:
        return None, "SCHEMA_AUTOCREATE_ENABLED"
    try:
        head = image_head()
    except Exception as exc:
        log.warning("readiness_image_head_failed error_class=%s", type(exc).__name__)
        return None, "IMAGE_SCHEMA_UNAVAILABLE"
    stage = "DATABASE_UNAVAILABLE"
    try:
        async with asyncio.timeout(PROBE_SECONDS):
            if error := await schema_error(head):
                return head, error
            if settings.google_client_id or settings.email_login_enabled or settings.enable_report_chat_rate_limit or settings.analysis_run_registry == "redis":
                stage = "REQUIRED_REDIS_UNAVAILABLE"
                redis = get_redis()
                if redis is None or not await redis.ping():
                    return head, stage
    except Exception as exc:
        log.warning("readiness_dependency_failed error_class=%s", type(exc).__name__)
        return head, stage
    return head, None


async def _verify(expected: str, *, before: bool) -> str | None:
    async with asyncio.timeout(PROBE_SECONDS):
        return await schema_error(expected, version_only=before)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("check", choices=["head", "before", "after"])
    parser.add_argument("expected", nargs="?")
    args = parser.parse_args()
    if args.check == "head":
        print(image_head())
        return 0
    if settings.enable_create_all or not args.expected:
        print("RELEASE_SCHEMA_CONFIGURATION_INVALID")
        return 1
    head = image_head()
    if args.check == "after" and args.expected != head:
        print("IMAGE_SCHEMA_VERSION_MISMATCH")
        return 1
    if args.check == "before":
        scripts = ScriptDirectory(str(_MIGRATIONS))
        if args.expected not in {revision.revision for revision in scripts.iterate_revisions(head, "base")}:
            print("UNSUPPORTED_MIGRATION_ORIGIN")
            return 1
    try:
        error = asyncio.run(_verify(args.expected, before=args.check == "before"))
    except TimeoutError:
        error = "DATABASE_UNAVAILABLE"
    if error:
        print(error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
