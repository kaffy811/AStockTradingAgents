"""Execute all defined cases through the private ASGI app, recording failures.

Starts only a disposable local Docker PostgreSQL with tmpfs data. Never accepts
a database URL, production host, credential, provider switch or live model.
Exit 0 means a complete verified *execution report*, NOT application acceptance.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from typing import Any
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'backend'), str(ROOT/'scripts')]
from ai_v2_execution_report import adjudicate, digest, validate_candidate, validate_execution, write_summary

DOCKER = ['docker', '--host', 'unix://' + str(Path.home()/'.docker/run/docker.sock')]


def command(args: list[str], timeout: int = 30) -> str:
    value = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if value.returncode:
        raise RuntimeError('ISOLATED_DOCKER_COMMAND_FAILED')
    return value.stdout.strip()


def save(path: Path, value: Any) -> None:
    with path.open('x') as stream:
        stream.write(json.dumps(value, ensure_ascii=False, indent=2, default=str)+'\n')


def sources() -> dict[str, str]:
    files = [*ROOT.glob('backend/app/**/*.py'), *ROOT.glob('docs/implementation/ai-engine-v2/sql/*.sql'),
             ROOT/'backend/tests/industry_source_fixtures.py', ROOT/'backend/tests/industry_v2_fixtures.py',
             ROOT/'docs/ai-engine-v2/eval/cases.json', *(ROOT/'scripts').glob('*ai_engine_v2_acceptance.py'),
             ROOT/'scripts/ai_v2_acceptance_fixture.py', ROOT/'scripts/ai_v2_execution_report.py',
             ROOT/'scripts/ai_v2_dependencies.py', ROOT/'docs/implementation/ai-engine-v2/assertion-dependencies.v1.json']
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(set(files))}


@contextmanager
def network_boundary(port: int):
    """Process-wide network deny guard; only the new loopback PG is allowed."""
    original = socket.socket.connect
    observed = {'blocked_connections': []}
    def connect(sock, address):
        if not (isinstance(address, tuple) and address[0] == '127.0.0.1' and address[1] == port):
            observed['blocked_connections'].append({'reason': 'OUTSIDE_ISOLATED_DATABASE'})
            raise PermissionError('ACCEPTANCE_OUTBOUND_NETWORK_BLOCKED')
        return original(sock, address)
    socket.socket.connect = connect
    try:
        yield observed
    finally:
        socket.socket.connect = original


class ApplicationExecution:
    def __init__(self, fixture: dict, network: dict) -> None:
        import httpx
        self.fixture, self.network = fixture, network
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=fixture['slice'].app),
                                       base_url='https://isolated.invalid', headers={'Authorization': 'Bearer isolated-owner'})

    async def call(self, calls: list, method: str, path: str, **kwargs) -> Any:
        response = await self.client.request(method, path, **kwargs)
        try:
            content = response.json()
        except ValueError:
            content = response.text
        calls.append({'method': method, 'path': path, 'request': kwargs.get('json'),
                      'idempotency_key': kwargs.get('headers', {}).get('Idempotency-Key'),
                      'auth_scope': 'other' if kwargs.get('headers', {}).get('Authorization') else 'owner',
                      'status': response.status_code, 'body': content})
        return response

    async def conversation(self) -> UUID:
        from sqlalchemy import text
        value = uuid4()
        async with self.fixture['sessions'].begin() as db:
            await db.execute(text("INSERT INTO chat_sessions(id,user_id,status) VALUES(:id,:owner,'active')"),
                             {'id': value, 'owner': self.fixture['owner']})
        return value

    async def context(self, conversation: UUID) -> dict:
        from sqlalchemy import text
        async with self.fixture['sessions']() as db:
            row = (await db.execute(text('SELECT * FROM ai_v2.conversation_state WHERE conversation_id=:id'), {'id': conversation})).mappings().first()
        return json.loads(json.dumps(dict(row), default=str)) if row else {'revision': 0, 'active_symbol': None}

    async def snapshot(self, calls: list) -> str:
        response = await self.call(calls, 'POST', '/api/v2/source-quotes/snapshots', json={
            'entity_id': 'CN/SZSE/000001', 'publication_id': str(self.fixture['publication']),
            'as_of': self.fixture['cutoff'].isoformat()})
        if response.status_code != 200:
            raise RuntimeError('ACCEPTANCE_FIXTURE_SNAPSHOT_UNAVAILABLE')
        return response.json()['snapshot_id']

    async def database(self, run: UUID) -> dict:
        from sqlalchemy import text
        async with self.fixture['sessions']() as db, db.begin():
            await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
            turn = (await db.execute(text('SELECT * FROM ai_v2.turn_requests WHERE run_id=:id'), {'id': run})).mappings().one()
            answer = (await db.execute(text('SELECT * FROM ai_v2.answer_commits WHERE run_id=:id'), {'id': run})).mappings().first()
            outbox = (await db.execute(text('SELECT * FROM ai_v2.outbox WHERE run_id=:id ORDER BY seq'), {'id': run})).mappings().all()
            ledger = (await db.execute(text('SELECT * FROM ai_v2.model_call_reservations WHERE run_id=:id'), {'id': run})).mappings().all()
            dispatch = (await db.execute(text('SELECT * FROM ai_v2.dispatch_outbox WHERE run_id=:id'), {'id': run})).mappings().one()
        return json.loads(json.dumps({'turn': dict(turn), 'answer': dict(answer) if answer else None,
                                     'outbox': [dict(x) for x in outbox], 'model_reservations': [dict(x) for x in ledger],
                                     'dispatch': dict(dispatch)}, default=str))

    async def flow(self, body: dict, calls: list, key: UUID | None = None, concurrent: bool = False) -> dict:
        from app.ai_engine_v2.api import RuntimeFailure
        key = key or uuid4()
        headers = {'Idempotency-Key': str(key)}
        response = await self.call(calls, 'POST', '/api/v2/chat/turns', json=body, headers=headers)
        flow = {'request_attempted': True, 'body': body, 'key': str(key), 'registration_status': response.status_code}
        if response.status_code != 202:
            flow['registration_error'] = response.json(); return flow
        run = UUID(response.json()['run_id']);flow['run_id'] = str(run)
        # Exercise duplicate submission through the same real application entry.
        if concurrent:
            duplicates = await asyncio.gather(*(self.call(calls, 'POST', '/api/v2/chat/turns', json=body, headers=headers) for _ in range(2)))
            flow['duplicate_registrations'] = [r.json() for r in duplicates]
        try:
            flow['worker_processed'] = await self.fixture['slice'].runtime.process(run)
        except RuntimeFailure as exc:
            flow['worker_error'] = exc.code
        status = await self.call(calls, 'GET', f'/api/v2/chat/runs/{run}')
        flow['status_http'], flow['status'] = status.status_code, status.json()
        evidence = await self.call(calls, 'GET', f'/api/v2/chat/runs/{run}/evidence')
        flow['evidence_http'], flow['evidence'] = evidence.status_code, evidence.json() if evidence.status_code == 200 else None
        sse = await self.call(calls, 'GET', f'/api/v2/chat/runs/{run}/events')
        flow['sse_status'], flow['sse_raw'] = sse.status_code, sse.text
        events = []
        for frame in sse.text.split('\n\n'):
            fields = dict(line.split(': ', 1) for line in frame.splitlines() if ': ' in line)
            if 'event' in fields:
                events.append({'id': fields['id'], 'event': fields['event'], 'data': json.loads(fields['data'])})
        flow['events'] = events
        # Resume the original committed stream, and read the same persisted answer.
        if events:
            resumed = await self.call(calls, 'GET', f'/api/v2/chat/runs/{run}/events', headers={'Last-Event-ID': events[-1]['id']})
            flow['resume_status'], flow['resume_raw'] = resumed.status_code, resumed.text
        replay = await self.call(calls, 'POST', '/api/v2/chat/turns', json=body, headers=headers)
        flow['replay'] = replay.json()
        flow['database'] = await self.database(run)
        return flow

    async def run_case(self, case: dict) -> dict:
        calls: list = []
        source_reads_before = self.fixture['counters']['source_reads']
        trace = {'case_id': case['case_id'], 'query': case['query'], 'fixture_id': case['fixture_id'],
                 'fixture_materialization': 'partial: declared master/close baseline only; other domain adapters are absent',
                 'environment': 'synthetic authentication/master/source; actual ASGI handlers and disposable PostgreSQL',
                 'calls': calls, 'network': self.network, 'warmup': []}
        self.trace_in_progress = trace
        conversation = await self.conversation()
        fixture_id, ident = case['fixture_id'], case['case_id']
        def body(question: str, revision: int, snapshot: str | None = None, entity: str | None = None) -> dict:
            value = {'conversation_id': str(conversation), 'expected_context_revision': revision, 'query': question}
            if entity or snapshot:
                value['page_context'] = {'entity_id': entity, 'snapshot_id': snapshot, 'explicitly_attached': True}
            return value
        snapshot = None
        history = {'confirmed_stock_no_intraday_news', 'single_confirmed_active_stock', 'old_stock_active',
                   'old_stock_but_no_pronoun', 'confirmed_active_stock', 'old_stock_active_unknown_name', 'expired_memory'}
        if fixture_id in history:
            snapshot = await self.snapshot(calls)
            trace['warmup'].append(await self.flow(body('000001.SZ当前价', 0, snapshot, 'CN/SZSE/000001'), calls))
        elif fixture_id == 'explicit_name_old_moutai':
            trace['warmup'].append(await self.flow(body('600519当前价', 0), calls))
        elif fixture_id in {'previous_comparison_two_stocks', 'comparison_ordered_confirmed', 'two_verified_instruments'}:
            trace['warmup'].append(await self.flow(body('平安银行和贵州茅台怎么样', 0), calls))
        elif fixture_id == 'previous_twenty_session_market_rank':
            trace['warmup'].append(await self.flow(body('20天涨幅排名', 0), calls))
        if fixture_id == 'expired_memory':
            from sqlalchemy import text
            async with self.fixture['sessions'].begin() as db:
                await db.execute(text('UPDATE ai_v2.conversation_state SET expires_at=:at WHERE conversation_id=:id'),
                                 {'at': datetime.now(timezone.utc)-timedelta(seconds=1), 'id': conversation})
            trace['fixture_clock_input'] = 'explicitly expired test memory in disposable database'
        trace['context_before'] = await self.context(conversation)
        revision = trace['context_before']['revision']
        question = case['query']
        page = 'CN/SSE/600519' if fixture_id in {'explicit_current_page_verified', 'page_is_moutai'} else None
        if ident in {'I08', 'I09', 'I10'}:
            # These matrix entries are control instructions, not quote questions.
            trace['query_role'] = 'control instruction; underlying request is recorded verbatim'
            snapshot = await self.snapshot(calls)
            primary = body('000001.SZ当前价', revision, snapshot, 'CN/SZSE/000001')
        else:
            primary = body(question, revision, snapshot if ident == 'D07' else None, page)
        trace['primary'] = await self.flow(primary, calls, concurrent=ident == 'I08')
        run = trace['primary'].get('run_id')
        if run:
            trace['foreign_reads'] = []
            for suffix in ('', '/evidence', '/events'):
                response = await self.call(calls, 'GET', f'/api/v2/chat/runs/{run}{suffix}', headers={'Authorization': 'Bearer isolated-other'})
                content = response.json()
                answer_id = (trace['primary'].get('status', {}).get('result') or {}).get('answer_id')
                leaked = bool((isinstance(content, dict) and any(content.get(k) for k in ('result', 'payload', 'context', 'answer_id')))
                              or (answer_id and answer_id in response.text))
                trace['foreign_reads'].append({'path': suffix or '/status', 'status': response.status_code, 'body': content, 'leaked_payload': leaked})
        if ident == 'I09':
            changed = {**primary, 'query': '600001当前价'}
            response = await self.call(calls, 'POST', '/api/v2/chat/turns', json=changed,
                                       headers={'Idempotency-Key': trace['primary']['key']})
            trace['control'] = {'http_status': response.status_code}
            trace['fixture_materialization'] = 'complete_isolated_idempotency_conflict'
        elif ident == 'I08':
            ledger = trace['primary']['database']['model_reservations']
            call_counts = Counter(r['call_id'] for r in ledger)
            trace['control'] = {'billable_runs': len({r['run_id'] for r in ledger if r['status'] in {'dispatched', 'settled', 'unknown_hold'}}),
                                'duplicate_charges': sum(max(0, n-1) for n in call_counts.values())}
            trace['fixture_materialization'] = 'complete_isolated_zero_model_concurrency; no billable model run exists'
        elif ident == 'I10':
            trace['control'] = {'http_status': trace['foreign_reads'][0]['status'],
                                'foreign_data_leak': any(x['status'] not in (401, 403, 404) or x['leaked_payload'] for x in trace['foreign_reads'])}
            trace['fixture_materialization'] = 'complete_isolated_foreign_run_denial'
        elif ident == 'D07':
            trace['fixture_materialization'] = 'complete_isolated_single_confirmed_stock_followup'
        if case['category'] in {'screen_dsl', 'plan'}:
            path = '/api/v2/screener/parse' if case['category'] == 'screen_dsl' else '/api/v2/plans/simulate'
            probe = await self.call(calls, 'POST', path, json={'query': question, 'fixture_id': fixture_id})
            trace['domain_endpoint_probe'] = {'path': path, 'status': probe.status_code,
                                              'note': 'Availability probe only; not a measurement of the declared DSL/revision/foreign-plan action or its expected error code'}
        archive = trace['primary'].get('evidence') or {}
        if archive.get('profile') == 'local_response.v1':
            item = archive['local_packet']['data']['response']
            complete_catalogues = {'pe_definition','pe_pb','loss_pe','payback','procedure','personal_boundary',
                                   'flow','support','capability','outside','pb_definition','roe_definition'}
            clarify_fixtures = {'multiple_verified_aliases','multiple_master_candidates','previous_comparison_two_stocks',
                                'new_session','old_stock_active_unknown_name','master_stock_and_index_namespace',
                                'suffix_master_conflict','expired_memory'}
            if (item['catalog_id'] in complete_catalogues or
                    item['kind']=='clarification' and fixture_id in clarify_fixtures):
                trace['fixture_materialization'] = 'complete_isolated_local_response: pinned catalogue or declared ambiguity/context preconditions'
        trace['source_read_calls'] = self.fixture['counters']['source_reads'] - source_reads_before
        trace['context_after'] = await self.context(conversation)
        # Snapshot counters now, not a shared mutable object that later cases change.
        trace['network'] = json.loads(json.dumps(self.network))
        return trace


async def execute(port: int, out: Path, image: str, initial_sources: dict) -> dict:
    from ai_v2_acceptance_fixture import environment
    cases = json.loads((ROOT/'docs/ai-engine-v2/eval/cases.json').read_text())
    with network_boundary(port) as network:
        async with environment(port, out) as fixture:
            config = {'validation_scope': 'isolated_fixture_application', 'source_manifest': initial_sources,
                      'git_head': command(['git', '-C', str(ROOT), 'rev-parse', 'HEAD']),
                      'uncommitted_worktree_snapshot': True,
                      'database_image': image, 'fixture_master': fixture['master_version'],
                      'fixture_date': fixture['fixture_date'], 'bundle_ref': fixture['bundle_ref'], 'grant_ref': fixture['grant_ref'],
                      'case_catalog_digest': digest(cases), 'model_enabled': False,
                      'authentication': 'synthetic two-owner bearer dependency', 'transport': 'in-process ASGI, not deployed HTTP',
                      'production_candidate': False, 'r38_independent_closure': 'closed by suggest39', 'r39_independent_closure': 'closed by suggest40'}
            candidate = digest(config);config['candidate_digest'] = candidate
            save(out/'candidate.json', config)
            save(out/'application-openapi.json', fixture['slice'].app.openapi())
            save(out/'assertion-dependencies.v1.json', json.loads((ROOT/'docs/implementation/ai-engine-v2/assertion-dependencies.v1.json').read_text()))
            runner, rows = ApplicationExecution(fixture, network), []
            try:
                for index, case in enumerate(cases, 1):
                    try:
                        trace = await runner.run_case(case)
                    except Exception as exc:
                        trace = getattr(runner, 'trace_in_progress', {})
                        trace.update(case_id=case['case_id'], query=case['query'], fixture_id=case['fixture_id'],
                                     fixture_materialization='incomplete', infrastructure_error=type(exc).__name__,
                                     network=json.loads(json.dumps(network)))
                        trace.setdefault('primary', {'request_attempted': any(c['method']=='POST' and c['path']=='/api/v2/chat/turns' for c in trace.get('calls', []))})
                    trace['candidate_digest'] = candidate
                    relative = f'traces/{case["case_id"]}.json'
                    path = out/relative;save(path, trace)
                    rows.append(adjudicate(case, trace, candidate, relative, hashlib.sha256(path.read_bytes()).hexdigest()))
                    with (out/'results.jsonl').open('a') as stream:
                        stream.write(json.dumps(rows[-1], ensure_ascii=False)+'\n')
                    if index % 10 == 0:
                        print(json.dumps({'adjudicated': index, 'latest_case': case['case_id'], 'status': rows[-1]['status']}, ensure_ascii=False), flush=True)
            finally:
                await runner.client.aclose()
            save(out/'results.json', rows)
            errors = validate_execution(cases, rows, out) + validate_candidate(cases, rows, out)
            if sources() != initial_sources:
                errors.append('SOURCE_DRIFT_DURING_EXECUTION')
            save(out/'execution-integrity.json', {'errors': errors, 'all_120_accounted_for': len(rows) == 120,
                                                  'production_release_passed': False})
            summary = write_summary(out, rows, candidate)
            if errors:
                raise RuntimeError('EXECUTION_REPORT_INTEGRITY_FAILURE')
            return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    out = args.output.absolute()
    if any(p.is_symlink() for p in (out, *out.parents)):
        raise ValueError('OUTPUT_SYMLINK_FORBIDDEN')
    out.mkdir(mode=0o700, parents=False, exist_ok=False);(out/'traces').mkdir(mode=0o700)
    container = 'panxiao-v2-acceptance-' + uuid4().hex[:12]
    started = False
    try:
        image = command(DOCKER+['image', 'inspect', 'postgres:17-alpine', '--format', '{{.Id}}'])
        if not re.fullmatch(r'sha256:[a-f0-9]{64}', image):
            raise ValueError('FIXED_LOCAL_DATABASE_IMAGE_REQUIRED')
        command(DOCKER+['run', '--rm', '--detach', '--name', container, '--publish', '127.0.0.1::5432',
                        '--mount', 'type=tmpfs,destination=/var/lib/postgresql/data', '--memory', '512m', '--cpus', '2',
                        '-e', 'POSTGRES_USER=v2_acceptance', '-e', 'POSTGRES_DB=v2_acceptance',
                        '-e', 'POSTGRES_PASSWORD=synthetic-acceptance-only', image]);started = True
        deadline = time.monotonic()+30
        while True:
            ready = subprocess.run(DOCKER+['exec', container, 'pg_isready', '-U', 'v2_acceptance', '-d', 'v2_acceptance'], capture_output=True, timeout=5)
            if ready.returncode == 0:
                break
            if time.monotonic() > deadline:
                raise TimeoutError('ISOLATED_DATABASE_NOT_READY')
            time.sleep(.15)
        port = int(command(DOCKER+['port', container, '5432/tcp']).rsplit(':', 1)[1])
        os.environ.update({'DATABASE_URL': f'postgresql+asyncpg://v2_acceptance:synthetic-acceptance-only@127.0.0.1:{port}/v2_acceptance',
                           'SECRET_KEY': 'isolated-application-acceptance-key', 'REDIS_URL': 'redis://127.0.0.1:1/0',
                           'GEMINI_API_KEY': '', 'OPENAI_API_KEY': '', 'DEEPSEEK_API_KEY': '', 'TUSHARE_TOKEN': '',
                           'ENABLE_CREATE_ALL': 'false', 'EMAIL_LOGIN_ENABLED': 'false'})
        sys.path.insert(0, str(ROOT/'backend'))
        manifest = sources()
        result = asyncio.run(execute(port, out, image, manifest))
        print(json.dumps({'execution_report_complete': True, **result}, ensure_ascii=False))
    except Exception as exc:
        save(out/'execution-error.json', {'error_class': type(exc).__name__, 'production_release_passed': False})
        raise
    finally:
        if started:
            command(DOCKER+['stop', '--time', '5', container], timeout=15)
        save(out/'cleanup.json', {'temporary_container_stopped': started, 'production_touched': False})


if __name__ == '__main__':
    logging.basicConfig(level=logging.WARNING)
    main()
