"""Initialize/transfer the one private budget fence; never invoke a model.

Run on the chosen single execution host. Do not download authority/credential
files. A transfer needs two explicit administrator identities and an empty
phase on the target; it never grants permissions, clears unknown usage, or
increases the original phase cap.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.database import AsyncSessionLocal, async_engine
from app.services.full_report import paid_domain
from app.services.full_report.reviews import ReviewError

log=logging.getLogger(__name__)


async def main(args:argparse.Namespace) -> int:
    target_engine=None
    try:
        if args.command=='initialize':
            state=await paid_domain.initialize(args.path,args.actor,sessions=AsyncSessionLocal,audit_sha256=args.audit_sha256)
        else:
            target=os.environ.get('FULL_ANALYSIS_HANDOFF_TARGET_DATABASE_URL')
            if not target or args.target_actor is None:
                raise ReviewError('ANALYSIS_HANDOFF_TARGET_REQUIRED')
            target_engine=create_async_engine(target,pool_size=1,max_overflow=0)
            state=await paid_domain.handoff(args.path,args.actor,args.target_actor,source_sessions=AsyncSessionLocal,
                target_sessions=async_sessionmaker(target_engine,expire_on_commit=False),audit_sha256=args.audit_sha256)
        print(json.dumps({'operation':args.command,'authority_state_sha256':state['state_sha256'],
             'phase_id':state['phase_policy']['id'],'phase_cap':state['phase_policy']['cap'],
             'charged_or_held':state['charged_or_held'],'new_model_calls':0}))
        return 0
    except ReviewError as exc:
        print(json.dumps({'error_code':exc.code,'new_model_calls':0}));return 1
    except Exception as exc:
        log.error('Authority operation failed type=%s',type(exc).__name__)
        print(json.dumps({'error_code':'ANALYSIS_AUTHORITY_OPERATION_FAILED','new_model_calls':0}));return 1
    finally:
        if target_engine is not None:await target_engine.dispose()
        await async_engine.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['initialize','handoff'])
    parser.add_argument('--path',type=Path,required=True)
    parser.add_argument('--actor',type=UUID,required=True)
    parser.add_argument('--target-actor',type=UUID)
    parser.add_argument('--audit-sha256',required=True)
    raise SystemExit(asyncio.run(main(parser.parse_args())))
