"""Original R2 counterexamples, with explicit component/integration boundaries."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path

import pytest

from app.services.full_report.analysis_contracts import DraftClaim
from app.services.full_report.analysis_evidence import make_bundle, _raw_cells_match, freeze_bundle
from app.services.full_report.analysis_validation import validate_claim
from app.services.full_report.content_readiness import content_assessment
from app.services.full_report.source_coverage import page_sources, verify_source_coverage
from app.services.full_report.preparation import prepare_report_evidence
from scripts.export_full_report_r2_evidence import EvidenceFiles
from scripts.verify_full_report_r2_export import verify
from tests.test_full_report_analysis import bundle_fixture, origin_for
from tests.test_full_report_content import bundle, claim, topic
from tests.test_full_report_reviews import review_env  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401

_INCOME_CASES = json.loads((Path(__file__).parent / 'fixtures/full_report_income_r2.json').read_text())['cases']


@pytest.mark.parametrize("native,positioned", [
    ("经营资料。额外担保风险。", "经营资料。"), ("原生材料", "定位材料"),
    ("甲乙", "乙甲"), ("甲 乙", "甲乙"), ("原生", ""), ("", "定位"), ("", ""),
])
def test_I01_S03_source_denominator_covers_both_decoders(native, positioned):
    page = {"physical_page": 1, "quality_status": "native_text", "text": native,
            "blocks": [{"block_id": "p1-b1", "text": positioned}] if positioned else []}
    b = make_bundle({"facts": [], "requirements": {}, "template": "non_financial"}, [page], {}, {}, [])
    assert verify_source_coverage(b, [page])
    ledger = b["page_ledger"][0]["source_coverage"]
    assert [s["source_chars"] for s in ledger["streams"]] == [len(native), len(positioned)]
    if "担保" in native:
        assert any("担保" in s["text"] for u in b["units"] for s in u["segments"])
    damaged = deepcopy(b)
    if damaged["units"]:
        damaged["units"][0]["segments"].pop()
        assert not verify_source_coverage(damaged, [page])


def test_I01_redaction_and_block_ranges_are_accounted_without_copying_contacts():
    text = "联系 test@example.com。经营风险仍需核对。"
    page = {"physical_page": 1, "text": text, "blocks": [{"block_id": "b", "text": text}]}
    spans, ledger = page_sources(page, 3500)
    assert len(spans) == 1 and "test@example.com" not in spans[0]["text"]
    assert ledger["streams"][1]["projection"] == "native"
    assert ledger["streams"][0]["transformations"][0]["kind"] == "email"
    assert ledger["positioned_blocks"][0]["block_id"] == "b"


def test_I01_failed_page_remains_quality_gap_even_if_extracted_streams_are_preserved():
    page = {'physical_page':1,'quality_status':'parse_failed','text':'原生残留片段','blocks':[]}
    b = make_bundle({'facts':[],'requirements':{},'template':'non_financial'},[page],{}, {},[])
    assert verify_source_coverage(b,[page])
    assert any(g['code']=='PAGE_QUALITY_REVIEW_REQUIRED' for g in b['gaps'])
    assert any(g['reason_code']=='SOURCE_PAGE_QUALITY_UNRESOLVED' for g in content_assessment(b,[],{'groups':{}})['content_gaps'])


def test_I02_X21_authentic_no_dividend_plan_does_not_require_paid_words():
    text = "公司计划半年度不派发现金红利，不送红股，不以公积金转增股本。"
    c = claim("plan", text + "利润分配计划不能等同于当期所有历史现金支付。", quote=text)
    result = content_assessment(bundle(), [{"module": "M07", "claims": [c]}], {"groups": {}})
    assert topic(result, "M07.dividends")["status"] == "supported"
    assert topic(result, "M07.dividend_payments")["status"] == "evidence_gap"


@pytest.mark.parametrize('page_number',[2,34])
def test_I02_real_gree_no_dividend_plan_pages(page_number):
    from pypdf import PdfReader
    path=Path(os.environ.get('FULL_REPORT_GOLDEN_DIR','/nonexistent'))/'000651.SZ-2025-semi_annual.pdf'
    if not path.is_file():pytest.skip('Opt-in fixed original required')
    source=PdfReader(path).pages[page_number-1].extract_text(extraction_mode='layout')
    import re
    match=re.search(r'公司计划(?:半年度)?不派发现金红利，不送红股，不以公积金转增股本。',source)
    assert match
    c=claim('actual-plan',match[0]+'该计划不能推断当期实际现金支付。',quote=match[0])
    r=content_assessment(bundle(),[{'module':'M07','claims':[c]}],{'groups':{}})
    assert topic(r,'M07.dividends')['status']=='supported'
    assert topic(r,'M07.dividend_payments')['status']=='evidence_gap'


def test_I02_current_payment_for_prior_year_plan_is_separate_from_current_plan():
    quote='本期已支付上年度现金股利，履行此前利润分配方案。'
    c=claim('paid',quote+'该支付影响本期现金，但不能证明本期新分红计划。',quote=quote)
    r=content_assessment(bundle(),[{'module':'M07','claims':[c]}],{'groups':{}})
    assert topic(r,'M07.dividend_payments')['status']=='supported'
    assert topic(r,'M07.dividends')['status']=='evidence_gap'


def test_I02_X22_unaudited_quarter_is_valid_not_a_missing_annual_audit():
    c=claim('unaudited','公司第一季度报告未经审计，不能将季度披露认定为缺少法定年度审计意见。',quote='公司第一季度报告未经审计。')
    assert topic(content_assessment(bundle(),[{'module':'M09','claims':[c]}],{'groups':{}}),'M09.audit')['status']=='supported'
    result,errors=validate_text(c['text'],c['evidence'][0]['quote'])
    assert result is not None and not errors


def validate_text(text, quote):
    b = bundle()
    b['identity']['report_year'] = 2025
    b['units'] = [{'segments': [{'ref': 'original', 'text': quote, 'page': 1, 'block_id': 'b'}]}]
    d = DraftClaim(kind='reported', text=text, reasoning='原文明确说明该事项。', limitations='仍应核对原件范围。',
                   citations=[{'ref': 'original', 'quote': quote}])
    return validate_claim(d, b)


@pytest.mark.parametrize("text,quote", [
    ("本报告未披露担保事项。", "本报告未披露研发费用细分。"),
    ("本报告没有披露担保事项。", "本报告未披露研发费用细分。"),
    ("本报告未披露研发费用细分。", "上年度本报告未披露研发费用细分。"),
    ("本报告未披露研发费用细分。", "2024年本报告未披露研发费用细分。"),
])
def test_I03_S02_unrelated_or_prior_absence_never_supports_current_item(text, quote):
    result, errors = validate_text(text, quote)
    assert result is None and "UNVERIFIED_DISCLOSURE_ABSENCE_ASSERTION" in errors


def test_I03_positive_explicit_same_item_statement_is_not_blanket_unknown():
    text = "本报告未披露研发费用细分。"
    result, errors = validate_text(text, text)
    assert result is not None and not errors


def test_I03_negative_event_needs_its_own_item_evidence():
    result, errors=validate_text('本报告期不存在担保事项。','本报告未披露研发费用细分。')
    assert result is None and 'UNVERIFIED_NEGATIVE_ITEM_ASSERTION' in errors
    result, errors = validate_text("本报告期不存在对外担保。", "本报告期不存在对外担保。")
    assert result is not None and not errors


@pytest.mark.parametrize('text',['本期未支付任何现金股利。','本期已支付现金股利。','本期已支付现金股利不能忽略风险。'])
def test_I02_plan_does_not_prove_no_historical_cash_payment(text):
    result, errors = validate_text(text, "公司计划不派发现金红利。")
    assert result is None and "DIVIDEND_PLAN_DOES_NOT_PROVE_PAYMENT" in errors


def test_I02_explicit_no_payment_cannot_support_positive_payment_assertion():
    result,errors=validate_text('本期已支付现金股利。','本期未支付现金股利。')
    assert result is None and 'DIVIDEND_PLAN_DOES_NOT_PROVE_PAYMENT' in errors


@pytest.mark.parametrize('verb',['未支付','没有支付'])
def test_I02_explicit_actual_no_payment_is_preserved_as_literal_fact(verb):
    text='本期'+verb+'现金股利。'
    result,errors=validate_text(text,text)
    assert result is not None and not errors


def test_I04_S01_joint_metadata_swap_rejected_against_actual_page_not_self_consistency():
    b, fid = bundle_fixture()
    fact = b['facts'][fid]
    origin = deepcopy(origin_for(b, fid))
    origin['header']['column_path'].reverse()
    # The old leaf still proves only scalar consistency, not source authenticity.
    from app.services.report_fact_publication import ReportFact
    assert _raw_cells_match(ReportFact.model_validate(fact), {origin['evidence_id']: origin})
    text = b['units'][0]['segments'][0]['text']
    page = {'physical_page':1,'quality_status':'native_text','text':text,'blocks':[{'block_id':'p1-b1','text':text}]}
    new = make_bundle({'template':'non_financial','requirements':{},'financial_cell_provenance':[origin],
                       'facts':[{'verification_status':'verified','fact':fact}]}, [page], b['identity'], b['binding'], [])
    assert not new['facts'] and new['gaps'][0]['reason_code'] == 'ORIGINAL_PAGE_CELL_BINDING_MISMATCH'


@pytest.mark.asyncio
async def test_I04_real_pdf_preparation_archive_and_admission_recheck(review_env, monkeypatch):
    from app.services.full_report import preparation
    from app.models.report_document import ReportDocument
    e = review_env
    good = await prepare_report_evidence(901, '600036.SH', as_of=datetime.now(timezone.utc), template='bank', sessions=e.sessions)
    async with e.sessions.begin() as db:
        intact = await freeze_bundle(db, good['build_id'])
        original = await db.get(ReportDocument, 901)
        db.add(ReportDocument(id=902,ts_code=original.ts_code,report_year=original.report_year,
            report_type=original.report_type,period_end=original.period_end,title=original.title,
            disclosure_date=original.disclosure_date,pdf_url=original.pdf_url,
            local_path=original.local_path,file_sha256=original.file_sha256))
    assert intact['facts']
    original_inventory = preparation._financial_inventory
    def poisoned(*args, **kwargs):
        records, conflicts, origins = original_inventory(*args, **kwargs)
        assert origins
        origins[0]['header']['column_path'] = list(reversed(origins[0]['header']['column_path']))
        return records, conflicts, origins
    monkeypatch.setattr(preparation, '_financial_inventory', poisoned)
    bad = await prepare_report_evidence(902, '600036.SH', as_of=datetime.now(timezone.utc), template='bank', sessions=e.sessions)
    async with e.sessions.begin() as db:
        guarded = await freeze_bundle(db, bad['build_id'])
    assert any(g.get('reason_code') == 'ORIGINAL_PAGE_CELL_BINDING_MISMATCH' for g in guarded['gaps'])
    assert guarded['facts']  # Keep legitimate cells rather than rejecting the entire original.


@pytest.mark.parametrize('case', _INCOME_CASES, ids=[r['sample_id'] for r in _INCOME_CASES])
def test_F01_all_12_original_income_rows_remain_distinct(case):
    from pypdf import PdfReader
    from app.services.full_report.financial_cells import statement_cells
    from app.services.verified_report_revision import VerifiedReportRevision
    root = Path(os.environ.get('FULL_REPORT_GOLDEN_DIR', '/nonexistent'))
    path = root / (case['sample_id'] + '.pdf')
    if not path.is_file():
        pytest.skip('Opt-in fixed official originals required')
    assert hashlib.sha256(path.read_bytes()).hexdigest() == case['sha256']
    plan = next(p for p in json.loads((Path(__file__).parent / 'fixtures/full_report_sample_plan.json').read_text())['samples']
                if p['sample_id'] == case['sample_id'])
    kind = plan['report_type']; month = {'annual':12,'semi_annual':6,'q1':3,'q3':9}[kind]
    end = f"{plan['report_year']}-{month:02}-{30 if month in {6,9} else 31}"
    reader = PdfReader(path)
    numbers = sorted({n for p in case['physical_pages'] for n in range(max(1,p-2),p+1)})
    revision = VerifiedReportRevision(1,plan['ts_code'],case['sha256'],plan['source_url'],
        tuple((n,reader.pages[n-1].extract_text(extraction_mode='layout') or '') for n in numbers))
    facts, origins = statement_cells({'report_year':plan['report_year'],'report_type':kind,'period_end':end},revision)
    current = [f for f in facts if f.metric=='revenue' and str(f.period_end)==end and f.scope=='consolidated']
    if not current:
        # Some originals have a defective PDF character map. Exercise the real
        # native/layout recovery pipeline, not a transcription of reference values.
        from app.services.full_report.parser import extract_full_report
        from app.services.full_report.preparation import _financial_inventory
        from app.services.report_fact_publication import ReportFact
        parsed = extract_full_report(path.read_bytes())
        revision = VerifiedReportRevision(1,plan['ts_code'],case['sha256'],plan['source_url'],
            tuple((p['physical_page'],p['text']) for p in parsed['pages'] if p['quality_status']=='native_text'))
        records, _, origins = _financial_inventory({'report_year':plan['report_year'],'report_type':kind,'period_end':end},
                                                   revision,datetime.now(timezone.utc),pages=parsed['pages'])
        facts = [ReportFact.model_validate(r['fact']) for r in records if r['verification_status']=='verified']
        current = [f for f in facts if f.metric=='revenue' and str(f.period_end)==end and f.scope=='consolidated']
    assert current and {f.value for f in current} == {Decimal(case['expected_revenue_CNY'])}
    for f in current:
        origin = next(o for o in origins if o['evidence_id']==f.evidence[0].evidence_id)
        assert '营业总收入' not in origin['raw_label']
    if case['sample_id']=='000333.SZ-2025-semi_annual':
        totals = [f for f in facts if f.metric=='total_revenue' and str(f.period_end)==end]
        assert {f.value for f in totals} == {Decimal('252331494000')}
        assert all(f.value != current[0].value for f in totals)


def test_F01_equal_values_and_total_only_never_fill_operating_revenue():
    from app.services.full_report.preparation import key_field_coverage
    b = bundle()
    only_total = {'fact':{**b['facts']['rev'],'metric':'total_revenue'},'verification_status':'verified'}
    coverage = key_field_coverage({'period_end':'2025-12-31','report_year':2025},[only_total])
    row = next(r for r in coverage['items'] if r['field']=='revenue')
    assert row['accepted_metrics']==['revenue'] and row['status']=='review_required'
    b['facts']['rev']['metric'] = 'total_revenue'; b['facts']['old']['metric'] = 'total_revenue'
    c = claim('income','营业收入变化影响经营',['rev','old'])
    r = content_assessment(b,[{'module':'M02','claims':[c]}],{'groups':{}})
    assert topic(r,'M02.revenue')['status']=='evidence_gap'


def test_R2_export_is_exclusive_and_has_no_path_escape(tmp_path):
    output = tmp_path/'export'
    files = EvidenceFiles(output)
    with pytest.raises(ValueError): files.write('../outside',b'bad')
    files.write('readme.txt',b'original evidence data')
    with pytest.raises(FileExistsError): files.write('readme.txt',b'replacement')
    assert (output/'readme.txt').read_bytes()==b'original evidence data'


def test_R2_reuse_only_identical_bytes_never_imports_old_status(tmp_path):
    old=EvidenceFiles(tmp_path/'old'); old.write('original.pdf',b'fixed original'); old.write('status.json',b'old')
    new=EvidenceFiles(tmp_path/'new',old.root)
    new.write('original.pdf',b'fixed original'); new.write('status.json',b'fresh')
    assert (new.root/'original.pdf').stat().st_ino==(old.root/'original.pdf').stat().st_ino
    assert (old.root/'status.json').read_bytes()==b'old' and (new.root/'status.json').read_bytes()==b'fresh'


def test_R2_verifier_rejects_changed_and_unsafe_files(tmp_path):
    files = EvidenceFiles(tmp_path/'packet')
    files.json('samples.json',[])
    manifest = {'version':'full-report-r2-evidence-v1','state':'complete','files':list(files.files),
                'reports':0,'pages':0,'processor_sha256':'synthetic-test'}
    files.json('manifest.json',manifest)
    assert verify(files.root)['hashes_verified']
    (files.root/'samples.json').write_text('["changed"]')
    with pytest.raises(ValueError,match='HASH_MISMATCH|RESOURCE_LIMIT'):
        verify(files.root)
    manifest['files'][0]['path']='../outside'
    (files.root/'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError,match='UNSAFE_OR_DUPLICATE'):
        verify(files.root)
