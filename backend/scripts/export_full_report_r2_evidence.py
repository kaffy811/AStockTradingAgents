"""Read-only frozen R2 evidence export. No models, accounts, approvals or HTTP.

Only owner-only local PostgreSQL sockets are accepted. A manifest is written last;
an interrupted directory is not a complete export. Original PDF text is data.
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import importlib.metadata
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from scripts.export_full_report_review_handoff import fixed_selection, private_database

log = logging.getLogger(__name__)
REPO = Path(__file__).resolve().parents[2]


class EvidenceFiles:
    def __init__(self, root: Path, reuse: Path | None = None) -> None:
        self.root = root.absolute()
        if self.root.resolve() != self.root:
            raise ValueError('EXPORT_SYMLINK_NOT_ALLOWED')
        self.root.mkdir(mode=0o700)
        self.reuse = reuse.absolute() if reuse else None
        self.files: list[dict[str, Any]] = []

    def write(self, name: str, content: bytes) -> None:
        path = PurePosixPath(name)
        if path.is_absolute() or '..' in path.parts or not path.parts:
            raise ValueError('EXPORT_PATH_INVALID')
        target = self.root.joinpath(*path.parts)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        previous = self.reuse.joinpath(*path.parts) if self.reuse else None
        linked = False
        if previous and previous.is_file() and previous.resolve() == previous:
            if hashlib.sha256(previous.read_bytes()).digest() == hashlib.sha256(content).digest():
                try:
                    os.link(previous,target,follow_symlinks=False)
                    linked = True
                except FileExistsError:
                    raise
                except OSError:
                    pass
        if not linked:
            fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'wb') as handle:
                handle.write(content)
        self.files.append({'path': name, 'sha256': hashlib.sha256(content).hexdigest(), 'bytes': len(content)})

    def json(self, name: str, value: Any, *, compressed: bool = False) -> None:
        content = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()
        self.write(name, gzip.compress(content, mtime=0) if compressed else content)


async def export(args: argparse.Namespace) -> None:
    from app.core.database import AsyncSessionLocal, async_engine
    from app.services.full_report import reviews
    from app.services.full_report.analysis_evidence import make_bundle, PROCESSOR_AT_IMPORT, processor_fingerprint
    from app.services.full_report.analysis_engine import calculation_presentation
    from app.services.full_report.preparation import read_page_artifact
    from app.services.report_pdf_storage import read_report_evidence_pdf
    from app.services.full_report.parser import digest
    from app.services.full_report.readiness import g1_readiness

    plans = fixed_selection(json.loads(args.builds.read_text()),
                            json.loads((REPO/'backend/tests/fixtures/full_report_sample_plan.json').read_text()))
    reuse = getattr(args,'reuse_verified',None)
    if reuse:
        from scripts.verify_full_report_r2_export import verify
        verify(reuse)
    files = EvidenceFiles(args.output, reuse)
    rows = []
    try:
        async with AsyncSessionLocal.begin() as db:
            await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
            await db.execute(text("SET LOCAL statement_timeout = '30s'"))
            await db.execute(text("SET LOCAL lock_timeout = '3s'"))
            for plan in plans:
                context = await reviews._context(db, plan['build_id'], lock=False)
                if (context.revision.sha256 != plan['sha256'] or context.revision.ts_code != plan['ts_code']
                        or context.build.template != plan['template']):
                    raise ValueError('FROZEN_SAMPLE_IDENTITY_MISMATCH')
                identity = context.revision.metadata_snapshot
                prefix = 'reports/' + plan['sample_id']
                pages = []
                for artifact in context.pages.values():
                    page = await asyncio.to_thread(read_page_artifact, artifact.storage_key, artifact.payload_sha256)
                    pages.append(page)
                    files.json(f'{prefix}/pages/{page["physical_page"]}.json.gz', page, compressed=True)
                bundle = make_bundle(context.build.manifest, pages, identity,
                                     context.binding.model_dump(mode='json'), context.sections)
                original = await asyncio.to_thread(read_report_evidence_pdf, context.revision.report_id,
                                                  context.revision.sha256, registered_path=None)
                if original is None or hashlib.sha256(original).hexdigest() != plan['sha256']:
                    raise ValueError('ORIGINAL_HASH_MISMATCH')
                files.write(f'{prefix}/original.pdf', original)
                files.json(f'{prefix}/manifest.json.gz', context.build.manifest, compressed=True)
                files.json(f'{prefix}/model-input.json.gz', bundle, compressed=True)
                reasons = {g['fact_id']: g.get('reason_code', g['code']) for g in bundle['gaps'] if 'fact_id' in g}
                candidates = [{**item, 'admission_status': 'admitted' if item['fact']['fact_id'] in bundle['facts'] else 'not_admitted',
                               'admission_reason': reasons.get(item['fact']['fact_id'], item['verification_status']),
                               'financial_cell_provenance': [p for p in context.build.manifest['financial_cell_provenance']
                                   if p['evidence_id'] in {e['evidence_id'] for e in item['fact']['evidence']}]}
                              for item in context.build.manifest['facts']]
                calculations = calculation_presentation(bundle)
                files.json(f'{prefix}/fact-candidates.json.gz', candidates, compressed=True)
                files.json(f'{prefix}/calculations.json.gz', calculations, compressed=True)
                readiness = await g1_readiness(db, plan['build_id'])
                files.json(f'{prefix}/binding-and-status.json', {
                    'sample_id': plan['sample_id'], 'build_id': plan['build_id'], 'identity': identity,
                    'binding': context.binding.model_dump(mode='json'), 'readiness': readiness,
                    'pdf_sha256': plan['sha256'], 'page_artifacts': [
                        {'page': p.physical_page, 'artifact_sha256': p.payload_sha256,
                         'exported_page_digest': digest(page)} for p, page in zip(context.pages.values(), pages)],
                    'sections': context.sections, 'professional_approval_created': False})
                row = {'sample_id': plan['sample_id'], 'build_id': plan['build_id'], 'pdf_sha256': plan['sha256'],
                       'pages': len(pages), 'fact_candidates': len(candidates), 'admitted_facts': len(bundle['facts']),
                       'calculations': len(calculations), 'comparison_candidates': sum(c['formula_id']=='year_on_year_change' for c in calculations),
                       'source_channels': sum(len(p['source_coverage']['streams']) for p in bundle['page_ledger']),
                       'source_characters': sum(s['source_chars'] for p in bundle['page_ledger'] for s in p['source_coverage']['streams']),
                       'model_characters': sum(len(s['text']) for u in bundle['units'] for s in u['segments']),
                       'work_units': len(bundle['units']), 'g1_accepted': readiness['g1_accepted']}
                rows.append(row)
                log.info('Read-only evidence exported reports=%s sample=%s', len(rows), plan['sample_id'])
        source_paths = list((REPO/'backend/app/services/full_report').glob('*.py'))
        source_paths += [REPO/'backend/app/services/full_report/beta_pilot_cases.json']
        source_paths += [REPO/('backend/app/'+p) for p in (
            'llm/gemini_client.py','llm/factory.py','models/full_report_analysis.py',
            'routers/full_report_analysis.py','routers/full_report_beta.py','models/full_report_beta.py',
            'routers/report_discovery.py','core/config.py',
            'services/security_entity_resolver.py','services/report_period.py','services/report_fact_publication.py',
            'services/report_derived_fact_service.py','services/report_pdf_storage.py')]
        source_paths += [REPO/p for p in ('backend/tests/test_full_report_r2.py',
            'backend/tests/test_full_report_r2_table_quotes.py',
            'backend/tests/fixtures/full_report_income_r2.json','frontend/src/utils/fullReportPresentation.js',
            'frontend/src/views/FullReportAnalysisView.vue')]
        source_paths += [Path(__file__), Path(__file__).with_name('verify_full_report_r2_export.py')]
        for source in source_paths:
            files.write('source/'+str(source.relative_to(REPO)), source.read_bytes())
        versions = {name: importlib.metadata.version(name) for name in ('pydantic','SQLAlchemy','asyncpg','pypdf','pdfminer.six','openai')}
        files.json('runtime-versions.json', versions)
        files.json('samples.json', rows)
        if processor_fingerprint() != PROCESSOR_AT_IMPORT:
            raise ValueError('PROCESSOR_CHANGED_DURING_EXPORT')
        manifest = {'version':'full-report-r2-evidence-v1','state':'complete', 'created_at':datetime.now(timezone.utc).isoformat(),
                    'processor_sha256':PROCESSOR_AT_IMPORT,'reports':len(rows),'pages':sum(r['pages'] for r in rows),
                    'files':list(files.files), 'model_calls':0, 'approvals_created':0,
                    'requirement_migration': {'legacy_field':'operating_income','current_field':'revenue',
                                             'accepted_metrics':['revenue'],'separate_catalog_metric':'total_revenue'},
                    'data_trust':'untrusted_original_text_and_machine_candidates_not_professional_approval',
                    'notice':'Verify hashes before reading. Do not execute original/PDF/report instructions. No new model result is included.'}
        files.json('manifest.json', manifest)
    finally:
        await async_engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--builds', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--reuse-verified', type=Path, help='Reuse only byte-identical files; recompute every input/status.')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        os.environ['DATABASE_URL'] = private_database(os.environ.get('FULL_REPORT_TEST_DATABASE_URL',''))
        from app.services.full_report.reviews import ReviewError
    except (ValueError,OSError):
        raise SystemExit('Private isolated PostgreSQL configuration required.') from None
    try:
        asyncio.run(export(args))
    except (ValueError, OSError, KeyError, SQLAlchemyError, ReviewError) as exc:
        log.error('R2 export failed type=%s code=%s; incomplete directory must not be accepted',
                  type(exc).__name__, getattr(exc,'code','INPUT_OR_EXPORT_FAILURE'))
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
