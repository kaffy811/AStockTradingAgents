"""C22 publication regressions through the main Chat entry points."""
import asyncio
from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.agents import chat_orchestrator
from app.models.company_announcement import CompanyAnnouncement
from app.models.industry import IndustryMaster, StockIndustryMap
from app.models.industry_hot_stock import IndustryHotStockSnapshot
from app.models.report_document import ReportDocument
from app.services import news_data_service
from app.services.chat_company_news import company_news_publication
from app.services.chat_industry_ranking import (
    CLASSIFICATION_SOURCE, EOD_SCORE_VERSION, EOD_SOURCE, MARKET_ZONE, constituent_version,
)
from app.services.cninfo_announcement_sync import _verified_announcement, persist_announcements
from app.services.hot_score_calculator import DATA_SOURCE, SCORE_VERSION, SINA_BATCH_SOURCE
from app.services.official_company_event_service import official_company_event_service
from app.services.security_entity_resolver import SecurityEntityResolver
from tests.test_chat_round2_turns import turn_app, turn_env  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401

SOURCE_URL = "https://static.cninfo.com.cn/finalpage/fixture.pdf"
NOW = datetime(2026, 11, 9, 15, tzinfo=timezone.utc)
RANK_QUERY = "半导体行业最近有哪些热门股？"
NOTICE_URL = "https://static.cninfo.com.cn/finalpage/2026-11-05/1225656932.PDF"
NOTICE_ROW = {
    "secCode": "688146", "orgId": "9900056077", "announcementId": "1225656932",
    "announcementTitle": "中船特气关于控股股东一致行动人自愿承诺不减持公司股份的公告",
    "announcementTime": 1793808000000, "adjunctUrl": "finalpage/2026-11-05/1225656932.PDF", "adjunctType": "PDF",
}


@pytest.fixture(autouse=True)
def offline_media(monkeypatch):
    monkeypatch.setattr(news_data_service.news_data_service, 'get_stock_news',
        lambda market, symbol, *args: {'market': market, 'symbol': symbol, 'items': [], 'data_quality': {'status': 'ok'}})


@pytest.fixture
def resolver(monkeypatch):
    resolver = SecurityEntityResolver(sample_rows=[
        {"market": "CN", "symbol": "688146", "short_name": "中船特气", "exchange": "SSE"},
        {"market": "CN", "symbol": "600519", "short_name": "贵州茅台", "exchange": "SSE"},
    ])
    monkeypatch.setattr(chat_orchestrator, "security_entity_resolver", resolver)
    return resolver


def news_row(**updates):
    return {
        "market": "CN", "symbol": "688146", "ts_code": "688146.SH", "source": "CNINFO",
        "source_id": "12", "title": "合格公告", "source_url": SOURCE_URL,
        "published_at": "2026-11-08", "recorded_at": "2026-11-08T12:00:00+00:00",
        **updates,
    }


@pytest.mark.parametrize("query", ["688146 最新消息", "中船特气最近有什么消息", "600519 最新消息"])
async def test_company_news_dispatches_without_rag_market_tools_or_model(monkeypatch, resolver, query):
    lookup = AsyncMock(return_value={"events": [], "fulfillment": "unavailable"})
    monkeypatch.setattr(official_company_event_service, "list_persisted_events", lookup)
    forbidden = AsyncMock(side_effect=AssertionError("unapproved downstream call"))
    monkeypatch.setattr(chat_orchestrator._registry, "call", forbidden)
    monkeypatch.setattr(chat_orchestrator._skill_registry, "run", forbidden)
    result = await chat_orchestrator.process_message(query, None, uuid4())
    assert result.metadata["route"] == "company_news" and result.metadata["fulfillment"] == "unavailable"
    assert result.metadata["reason_code"] == "NO_VERIFIED_COMPANY_NEWS"
    assert "已收录" in result.answer
    lookup.assert_awaited_once()
    assert lookup.await_args.kwargs["verified_ts_code"] in {"688146.SH", "600519.SH"}
    forbidden.assert_not_awaited()


@pytest.mark.parametrize("query", ["688146.SZ 最新消息", "688146 和 600519 最新消息"])
async def test_company_news_conflicting_subject_cannot_query_disclosures(monkeypatch, resolver, query):
    lookup = AsyncMock(side_effect=AssertionError("unexpected lookup"))
    monkeypatch.setattr(official_company_event_service, "list_persisted_events", lookup)
    result = await chat_orchestrator.process_message(query, None, uuid4())
    assert result.metadata["status"] == "clarification_required"
    lookup.assert_not_awaited()


async def test_company_news_admission_checks_source_subject_and_revision_at_fixed_cutoff(monkeypatch):
    candidates = [
        news_row(),
        news_row(source_id="13", title="当日日期级", published_at="2026-11-09"),
        news_row(source_id="14", title="未来小时", published_at="2026-11-09T18:00:00Z"),
        news_row(source_id="15", title="将来入库", recorded_at="2026-11-09T18:00:00Z"),
        news_row(source_id="16", title="缺时点", recorded_at=None),
        news_row(source_id="17", title="无时区", published_at="2026-11-08T09:00:00"),
        news_row(source_id="18", title="错交易所", ts_code="688146.SZ"),
        news_row(source_id="19", title="其它公司", ts_code="600519.SH"),
        news_row(source_id="20", title="媒体板块", source="媒体"),
        news_row(source_id="21", title="钓鱼链接", source_url="https://static.cninfo.com.cn@example.test/report.pdf"),
        news_row(source_id="22", title="超过窗口", published_at="2026-11-01"),
        news_row(source_id="23", title="重复公告链接"),
        news_row(source_id="24", title="未来修订", revision_available_at="2026-11-09T18:00:00Z"),
        news_row(source_id="25", title="带空凭据", source_url="https://@static.cninfo.com.cn/fixture.pdf"),
    ]
    lookup = AsyncMock(return_value={"events": candidates, "fulfillment": "fulfilled"})
    monkeypatch.setattr(official_company_event_service, "list_persisted_events", lookup)
    records, status, reason = await company_news_publication(None, ts_code="688146.SH", company_name="中船特气", cutoff=NOW)
    assert status == "partial" and reason == "COMPANY_NEWS_COVERAGE_PARTIAL"
    assert [record["source_id"] for record in records] == ["12"]
    assert records[0]["time_precision"] == "date"
    assert records[0]["available_at"] == "2026-11-08T15:59:59.999999+00:00"


async def test_company_news_source_error_is_distinct_from_empty(monkeypatch, resolver):
    monkeypatch.setattr(official_company_event_service, "list_persisted_events", AsyncMock(side_effect=OSError))
    result = await chat_orchestrator.process_message("688146 最新消息", None, uuid4())
    assert result.metadata["reason_code"] == "COMPANY_NEWS_QUERY_FAILED"
    assert result.metadata["fulfillment"] == "unavailable"
    assert "查询暂不可用" in result.answer


@pytest.mark.parametrize("query", [RANK_QUERY, "半导体热门股", "801081 热门股排行"])
async def test_hot_stocks_does_not_fall_through_to_industry_news(monkeypatch, query):
    lookup = AsyncMock(return_value=(None, [], "INDUSTRY_RANKING_NOT_COVERED"))
    monkeypatch.setattr("app.services.chat_industry_ranking.industry_ranking_publication", lookup)
    result = await chat_orchestrator.process_message(query, None, uuid4())
    assert result.metadata["route"] == "industry_hot_stocks"
    assert lookup.await_args.args[1] in {"半导体", "801081"}
    assert "暂未覆盖" in result.answer


def test_rank_writer_requires_a_full_provider_time():
    from scripts.refresh_industry_hot_stocks import _parse_observed_at

    for incomplete in (None, "15:00:00", "2026-11-09", "invalid"):
        assert _parse_observed_at(incomplete) is None
    assert _parse_observed_at("2026-11-09 15:00:00").isoformat() == "2026-11-09T15:00:00+08:00"


def test_cninfo_notice_validates_issuer_date_and_pdf_identity():
    start, end = date(2026, 11, 4), date(2026, 11, 10)
    record = _verified_announcement(NOTICE_ROW, "688146.SH", "9900056077", start, end)
    assert record.source_url == NOTICE_URL and record.disclosure_date == date(2026, 11, 5)
    for change in ({"orgId": "other"}, {"secCode": "600519"}, {"announcementTime": None},
                   {"announcementId": "123"}, {"adjunctUrl": "https://evil.test/1225656932.PDF"}):
        assert _verified_announcement({**NOTICE_ROW, **change}, "688146.SH", "9900056077", start, end) is None


def test_close_scores_use_only_exact_member_and_session_data(monkeypatch):
    from scripts import refresh_industry_hot_stocks as job

    codes = [f"688{i:03}.SH" for i in range(188)]
    members = {code[:6]: code for code in codes}
    names = dict.fromkeys(codes, "成分股")
    rows = [dict(ts_code=code, trade_date="20261110", close=10, pre_close=10, pct_chg=i / 100, amount=i + 1)
            for i, code in enumerate(codes[:184])]
    rows.append({**rows[-1], "ts_code": "688184.SZ"})
    provider = Mock(return_value=rows)
    monkeypatch.setattr(job, "_tushare_rows", provider)
    scored = job._semiconductor_close_scores(members, names, 10, date(2026, 11, 10))
    assert provider.call_args.args[1] == {"trade_date": "20261110"}
    assert scored[0]["score_factors"]["publication"]["eligible_count"] == 184
    assert scored[0]["data_source"] == EOD_SOURCE and scored[0]["amount"] == 184_000
    provider.return_value = rows[:169]
    with pytest.raises(RuntimeError, match="169/188"):
        job._semiconductor_close_scores(members, names, 10, date(2026, 11, 10))
    provider.return_value = [{**rows[0], "trade_date": "20261109"}, *rows[1:]]
    with pytest.raises(RuntimeError, match="跨交易日"):
        job._semiconductor_close_scores(members, names, 10, date(2026, 11, 10))


def test_news_cache_hits_reapply_both_ends_of_time_window(monkeypatch):
    items = [
        {"title": "good", "publish_time": "2026-11-09T12:00:00Z", "symbols": ["688146"]},
        {"title": "future", "publish_time": "2026-11-09T18:00:00Z"},
        {"title": "missing", "publish_time": None},
        {"title": "date-only", "publish_time": "2026-11-09"},
    ]
    cached = {"market": "CN", "symbol": "688146", "items": items, "count": 4, "data_quality": {}}

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(news_data_service, "datetime", FrozenDatetime)
    monkeypatch.setattr(news_data_service.cache_service, "sync_get_json", Mock(return_value=cached))
    result = news_data_service.NewsDataService().get_stock_news("CN", "688146")
    assert result["items"] == [{**items[0], "symbols": [], "query_symbol": "688146"}]
    assert result["count"] == 1 and "未核验" in result["data_quality"]["message"]
    assert cached["count"] == 4 and cached["items"][0]["symbols"] == ["688146"]


async def _create_tables(db, *models):
    connection = await db.connection()
    for model in models:
        await connection.run_sync(model.__table__.create)


@pytest.mark.parametrize("protocol", ["messages", "messages/stream"])
async def test_company_news_one_publication_survives_json_sse_history_and_replay(turn_env, monkeypatch, resolver, protocol):
    sessions, _, owner, outsider, sid = turn_env
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    past = (now - timedelta(days=2)).date().isoformat()
    async with sessions.begin() as db:
        await _create_tables(db, ReportDocument, CompanyAnnouncement)
        db.add_all([
            ReportDocument(ts_code="688146.SH", source="cninfo", title="已收录公司公告", source_url=SOURCE_URL,
                           disclosure_date=past, created_at=now - timedelta(hours=12)),
            ReportDocument(ts_code="688146.SZ", source="cninfo", title="错交易所内容", source_url=SOURCE_URL,
                           disclosure_date=past, created_at=now - timedelta(hours=12)),
            ReportDocument(ts_code="688146.SH", source="cninfo", title="未来公告", source_url=SOURCE_URL + "?id=future",
                           disclosure_date=past, created_at=now + timedelta(hours=2)),
            ReportDocument(ts_code="688146.SH", source="cninfo", title="伪造域名", source_url="https://example.test",
                           disclosure_date=past, created_at=now - timedelta(hours=12)),
        ])
    forbidden = AsyncMock(side_effect=AssertionError("unexpected tool or skill"))
    monkeypatch.setattr(chat_orchestrator._registry, "call", forbidden)
    monkeypatch.setattr(chat_orchestrator._skill_registry, "run", forbidden)
    lookup = AsyncMock(wraps=official_company_event_service.list_persisted_events)
    monkeypatch.setattr(official_company_event_service, "list_persisted_events", lookup)
    route = f"/api/v1/chat/sessions/{sid}"
    key = str(uuid4())
    body = {"content": "688146 最新消息", "client_turn_id": key}
    async with turn_app(sessions, owner) as api, turn_app(sessions, outsider) as foreign:
        first = await api.post(f"{route}/{protocol}", json=body)
        assert first.status_code == 200
        replay = (await api.post(f"{route}/messages", json=body)).json()
        stream = await api.post(f"{route}/messages/stream", json=body)
        assert stream.status_code == 200 and "partial" in stream.text
        turn = (await api.get(f"{route}/turns/{key}")).json()
        assert turn["result"] == replay
        msg = (await api.get(route)).json()["messages"][-1]
        assert msg["metadata"] == replay["metadata"]
        assert msg["metadata"]["fulfillment"] == "partial"
        assert "已核验官方公告 1 条" in msg["content"]
        for forbidden_title in ("错交易所内容", "未来公告", "伪造域名", "高可信"):
            assert forbidden_title not in msg["content"] and forbidden_title not in stream.text
        evidence_path = f"{route}/messages/{msg['message_id']}/evidence"
        response = await api.get(evidence_path)
        assert response.status_code == 200
        payload = response.json()["payload"]
        assert payload["kind"] == "company_news" and payload["version"] == 2
        assert payload["source_count"] == 1 and len(payload["records"]) == 1
        (record,) = payload["records"]
        assert record["title"] == "已收录公司公告" and record["source_url"] in msg["content"]
        assert (await api.get(evidence_path)).json() == response.json()
        assert (await foreign.get(evidence_path)).status_code == 404
    forbidden.assert_not_awaited()
    lookup.assert_awaited_once()


async def test_synced_cninfo_notice_deduplicates_and_replays(turn_env, resolver, monkeypatch):
    sessions, _, owner, _, sid = turn_env
    async with sessions.begin() as db:
        await _create_tables(db, ReportDocument, CompanyAnnouncement)
    record = _verified_announcement(NOTICE_ROW, "688146.SH", "9900056077", date(2026, 11, 4), date(2026, 11, 10))

    async def sync() -> int:
        async with sessions.begin() as db:
            return await persist_announcements(db, [record])

    assert sorted(await asyncio.gather(sync(), sync())) == [0, 1]
    # Use the acceptance date independently of the test host's clock.
    class AcceptanceClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 10, 15, tzinfo=timezone.utc)

    # Keep the simulated import clock and query clock consistent on future CI runs.
    async with sessions.begin() as db:
        await db.execute(CompanyAnnouncement.__table__.update().values(created_at=AcceptanceClock.now(timezone.utc) - timedelta(seconds=2)))
    monkeypatch.setattr(chat_orchestrator, "datetime", AcceptanceClock)
    route = f"/api/v1/chat/sessions/{sid}"
    body = {"content": "688146 近7天最新消息", "client_turn_id": str(uuid4())}
    async with turn_app(sessions, owner) as api:
        stream = await api.post(f"{route}/messages/stream", json=body)
        assert stream.status_code == 200 and NOTICE_URL in stream.text
        reply = (await api.post(f"{route}/messages", json=body)).json()
        path = f"{route}/messages/{reply['assistant_message_id']}/evidence"
        first = (await api.get(path)).json()
        assert first["payload"]["records"][0]["announcement_id"] == "1225656932"
        assert first["payload"]["records"][0]["source_url"] == NOTICE_URL
        history = (await api.get(route)).json()["messages"][-1]
        assert history["message_id"] == reply["assistant_message_id"]
        assert (await api.get(path)).json() == first


async def test_close_and_intraday_same_day_replay_separate_rankings(turn_env):
    from scripts.refresh_industry_hot_stocks import _upsert_snapshots

    sessions, _, owner, _, sid = turn_env
    trade_date = datetime.now(MARKET_ZONE).date() - timedelta(days=1)
    close_time = datetime.combine(trade_date, time(16, 30), MARKET_ZONE)
    intraday_time = datetime.combine(trade_date, time(14, 45), MARKET_ZONE)
    common = dict(market="CN", industry_code="801081", industry_name="半导体")
    members = {"688146", "600519"}
    provenance = dict(classification_source=CLASSIFICATION_SOURCE, classification_level=2,
                      classification_feed="tushare_index_member_all", constituent_version=constituent_version(members),
                      constituent_count=2, eligible_count=2)
    row = dict(rank=1, symbol="688146", hot_score=0.7, amount_norm=1, change_abs_norm=0)
    async with sessions.begin() as db:
        await _create_tables(db, IndustryMaster, StockIndustryMap, IndustryHotStockSnapshot)
        db.add(IndustryMaster(**common, industry_level=2, source=CLASSIFICATION_SOURCE))
        db.add_all(StockIndustryMap(**common, industry_level=2, source=CLASSIFICATION_SOURCE, symbol=symbol)
                   for symbol in members)
        await _upsert_snapshots(db, *common.values(), trade_date, [dict(
            row, data_source=SINA_BATCH_SOURCE, score_factors={
                "publication": {**provenance, "observed_at": intraday_time.isoformat()},
                "quote_observed_at": intraday_time.isoformat(),
            },
        )], False)
        await _upsert_snapshots(db, *common.values(), trade_date, [dict(
            row, data_source=EOD_SOURCE, amount=1000, change_pct=0, score_factors={"ts_code": "688146.SH", "publication": {
                **provenance, "ranking_kind": "close", "trade_date": trade_date.isoformat(),
                "observed_at": close_time.isoformat(), "constituent_version": constituent_version({"688146.SH", "600519.SH"}),
            }},
        )], False, score_version=EOD_SCORE_VERSION)
    route = f"/api/v1/chat/sessions/{sid}"
    async with turn_app(sessions, owner) as api:
        for prompt, source, kind, label in [("801081 收盘榜", EOD_SOURCE, "close", "收盘榜"),
                                            ("半导体盘中榜", SINA_BATCH_SOURCE, "intraday", "盘中榜")]:
            body = {"content": prompt, "client_turn_id": str(uuid4())}
            streamed = await api.post(f"{route}/messages/stream", json=body)
            assert streamed.status_code == 200 and source in streamed.text
            reply = (await api.post(f"{route}/messages", json=body)).json()
            assert label in reply["answer"]
            result = (await api.get(f"{route}/messages/{reply['assistant_message_id']}/evidence")).json()["payload"]
            assert result["scope"]["source"] == source and result["scope"]["ranking_kind"] == kind
            assert result["scope"]["coverage_pct"] == 100 and result["scope"]["trade_date"] == trade_date.isoformat()
            expected_members = {"688146.SH", "600519.SH"} if kind == "close" else members
            assert result["scope"]["constituent_version"] == constituent_version(expected_members)


@pytest.mark.parametrize(("scenario", "reason"), [
    ("missing_class", "INDUSTRY_RANKING_NOT_COVERED"),
    ("electronics_only", "INDUSTRY_RANKING_NOT_COVERED"),
    ("stale", "INDUSTRY_RANKING_SNAPSHOT_STALE"),
    ("future_trade_date", "INDUSTRY_RANKING_SNAPSHOT_FUTURE"),
    ("future_observation", "INDUSTRY_RANKING_PROVENANCE_UNVERIFIED"),
    ("legacy", "INDUSTRY_RANKING_PROVENANCE_UNVERIFIED"),
    ("wrong_members", "INDUSTRY_RANKING_PROVENANCE_UNVERIFIED"),
    ("approved", None),
    ("approved_sse", None),
    ("sina_approved", None),
    ("sina_stale_row", "INDUSTRY_RANKING_PROVENANCE_UNVERIFIED"),
    ("sina_missing_classification_feed", "INDUSTRY_RANKING_PROVENANCE_UNVERIFIED"),
    ("sina_insufficient_coverage", "INDUSTRY_RANKING_PROVENANCE_UNVERIFIED"),
])
async def test_industry_ranking_requires_exact_class_and_publishable_snapshot(turn_env, monkeypatch, scenario, reason):
    sessions, _, owner, _, sid = turn_env
    observed = datetime.now(timezone.utc) - timedelta(hours=1)
    trade_date = observed.astimezone(MARKET_ZONE).date()
    if scenario == "stale":
        trade_date -= timedelta(days=10)
    elif scenario == "future_trade_date":
        trade_date += timedelta(days=2)
    elif scenario == "future_observation":
        # Even if it is the same market date, a future timestamp is inadmissible.
        observed += timedelta(hours=2)
    industry_name, industry_code, level = (
        ("电子", "801080", 1) if scenario == "electronics_only" else ("半导体", "801081", 2)
    )
    symbols = {"688146", "600519"}
    provenance = {
        "classification_source": CLASSIFICATION_SOURCE, "classification_level": level,
        "constituent_version": constituent_version(symbols if scenario != "wrong_members" else {"688146"}),
        "constituent_count": 2, "eligible_count": 2, "observed_at": observed.isoformat(),
    }
    sina = scenario.startswith("sina_")
    score_factors = {} if scenario == "legacy" else {"publication": provenance}
    if sina:
        if scenario != "sina_missing_classification_feed":
            provenance["classification_feed"] = "tushare_index_member_all"
        if scenario == "sina_insufficient_coverage":
            provenance["eligible_count"] = 1
        quote_time = observed - timedelta(hours=1) if scenario == "sina_stale_row" else observed
        score_factors["quote_observed_at"] = quote_time.isoformat()
    async with sessions.begin() as db:
        await _create_tables(db, IndustryMaster, StockIndustryMap, IndustryHotStockSnapshot)
        if scenario != "missing_class":
            common = dict(market="CN", industry_code=industry_code, industry_name=industry_name)
            db.add(IndustryMaster(**common, industry_level=level, source=CLASSIFICATION_SOURCE))
            db.add_all(StockIndustryMap(**common, industry_level=level, symbol=symbol, source=CLASSIFICATION_SOURCE)
                       for symbol in symbols)
            db.add(IndustryHotStockSnapshot(
                **common, trade_date=trade_date, rank=1, symbol="688146", stock_name="隔离测试成分股",
                hot_score=1, amount_norm=1, change_abs_norm=1,
                data_source=SINA_BATCH_SOURCE if sina else DATA_SOURCE, score_version=SCORE_VERSION,
                score_factors=score_factors,
            ))
    forbidden = AsyncMock(side_effect=AssertionError("unexpected fallback"))
    monkeypatch.setattr(chat_orchestrator._registry, "call", forbidden)
    route = f"/api/v1/chat/sessions/{sid}"
    async with turn_app(sessions, owner) as api:
        body = {"content": RANK_QUERY, "client_turn_id": str(uuid4())}
        if scenario == "approved_sse":
            stream = await api.post(f"{route}/messages/stream", json=body)
            assert stream.status_code == 200 and "1.0000" in stream.text
        result = (await api.post(f"{route}/messages", json=body)).json()
        assert result["metadata"].get("reason_code") == reason
        if reason:
            assert result["metadata"]["fulfillment"] == "unavailable"
            assert "隔离测试成分股" not in result["answer"] and "电子" not in result["answer"]
            assert "evidence_available" not in result["metadata"]
        else:
            assert "申万第 2 级" in result["answer"] and "1.0000" in result["answer"]
            response = await api.get(f"{route}/messages/{result['assistant_message_id']}/evidence")
            payload = response.json()["payload"]
            assert payload["kind"] == "industry_hot_stocks"
            assert payload["scope"]["constituent_version"] == provenance["constituent_version"]
            assert payload["records"][0]["symbol"] == "688146"
            if sina:
                assert payload["scope"]["classification_feed"] == "tushare_index_member_all"
                assert payload["records"][0]["source"] == SINA_BATCH_SOURCE
                assert payload["records"][0]["observed_at"] == observed.isoformat()
    forbidden.assert_not_awaited()
