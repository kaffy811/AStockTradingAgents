"""Isolated regressions for the Panxiao release review's publication boundaries."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from app.models.industry import IndustryMaster
from app.models.industry_hot_stock import IndustryHotStockSnapshot
from app.models.user import User
from app.models.watchlist_item import WatchlistItem
from app.routers import industry, stocks, watchlist
from app.services.chat_industry_ranking import MARKET_ZONE
from app.services.hot_score_calculator import DATA_SOURCE, SINA_BATCH_SOURCE
from app.services.stock_data_service import QuoteResult
from tests.test_chat_review_r7 import isolated_pg


async def test_industry_summary_keeps_older_level_and_counts_one_version(isolated_pg):
    sessions, _ = isolated_pg
    now = datetime.now(timezone.utc)
    today = now.astimezone(MARKET_ZONE).date()
    previous_day = today - timedelta(days=1)

    def snapshot(code, day, source, version='v1', *, stamp=now):
        return IndustryHotStockSnapshot(
            market='CN', industry_code=code, industry_name=code, trade_date=day, rank=1,
            symbol='688146', hot_score=0.5, amount=300, change_pct=1, data_source=source,
            score_version=version, created_at=stamp, updated_at=stamp,
        )

    async with sessions.begin() as db:
        connection = await db.connection()
        for table in (IndustryMaster.__table__, IndustryHotStockSnapshot.__table__):
            await connection.run_sync(table.create)
        db.add_all([
            IndustryMaster(market='CN', industry_code='801080', industry_name='电子', industry_level=1),
            IndustryMaster(market='CN', industry_code='801081', industry_name='半导体', industry_level=2),
            snapshot('801080', previous_day, DATA_SOURCE),
            snapshot('801080', previous_day, DATA_SOURCE, 'v1-eod'),
            snapshot('801080', today, DATA_SOURCE, stamp=now + timedelta(days=1)),
            snapshot('801081', today, SINA_BATCH_SOURCE),
        ])

    async def database():
        async with sessions() as db:
            yield db

    app = FastAPI()
    app.include_router(industry.router)
    app.dependency_overrides[industry.get_db] = database
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get('/industries/', params={'level': 1, 'ranking_kind': 'intraday'})
    assert response.status_code == 200
    row, = response.json()
    assert (row['industry_code'], row['trade_date'], row['score_version']) == ('801080', str(previous_day), 'v1')
    assert (row['stock_count'], row['up_count'], row['amount']) == (1, 1, 300)


async def test_home_limits_quotes_before_io_and_drops_future_values(isolated_pg, monkeypatch):
    sessions, _ = isolated_pg
    async with sessions.begin() as db:
        connection = await db.connection()
        await connection.run_sync(WatchlistItem.__table__.create)
        user = User(username='home', email='home@example.test', hashed_password='fixture')
        db.add(user)
        await db.flush()
        for index in range(40):
            market = 'HK' if index < 5 else 'CN'
            db.add(WatchlistItem(user_id=user.id, market=market,
                                 symbol=f'{index:05d}' if market == 'HK' else str(600000 + index), sort_order=index))

    now = datetime.now(timezone.utc)

    def quote(market, symbol):
        stamp = now + timedelta(days=1) if symbol == '600005' else now - timedelta(minutes=1)
        return QuoteResult({'symbol': symbol, 'price': 12.34, 'change_pct': -1.2, 'trade_time': stamp.isoformat()}, 'sina')

    provider = Mock(side_effect=quote)
    monkeypatch.setattr(watchlist._stock_data_svc, 'get_quote', provider)
    async with sessions() as db:
        result = await watchlist.get_watchlist_home(user, db)
    assert result.total == 4
    assert {call.args for call in provider.call_args_list} == {('CN', str(n)) for n in range(600005, 600009)}
    first, *others = result.items
    assert (first.latest_price, first.change_pct, first.data_state, first.quote_status) == (None, None, 'unavailable', 'failed')
    assert all((item.latest_price, item.change_pct, item.quote_status) == (12.34, -1.2, 'ok') for item in others)


@pytest.mark.parametrize('violation', ['future', 'symbol', 'currency'])
async def test_stock_quote_and_profile_strip_invalid_values(monkeypatch, violation):
    now = datetime.now(timezone.utc)
    quote = {'symbol': '600519', 'price': 12.34, 'change_pct': 1.2,
             'trade_time': (now - timedelta(minutes=1)).isoformat(), 'currency': 'CNY'}
    if violation == 'future':
        quote['trade_time'] = (now + timedelta(days=1)).isoformat()
    elif violation == 'symbol':
        quote['symbol'] = '000001'
    else:
        quote['currency'] = 'HKD'
    monkeypatch.setattr(stocks.stock_data_service, 'get_quote', Mock(return_value=QuoteResult(quote, 'sina')))
    monkeypatch.setattr(stocks.industry_classification_service, 'get_stock_industry', AsyncMock(return_value=None))
    monkeypatch.setattr(stocks.industry_classification_service, 'search_stocks', AsyncMock(return_value=[]))
    db = SimpleNamespace(execute=AsyncMock(return_value=MagicMock()), rollback=AsyncMock())
    db.execute.return_value.scalar_one_or_none.return_value = None
    db.execute.return_value.mappings.return_value.first.return_value = None
    user = SimpleNamespace(id='test')
    response = await stocks.get_quote('CN', '600519', user)
    assert response.status_code == 503 and b'12.34' not in response.body
    profile = await stocks.get_stock_profile('CN', '600519', user, db)
    assert (profile.quote.latest_price, profile.quote.change_pct, profile.quote.status) == (None, None, 'failed')
