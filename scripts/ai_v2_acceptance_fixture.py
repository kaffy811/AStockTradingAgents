"""Explicit synthetic environment for the private application's acceptance run.

No pytest execution or monkeypatching of routing/answers. Only fixture setup
writes the disposable database; questions use the existing ASGI application.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
from fastapi import Header, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai_engine_v2.router import MasterEntity, MasterIndex
from app.ai_engine_v2.source_application import build_source_quote_slice
from app.ai_engine_v2.published_sources import PublishedSourceAdapter, REQUIRED_ENDPOINTS
from app.services.industry_publication_quality import digest, validate_and_aggregate
from app.services.industry_source_archive import PrivateSourceArchive
from tests.industry_source_fixtures import IDENTITY, KEY, archived_bundle

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DDL = '''
CREATE TABLE industry_quote_batches(id uuid PRIMARY KEY,trade_date date,content_hash text,
 fetched_at timestamptz,metadata_payload jsonb);
CREATE TABLE industry_quote_rows(batch_id uuid,ts_code text,values jsonb,row_hash text,
 PRIMARY KEY(batch_id,ts_code));
CREATE TABLE industry_publications(id uuid PRIMARY KEY,dataset_key text,trade_date date,revision int,
 quote_batch_id uuid,input_hash text,output_hash text,payload jsonb,policy_version text,
 calculation_version text,observed_at timestamptz,validated_at timestamptz,sealed_at timestamptz);
CREATE TABLE industry_publication_events(environment text,dataset_key text,trade_date date,
 generation bigint,to_publication_id uuid,occurred_at timestamptz);
'''


def master() -> MasterIndex:
    rows = [
        ('CN/SZSE/000001', '平安银行', ('平安', '000001', '000001.SZ')),
        ('CN/SSE/601318', '中国平安', ('平安', '601318', '601318.SH')),
        ('CN/SSE/688146', '中船特气', ('中船', '688146', '688146.SH')),
        ('CN/SSE/600150', '中国船舶', ('中船', '600150', '600150.SH')),
        ('CN/SSE/600519', '贵州茅台', ('600519', '600519.SH')),
        ('CN/SZSE/000333', '美的集团', ('美的', '000333', '000333.SZ')),
        ('CN/SZSE/000725', '京东方A', ('000725', '000725.SZ')),
        ('CN/SZSE/300166', '东方国信', ('300166', '300166.SZ')),
        ('CN/SZSE/301396', '宏景科技', ('301396', '301396.SZ')),
        ('CN/SSE/600001', '合成证券', ('600001', '600001.SH')),
    ]
    start, end = datetime(2020, 1, 1, tzinfo=timezone.utc), datetime(2035, 1, 1, tzinfo=timezone.utc)
    entities = [MasterEntity(code, name, 'instrument', aliases, start, end) for code, name, aliases in rows]
    entities.append(MasterEntity('SYNTHETIC/SSE/INDEX/000001', '上证指数', 'market', ('000001', '上证'), start, end))
    return MasterIndex(tuple(entities), version='acceptance-synthetic-master-v1')


@asynccontextmanager
async def environment(port: int, out: Path):
    """Only a newly created, empty, dedicated loopback database is accepted."""
    connection = await asyncpg.connect(host='127.0.0.1', port=port, user='v2_acceptance',
                                      password='synthetic-acceptance-only', database='v2_acceptance')
    try:
        if await connection.fetchval("SELECT count(*) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema')"):
            raise ValueError('REFUSING_NONEMPTY_ACCEPTANCE_DATABASE')
        await connection.execute('CREATE TABLE app_users(id uuid PRIMARY KEY); CREATE TABLE chat_sessions(id uuid PRIMARY KEY,user_id uuid REFERENCES app_users(id),status text NOT NULL)')
        await connection.execute((ROOT/'docs/implementation/ai-engine-v2/sql/001_foundation.sql').read_text())
        await connection.execute(SOURCE_DDL)
    finally:
        await connection.close()
    engine = create_async_engine(
        f'postgresql+asyncpg://v2_acceptance:synthetic-acceptance-only@127.0.0.1:{port}/v2_acceptance',
        pool_size=4, max_overflow=0, hide_parameters=True, connect_args={'command_timeout': 5},
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    owner, other = uuid4(), uuid4()
    try:
        async with sessions.begin() as db:
            await db.execute(text('INSERT INTO app_users(id) VALUES(:a),(:b)'), {'a': owner, 'b': other})
        with PrivateSourceArchive(out/'fixture-archive', KEY) as archive:
            admission, ref, bundle, _ = await archived_bundle(archive, day=date(2026, 11, 24))
            cutoff = datetime.now(timezone.utc)
            inputs = await admission.admit(ref, cutoff)
            candidate = validate_and_aggregate(inputs, cutoff)
            content = candidate['inputs']
            metadata = {k: content[k] for k in ('quote_source', 'units', 'calendar', 'calendar_source',
                                               'security_master_ref', 'security_master_codes', 'excluded_quotes', 'archive_bundle_ref')}
            publication, batch = uuid4(), uuid4()
            observed = datetime.fromisoformat(candidate['observed_at'])
            payload = {'metrics': candidate['metrics'], 'quality': candidate['quality']}
            async with sessions.begin() as db:
                await db.execute(text('INSERT INTO industry_quote_batches VALUES(:id,:day,:hash,:fetched,CAST(:metadata AS jsonb))'),
                                 {'id': batch, 'day': inputs.trade_date, 'fetched': inputs.quote_source.observed_at,
                                  'hash': digest({'metadata': metadata, 'rows': content['quotes']}), 'metadata': json.dumps(metadata)})
                for code, values in content['quotes'].items():
                    await db.execute(text('INSERT INTO industry_quote_rows VALUES(:id,:code,CAST(:v AS jsonb),:h)'),
                                     {'id': batch, 'code': code, 'v': json.dumps(values), 'h': digest(values)})
                await db.execute(text('''INSERT INTO industry_publications VALUES
                    (:id,:dataset,:day,1,:batch,:input,:output,CAST(:p AS jsonb),:policy,:calc,:observed,:validated,:sealed)'''),
                    {'id': publication, 'dataset': candidate['dataset_key'], 'day': inputs.trade_date, 'batch': batch,
                     'input': candidate['input_hash'], 'output': candidate['output_hash'], 'p': json.dumps(payload),
                     'policy': candidate['policy_version'], 'calc': candidate['calculation_version'],
                     'observed': observed, 'validated': observed+timedelta(seconds=1), 'sealed': observed+timedelta(seconds=2)})
                await db.execute(text("INSERT INTO industry_publication_events VALUES('shadow',:d,:day,1,:id,:at)"),
                                 {'d': candidate['dataset_key'], 'day': inputs.trade_date, 'id': publication, 'at': observed+timedelta(seconds=3)})
            document = archive.write_raw(b'Synthetic acceptance grant only. NOT a supplier agreement or approval.')
            grant = archive.write_signed('bundle', {
                'kind': 'source_use_review.v1', 'account_ref': IDENTITY['account_ref'], 'scope': 'website_display',
                'reviewer_ref': 'synthetic-acceptance-no-real-review', 'reviewed_at': (cutoff-timedelta(hours=1)).isoformat(),
                'valid_from': (cutoff-timedelta(days=1)).isoformat(), 'valid_until': (cutoff+timedelta(days=1)).isoformat(),
                'owner_ids': [str(owner)], 'endpoints': sorted(REQUIRED_ENDPOINTS), 'environments': ['shadow'],
                'supplier_document_ref': document,
            })
            adapter = PublishedSourceAdapter(sessions, admission, source_use_review_ref=grant)
            counters = {'source_reads': 0}
            read_quote = adapter.read_quote
            async def measured_read(**kwargs):
                counters['source_reads'] += 1
                return await read_quote(**kwargs)
            adapter.read_quote = measured_read
            async def authenticate(authorization: str | None = Header(default=None)) -> UUID:
                if authorization == 'Bearer isolated-owner':
                    return owner
                if authorization == 'Bearer isolated-other':
                    return other
                raise HTTPException(401)
            sliced = build_source_quote_slice(sessions, master(), adapter, authenticate)
            yield {'slice': sliced, 'sessions': sessions, 'owner': owner, 'other': other, 'publication': publication,
                   'cutoff': cutoff, 'bundle_ref': ref, 'grant_ref': grant, 'fixture_date': inputs.trade_date.isoformat(),
                   'master_version': sliced.runtime.master.version, 'counters': counters}
    finally:
        await engine.dispose()
