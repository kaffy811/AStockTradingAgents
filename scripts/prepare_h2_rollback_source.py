"""Prepare stable 217f application code with exact h2 schema + generation denied.

Local source preparation only. Never deploy, downgrade, grant a role or call a
provider. The output requires its own fixed-image/readiness/application test.
"""
from __future__ import annotations
import argparse
import json
import logging
from pathlib import Path
import shutil
import subprocess

BASELINE='217f6382941bc084408860cfda6ffea08136108d'
log=logging.getLogger(__name__)


def prepare(baseline:Path,output:Path,workspace:Path) -> dict[str,str]:
    if output.exists():raise ValueError('OUTPUT_MUST_NOT_EXIST')
    head=subprocess.check_output(['git','-C',str(baseline),'rev-parse','HEAD'],text=True).strip()
    if head!=BASELINE or subprocess.check_output(['git','-C',str(baseline),'status','--porcelain','--untracked-files=no']):
        raise ValueError('EXACT_CLEAN_217F_BASELINE_REQUIRED')
    subprocess.run(['git','clone','--shared','--quiet',str(baseline),str(output)],check=True)
    subprocess.run(['git','-C',str(output),'checkout','-q','-b','codex/h2-compatible-rollback'],check=True)
    copied=['backend/app/core/full_analysis_h2_schema.py']
    for name in copied:
        (output/name).parent.mkdir(exist_ok=True,parents=True);shutil.copy2(workspace/name,output/name)
    ignore=output/'backend/.dockerignore'
    ignore.write_text(ignore.read_text()+'\n!scripts/run_full_report_worker.py\n')
    copied.append('backend/.dockerignore')
    p=output/'backend/app/core/release_readiness.py';source=p.read_text()
    anchor='''            if missing or not await connection.scalar(_INTEGRITY):
                return "REQUIRED_SCHEMA_MISSING"
'''
    assert source.count(anchor)==1
    source=source.replace(anchor,anchor+'''            from app.core.full_analysis_h2_schema import valid
            if expected == "h2c3d4e5f6g7" and not await valid(connection):
                return "H2_SCHEMA_CONTRACT_MISMATCH"
            if expected == "g1b2c3d4e5f6" and await connection.scalar(text("SELECT to_regclass('full_analysis_user_jobs')")) is not None:
                return "H2_SCHEMA_CONTRACT_MISMATCH"
''')
    readiness_anchor='''            if error := await schema_error(head):'''
    assert source.count(readiness_anchor)==1
    source=source.replace(readiness_anchor,'''            # Explicit known compatibility set; migration CLI remains exact.
            async with async_engine.connect() as connection:
                versions=(await connection.scalars(text("SELECT version_num FROM alembic_version"))).all()
            if len(versions)!=1 or versions[0] not in {"g1b2c3d4e5f6","h2c3d4e5f6g7"}:
                return head,"SCHEMA_VERSION_MISMATCH"
            head=versions[0]
            if error := await schema_error(head):''')
    p.write_text(source)
    patched=['backend/app/core/release_readiness.py']
    for name,functions in [('analysis_store',['create_run','create_followup','retry_run']),('analysis_model',['generate'])]:
        p=output/f'backend/app/services/full_report/{name}.py';source=p.read_text()
        import ast
        tree=ast.parse(source)
        nodes=[n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name in functions]
        if len(nodes)!=len(functions):raise ValueError('STABLE_SOURCE_FUNCTIONS_CHANGED')
        lines=source.splitlines(keepends=True)
        for node in sorted(nodes,key=lambda n:n.body[0].lineno,reverse=True):
            lines.insert(node.body[0].lineno-1,'    raise ReviewError("ANALYSIS_STABLE_H2_GENERATION_DISABLED",503)\n')
        p.write_text(''.join(lines));patched.append(str(p.relative_to(output)))
    p=output/'backend/app/services/full_report/analysis_store.py';source=p.read_text()
    import ast
    node=next(n for n in ast.parse(source).body if isinstance(n,ast.AsyncFunctionDef) and n.name=='claim_job')
    lines=source.splitlines(keepends=True);lines.insert(node.body[0].lineno-1,'    return None  # Stable rollback never claims paid full-report jobs.\n');p.write_text(''.join(lines))
    subprocess.run(['git','-C',str(output),'add','--',*copied,*patched],check=True)
    subprocess.run(['git','-C',str(output),'commit','-q','-m','fix: stable h2 schema compatibility with full-report generation disabled'],check=True)
    return {'source':str(output),'baseline':BASELINE,'commit':subprocess.check_output(['git','-C',str(output),'rev-parse','HEAD'],text=True).strip()}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--baseline',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--workspace',type=Path,required=True)
    args=parser.parse_args()
    try:print(json.dumps(prepare(args.baseline,args.output,args.workspace)))
    except Exception as exc:
        log.error('Stable source preparation failed type=%s',type(exc).__name__)
        raise SystemExit(1) from None
