"""One supervised, provider-free template recovery per run; no public endpoint.

Requires draft 002. All unobservable/remote/legacy workers and any model call
record remain held. This is deliberately not a generic paid-worker retry API.
"""
from __future__ import annotations

import logging
from multiprocessing.process import BaseProcess
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .api import RuntimeFailure
from .claims import RoutePlan
from .postgres_runtime import PostgresTemplateRuntime
from .supervision import ChildSupervisor
from .transactions import write_transaction

log = logging.getLogger(__name__)


class SupervisedTemplateRecovery:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession],
        runtime: PostgresTemplateRuntime, supervisor: ChildSupervisor,
    ) -> None:
        if sessions is not runtime.sessions:
            raise ValueError('RECOVERY_DATABASE_SCOPE_MISMATCH')
        self.sessions, self.runtime, self.supervisor = sessions, runtime, supervisor

    async def register(self, process: BaseProcess) -> UUID:
        """Register before allowing the child to claim; no process is started here."""
        identity = self.supervisor.track(process)
        async with write_transaction(self.sessions) as db:
            await db.execute(text('''INSERT INTO ai_v2.worker_instances
                (worker_id,supervisor_id,process_id) VALUES(:worker,:supervisor,:pid)
                ON CONFLICT(worker_id) DO NOTHING'''), {
                'worker': identity.worker_id, 'supervisor': identity.supervisor_id,
                'pid': identity.process_id,
            })
            existing = (await db.execute(text('''SELECT supervisor_id,process_id
                FROM ai_v2.worker_instances WHERE worker_id=:worker'''),
                {'worker':identity.worker_id})).one()
            if (existing.supervisor_id, existing.process_id) != (
                identity.supervisor_id, identity.process_id,
            ):
                raise RuntimeFailure(409, 'WORKER_IDENTITY_MISMATCH')
        return identity.worker_id

    async def recover(self, owner: UUID, run: UUID, expected_token: UUID) -> dict:
        replacement = uuid4()
        execute = False
        async with write_transaction(self.sessions) as db:
            # Match the writer's lock order; unrelated runs remain independent.
            await db.execute(text('''SELECT run_id FROM ai_v2.turn_requests
                WHERE run_id=:run AND owner_id=:owner FOR NO KEY UPDATE'''),
                {'run':run,'owner':owner})
            turn = await self.runtime._owned(db, owner, run)
            dispatch = (await db.execute(text('''SELECT * FROM ai_v2.dispatch_outbox
                WHERE run_id=:run FOR UPDATE'''), {'run':run})).mappings().one()
            prior = (await db.execute(text('''SELECT * FROM ai_v2.template_recovery_attempts
                WHERE run_id=:run'''), {'run':run})).mappings().first()
            if prior is not None:
                if (prior['previous_token'] != expected_token or
                        prior['replacement_token'] != dispatch['claim_token']):
                    raise RuntimeFailure(409, 'WORKER_FENCE_REJECTED')
                # Replaying a lost response or concurrent recovery is read-only:
                # never run the replacement twice, even while it is still busy.
            elif dispatch['claim_token'] != expected_token:
                raise RuntimeFailure(409, 'WORKER_FENCE_REJECTED')
            elif turn['execution_status'] == 'succeeded':
                # A committed answer wins over any recovery request. Status below
                # still revalidates ownership, evidence, hashes and templates.
                pass
            else:
                await self._admit(db, run, turn, dispatch)
                observed = self.supervisor.observe_exit(dispatch['worker_id'])
                registered = (await db.execute(text('''SELECT * FROM ai_v2.worker_instances
                    WHERE worker_id=:worker'''),
                    {'worker':dispatch['worker_id']})).mappings().one()
                identity = observed.identity
                if (registered['supervisor_id'], registered['process_id']) != (
                    identity.supervisor_id, identity.process_id,
                ):
                    raise RuntimeFailure(409, 'WORKER_IDENTITY_MISMATCH')
                await db.execute(text('''INSERT INTO ai_v2.template_recovery_attempts
                    (run_id,worker_id,supervisor_id,previous_token,replacement_token,
                     process_id,exit_code,observed_at)
                    VALUES(:run,:worker,:supervisor,:old,:new,:pid,:code,:observed)'''), {
                    'run':run,'worker':identity.worker_id,'supervisor':identity.supervisor_id,
                    'old':expected_token,'new':replacement,'pid':identity.process_id,
                    'code':observed.exit_code,'observed':observed.observed_at,
                })
                # No queued reset, no new dispatch or public status event. The
                # replacement renders the original immutable input under a new
                # token. It runs in this controller; if the controller dies, no
                # second blind takeover is supported by this first profile.
                await db.execute(text('''UPDATE ai_v2.dispatch_outbox
                    SET claim_token=:new,worker_id=NULL WHERE run_id=:run'''),
                    {'new':replacement,'run':run})
                execute = True
                row = dict(turn)
        if execute:
            log.info('v2_template_recovery_admitted run_id=%s', run)
            await self.runtime._process_claimed(run, row, replacement)
        return await self.runtime.status(owner, run)

    async def _admit(self, db: AsyncSession, run: UUID, turn: dict, dispatch: dict) -> None:
        if (turn['execution_status'] != 'running' or turn['model_status'] != 'disabled'
                or dispatch['completed_at'] is not None or dispatch['worker_id'] is None
                or dispatch['executor_profile'] != 'template_quote_v1'):
            raise RuntimeFailure(409, 'TEMPLATE_RECOVERY_NOT_ADMITTED')
        paid = await db.scalar(text('''SELECT count(*) FROM ai_v2.model_call_reservations
            WHERE run_id=:run'''), {'run':run})
        answers = await db.scalar(text('''SELECT count(*) FROM ai_v2.answer_commits
            WHERE run_id=:run'''), {'run':run})
        events = (await db.execute(text('''SELECT seq,event_type,payload FROM ai_v2.outbox
            WHERE run_id=:run ORDER BY seq'''), {'run':run})).all()
        if paid or answers or events != [(1,'status',{'phase':'running'})]:
            raise RuntimeFailure(409, 'TEMPLATE_RECOVERY_NOT_ADMITTED')
        plan = RoutePlan.model_validate(turn['route_plan'])
        if (plan.decision != 'execute' or len(plan.tasks) != 1
                or plan.tasks[0].subtype != 'quote' or len(plan.tasks[0].targets) != 1
                or plan.tasks[0].required_capabilities != ['quotes']):
            raise RuntimeFailure(409, 'TEMPLATE_RECOVERY_NOT_ADMITTED')
