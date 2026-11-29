"""Observed sector samples from one published daily batch. No news or LLM.

Aggregates all verifiable members, not the top-N hot-stock ranking. Equal-weight
sample returns are not official sector-index returns or predictions.
"""
from datetime import datetime, timedelta
from hashlib import sha256
import math
import re
from datetime import date
from typing import Literal
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt

from sqlalchemy import select

from app.models.shared_daily import SharedDailyBatch, SharedDailyQuote
from app.services.chat_industry_ranking import MARKET_ZONE, MAX_AGE_DAYS, EOD_MIN_COVERAGE, EOD_READY_TIME, constituent_version
from app.services.shared_daily import PILOT_INDUSTRIES, DAILY_UNITS, batch_hash, normalize_daily
from app.services.chat_company_news import markdown_label


def project_industry_market(batch, raw_quotes: dict, cutoff: datetime) -> dict:
    empty = {'records': [], 'fulfillment':'unavailable', 'reason_code':'INDUSTRY_MARKET_UNVERIFIED',
             'as_of':cutoff.isoformat(), 'coverage':'industry_market_samples'}
    today = cutoff.astimezone(MARKET_ZONE).date()
    try:
        if (batch.state != 'published' or not re.fullmatch(r'[a-f0-9]{64}', batch.input_hash or '')
                or not batch.fetched_at or not batch.published_at
                or batch.fetched_at.utcoffset() is None or batch.published_at.utcoffset() is None
                or not batch.fetched_at <= batch.published_at <= cutoff or batch.trade_date > today
                or batch.fetched_at < datetime.combine(batch.trade_date,EOD_READY_TIME,MARKET_ZONE)):
            return empty
        if batch.trade_date < today-timedelta(days=MAX_AGE_DAYS):
            return {**empty, 'reason_code':'INDUSTRY_MARKET_STALE'}
        if batch_hash(batch.trade_date, raw_quotes, batch.coverage) != batch.input_hash:
            return empty
        if not raw_quotes or any(not isinstance(values,dict) or set(values) != set(DAILY_UNITS) for values in raw_quotes.values()):
            return empty
        quotes, _ = normalize_daily([{'ts_code':code, 'trade_date':batch.trade_date.strftime('%Y%m%d'), **values}
                                     for code, values in raw_quotes.items()], batch.trade_date)
        # Do not mix first- and second-level sectors, or count one constituent
        # twice because a classification manifest is inconsistent.
        first = {code:entry for code,entry in batch.coverage.items()
                 if code in PILOT_INDUSTRIES and PILOT_INDUSTRIES[code][0] == 1 and entry.get('status') == 'published'}
        seen, overlap = {}, set()
        for code, entry in first.items():
            for member in entry.get('constituents', []):
                if member in seen and seen[member] != code:
                    overlap.update({code, seen[member]})
                seen[member] = code
        rows = []
        for code, entry in first.items():
            members = entry.get('constituents')
            if (code in overlap or not isinstance(members,list) or not members
                    or any(not isinstance(member,str) or not re.fullmatch(r'\d{6}\.(SH|SZ|BJ)',member) for member in members)
                    or len(set(members)) != len(members) or entry.get('constituent_count') != len(members)
                    or entry.get('constituent_version') != constituent_version(set(members))
                    or (entry.get('industry_level'), entry.get('industry_name')) != PILOT_INDUSTRIES[code]
                    or type(entry.get('eligible_count')) is not int
                    or not len(members)*EOD_MIN_COVERAGE <= entry['eligible_count'] <= len(members)):
                continue
            valid = [quotes[member] for member in members if member in quotes and
                     abs((quotes[member]['close']/quotes[member]['pre_close']-1)*100-quotes[member]['pct_chg']) <= 0.03]
            if len(valid) < len(members)*EOD_MIN_COVERAGE:
                continue
            average = sum(item['pct_chg'] for item in valid)/len(valid)
            amount = sum(item['amount']*1000 for item in valid)
            if not math.isfinite(average) or not math.isfinite(amount):
                continue
            rows.append({'evidence_id':sha256(f'{batch.id}:{code}:{batch.input_hash}'.encode()).hexdigest(),
                         'industry_code':code,'name':entry['industry_name'],'industry_level':1,
                         'avg_change_pct':round(average,4),'amount_cny':amount,
                         'up_count':sum(item['pct_chg']>0 for item in valid), 'sample_count':len(valid),
                         'constituent_count':len(members),'coverage_pct':round(100*len(valid)/len(members),1),
                         'constituent_version':entry['constituent_version'], 'trade_date':batch.trade_date.isoformat(),
                         'source':'tushare_daily','batch_id':str(batch.id),'input_hash':batch.input_hash})
        rows.sort(key=lambda row:(-row['avg_change_pct'], -row['amount_cny'], row['industry_code']))
        for rank,row in enumerate(rows,1):
            row['rank'] = rank
        return {**empty,'records':rows,'fulfillment':'partial' if rows else 'unavailable',
                'reason_code':('INDUSTRY_MARKET_LATEST_ONLY' if batch.trade_date != today else 'INDUSTRY_MARKET_LIMITED') if rows else 'INDUSTRY_MARKET_UNVERIFIED',
                'as_of':batch.fetched_at.isoformat(),'scope':{'market':'CN','industry_level':1,
                    'trade_date':batch.trade_date.isoformat(),'query_market_date':today.isoformat(),
                    'fetched_at':batch.fetched_at.isoformat(),'published_at':batch.published_at.isoformat(),
                    'query_as_of':cutoff.isoformat(),'batch_id':str(batch.id),'input_hash':batch.input_hash,
                    'observed_industries':len(rows),'tracked_industries':sum(level==1 for level,_ in PILOT_INDUSTRIES.values()),
                    'metric':'equal_weight_observed_constituents_pct_chg','ranking_basis':'sample_return_desc',
                    'classification_source':'sw_2021_swsresearch','is_official_industry_index':False}}
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return empty


class MarketScope(BaseModel):
    model_config = ConfigDict(extra='forbid')
    market: Literal['CN']
    industry_level: Literal[1]
    trade_date: date
    query_market_date: date
    query_as_of: AwareDatetime
    fetched_at: AwareDatetime
    published_at: AwareDatetime
    batch_id: str = Field(min_length=1,max_length=64)
    input_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    observed_industries: StrictInt = Field(ge=1,le=9)
    tracked_industries: StrictInt = Field(ge=1,le=100)
    metric: Literal['equal_weight_observed_constituents_pct_chg']
    ranking_basis: Literal['sample_return_desc']
    classification_source: Literal['sw_2021_swsresearch']
    is_official_industry_index: Literal[False]


class MarketRecord(BaseModel):
    model_config = ConfigDict(extra='forbid')
    evidence_id: str = Field(pattern=r'^[a-f0-9]{64}$')
    industry_code: str
    name: str = Field(min_length=1,max_length=128)
    industry_level: Literal[1]
    avg_change_pct: float = Field(strict=True,allow_inf_nan=False)
    amount_cny: float = Field(strict=True,gt=0,allow_inf_nan=False)
    up_count: StrictInt = Field(ge=0)
    sample_count: StrictInt = Field(ge=1,le=5999)
    constituent_count: StrictInt = Field(ge=1,le=5999)
    coverage_pct: float = Field(strict=True,ge=90,le=100,allow_inf_nan=False)
    constituent_version: str = Field(pattern=r'^[a-f0-9]{64}$')
    trade_date: date
    source: Literal['tushare_daily']
    batch_id: str
    input_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    rank: StrictInt = Field(ge=1,le=9)


def validate_publication(publication: dict) -> dict:
    scope = MarketScope.model_validate(publication['scope'])
    records = [MarketRecord.model_validate(row) for row in publication['records']]
    if (not 1 <= len(records) <= 9 or scope.observed_industries != len(records)
            or scope.tracked_industries != sum(level==1 for level,_ in PILOT_INDUSTRIES.values())
            or len({row.industry_code for row in records}) != len(records)
            or not scope.fetched_at <= scope.published_at <= scope.query_as_of
            or scope.trade_date > scope.query_market_date):
        raise ValueError('INDUSTRY_MARKET_SCOPE_INVALID')
    for rank,row in enumerate(records,1):
        if (row.rank != rank or PILOT_INDUSTRIES.get(row.industry_code) != (1,row.name)
                or (row.batch_id,row.input_hash,row.trade_date) != (scope.batch_id,scope.input_hash,scope.trade_date)
                or not row.up_count <= row.sample_count <= row.constituent_count
                or row.coverage_pct != round(100*row.sample_count/row.constituent_count,1)):
            raise ValueError('INDUSTRY_MARKET_RECORD_INVALID')
    if records != sorted(records,key=lambda row:(-row.avg_change_pct,-row.amount_cny,row.industry_code)):
        raise ValueError('INDUSTRY_MARKET_ORDER_INVALID')
    return {'scope':scope.model_dump(mode='json'),'records':[row.model_dump(mode='json') for row in records]}


async def read_industry_market(db, cutoff: datetime) -> dict:
    from app.core.config import settings
    if settings.industry_publication_read_v2_enabled:
        from app.services.industry_publication_quality import DATASET
        from app.services.industry_publication_reader import read_publication, empty_result
        if settings.industry_dataset_key != DATASET:
            return empty_result(cutoff, 'INDUSTRY_DATASET_UNSUPPORTED')
        # Explicit v2 mode never silently falls back to v1 numbers.
        return await read_publication(db, cutoff)
    empty={'records':[],'fulfillment':'unavailable','reason_code':'INDUSTRY_MARKET_SNAPSHOT_MISSING',
           'as_of':cutoff.isoformat(),'coverage':'industry_market_samples'}
    batch = await db.scalar(select(SharedDailyBatch).where(SharedDailyBatch.state=='published',
        SharedDailyBatch.published_at<=cutoff, SharedDailyBatch.trade_date<=cutoff.astimezone(MARKET_ZONE).date())
        .order_by(SharedDailyBatch.trade_date.desc()).limit(1))
    if batch is None:
        return empty
    rows = (await db.execute(select(SharedDailyQuote.ts_code,SharedDailyQuote.values).where(SharedDailyQuote.batch_id==batch.id))).all()
    return project_industry_market(batch,dict(rows),cutoff)


def render_industry_market(result: dict) -> str:
    rows = result.get('records') or []
    if not rows:
        return ('本次没有取得可核验的行业行情批次，暂时不能给出今天的具体行业名单。\n\n'
                '可以先按价格强弱、成交活跃度、上涨家数占比筛选，再核对消息与风险；这些是观察方法，不代表本次已完成行情分析。')
    scope = result['scope']
    lines=['## 行业行情观察线索',f"本次使用 {scope['trade_date']} 的已收录收盘日线，覆盖 {len(rows)} 个申万一级行业样本；不是全市场行业指数排名。"]
    if scope['trade_date'] != scope['query_market_date']:
        lines.append(f"北京时间查询日为 {scope['query_market_date']}，当前只有较早交易日批次；以下不代表今天盘中或当日收盘表现。")
    lines += ['按行情可用成分样本的等权涨跌幅排序，作为客观观察线索：']
    table = ['| 行业 | 样本平均涨跌幅 | 样本成交额（亿元） | 上涨家数/样本数 | 成分覆盖率 |',
             '|---|---:|---:|---:|---:|']
    for row in rows:
        table.append(f"| {markdown_label(row['name'])} | {row['avg_change_pct']:+.2f}% | {row['amount_cny']/1e8:.2f} | {row['up_count']}/{row['sample_count']} | {row['coverage_pct']:.1f}% |")
    lines.append('\n'.join(table))
    lines += ['样本等权表现不等于官方行业指数；成交活跃也不代表值得买入。此处没有据此推断上涨原因或未来收益。',
              f"数据时点：{result['as_of']}；仅比较同一批次及同一行业层级。未执行行业新闻检索或财报自动分析。"]
    return '\n\n'.join(lines)
