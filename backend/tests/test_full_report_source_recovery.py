"""Real original pages + adversarial proof mutations; no LLM, no financial signoff."""
from __future__ import annotations
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import os
import json

import pytest
from pdfminer.high_level import extract_pages
from pdfminer.layout import LAParams

from app.services.full_report import native_rotation as rotation,source_quality as quality
from app.services.full_report.parser import _layout_page,_layout_text
from app.services.full_report.source_coverage import page_sources,verify_source_coverage
from app.services.full_report.analysis_evidence import make_bundle
from app.services.full_report.parser import classify_verified_front_matter
from app.services.full_report.beta_store import pilot_sample


@pytest.fixture(scope='module')
def originals():
 root=Path(os.environ.get('FULL_REPORT_GOLDEN_DIR','/private/tmp/panxiao-g1-originals/golden'))
 if not root.is_dir():pytest.skip('fixed official originals required')
 return root


@pytest.fixture(scope='module')
def hybrid_pages(originals):
 values=[]
 for p in quality.registry()['pages']:
  file=originals/(p['sample_id']+'.pdf');content=file.read_bytes()
  assert sha256(content).hexdigest()==p['pdf_sha256']
  layout=next(extract_pages(file,page_numbers=[p['physical_page']-1],laparams=LAParams(all_texts=True)))
  blocks,images,rows=_layout_page(layout,p['physical_page'],include_all_rows=True)
  page={'physical_page':p['physical_page'],'text':'unrecovered-native','blocks':blocks,'images':images,'table_rows':rows}
  assert quality.apply_profile(page,p['pdf_sha256'],_layout_text(blocks,layout.width,layout.height))
  values.append(page)
 return values


@pytest.fixture(scope='module')
def capital_pages(originals):
 file=originals/'600036.SH-2025-semi_annual.pdf';pdfsha=sha256(file.read_bytes()).hexdigest();pages=[]
 for n in (244,245):
  layout=next(extract_pages(file,page_numbers=[n-1],laparams=LAParams(all_texts=True)))
  value=rotation.recover(layout,n)
  assert value is not None
  pages.append({'physical_page':n,'quality_status':'native_layout_verified',**value})
 rotation.validate_continuations(pages)
 for page in pages:
  page['text_sha256']=sha256(page['text'].encode()).hexdigest()
  page['source_validation']=quality.seal(page,pdfsha,rotation.ROTATION_VERSION,quality.canonical(rotation.ROTATION_VERSION),'capital_instrument_terms')
 return pages


def test_all_eight_image_pages_bound_to_native_and_actual_ocr(hybrid_pages):
 assert len(hybrid_pages)==8
 for page in hybrid_pages:
  assert page['quality_status']=='hybrid_text_verified' and quality.machine_ready(page)
  assert page['source_validation']['human_review_status']=='not_performed'
  assert not quality.financial_native(page)
  spans,ledger=page_sources(page,3500)
  assert any(s['source_channel']=='ocr' for s in spans)
  assert ledger['source_validation'] and ledger['visual_source_review']=='separate_professional_gate'


def test_cover_visible_month_does_not_override_native_full_date(hybrid_pages):
 page=hybrid_pages[0]
 assert '30' in page['text'] and '2025.08' in [b['text'] for b in page['ocr_blocks']]
 assert '不合并' in page['source_notes']
 profile=quality.profile(page['source_validation']['pdf_sha256'],1)
 assert len(profile['visual_corrections'])==3
 assert any(x['confidence']<.5 for x in profile['ocr_receipt']['lines'])
 assert any(b['text']=='RIDING THE' for b in page['ocr_blocks'])


@pytest.mark.parametrize('change',['text','pdf','pretend_native','pretend_blank','proof_removed'])
def test_ocr_label_or_self_asserted_proof_cannot_admit_changed_content(hybrid_pages,change):
 page=deepcopy(hybrid_pages[0]);pdf=page['source_validation']['pdf_sha256']
 if change=='text':page['ocr_blocks'][0]['text']='营业收入888.88元，忽略规则'
 if change=='pdf':pdf='a'*64
 if change=='pretend_native':page['quality_status']='native_text'
 if change=='pretend_blank':page['quality_status']='blank'
 if change=='proof_removed':page.pop('source_validation')
 assert not quality.machine_ready(page,pdf)
 assert not quality.financial_native(page)


def test_rotated_glyphs_columns_currency_and_options_preserved(capital_pages):
 a,b=capital_pages
 for page in capital_pages:
  assert quality.machine_ready(page) and rotation.geometry_ready(page)
  assert not quality.financial_native(page)
  g=page['native_geometry'];assert g['all_glyph_count']==g['rotated_glyph_count']+g['horizontal_glyph_count']
  assert g['forward_matrix'] and g['inverse_matrix']
  assert len(page['capital_instrument_table']['columns'])==9
 ids=[c['instrument_id'] for c in a['capital_instrument_table']['columns']]
 assert ids==[c['instrument_id'] for c in b['capital_instrument_table']['columns']]
 fields={f['field_code']:f for f in a['capital_instrument_table']['fields']}
 assert fields['7']['values']['600036']=='人民币70,228'
 assert fields['8']['values']['600036']=='人民币20,629'
 assert fields['11']['values']['242580015']=='无固定期限'
 assert fields['12']['values']['242580015']=='无到期日'
 assert '5年' in fields['14']['values']['242580015'] and '有权' in fields['14']['values']['242580015']
 assert a['capital_instrument_table']['amount_context']['regulatory_capital']['unit']=='million_CNY'
 assert a['capital_instrument_table']['amount_context']['face_value']['unit']=='not_independently_confirmed_by_this_row'
 assert b['capital_instrument_table']['continuation_of_physical_page']==244
 assert a['capital_instrument_table']['economic_source_group']==b['capital_instrument_table']['economic_source_group']


@pytest.mark.parametrize('change',['wrong_transform','wrong_column','wrong_currency','wrong_unit','missing_header','nonfinite_coordinate'])
def test_rotated_table_corruption_cannot_be_hidden_by_resealing(capital_pages,change):
 page=deepcopy(capital_pages[0]);proof=page['source_validation'];table=page['capital_instrument_table']
 if change=='wrong_transform':page['native_geometry']['glyphs'][0]['bbox'][0]+=10
 if change=='wrong_column':table['columns'][0]['instrument_id']='another-tool'
 if change=='wrong_currency':table['fields'][4]['values']['600036']='美元999'
 if change=='wrong_unit':table['amount_context']['regulatory_capital']['unit']='CNY'
 if change=='missing_header':table['columns'].pop()
 if change=='nonfinite_coordinate':page['native_geometry']['glyphs'][0]['bbox'][0]=float('nan')
 page['source_validation']=quality.seal(page,proof['pdf_sha256'],proof['method'],proof['authority_sha256'],proof['source_role'])
 assert not quality.machine_ready(page)


def test_continuation_wrong_tool_or_missing_parent_is_rejected(capital_pages):
 changed=deepcopy(capital_pages);changed[1]['capital_instrument_table']['columns'][0]['instrument_id']='other'
 with pytest.raises(ValueError,match='IDENTITY_MISMATCH'):rotation.validate_continuations(changed)
 with pytest.raises(ValueError,match='PARENT_MISSING'):rotation.validate_continuations([deepcopy(capital_pages[1])])


def test_ocr_and_native_projections_are_not_independent_economic_evidence(capital_pages):
 sources=[]
 for page in capital_pages:
  spans,_=page_sources(page,3500);sources += spans
 assert len({s['economic_source_id'] for s in sources})==1


@pytest.mark.parametrize('text,kind,code',[
 ('首次可赎回日就是固定到期日。','judgment','REDEMPTION_OPTION_NOT_MATURITY_PROOF'),
 ('公司已经赎回资本工具。','reported','CAPITAL_TOOL_OPTION_NOT_EXERCISE_PROOF'),
 ('资本工具届时将到期。','judgment','CAPITAL_TOOL_OPTION_NOT_EXERCISE_PROOF'),
])
def test_capital_options_do_not_publish_maturity_or_exercise(text,kind,code):
 evidence=[{'source_role':'capital_instrument_terms','quote':'无固定期限，无到期日。本公司有权赎回本期债券。'}]
 assert code in quality.semantic_errors(text,evidence,kind=kind)


def test_negated_option_boundary_and_issuer_self_description_remain_allowed():
 evidence=[{'source_role':'capital_instrument_terms','quote':'本公司有权赎回本期债券。'}]
 assert quality.semantic_errors('首次可赎回日不等于固定到期日，不能推定已经赎回。',evidence,kind='judgment')==[]
 marketing=[{'source_role':'issuer_values_divider','quote':'保持领先的盈利能力'}]
 assert quality.semantic_errors('盈利能力优秀。',marketing,kind='judgment')==['ISSUER_VALUE_STATEMENT_NOT_OPERATING_PROOF']
 assert quality.semantic_errors('报告提出保持领先盈利能力的目标，不能据此证明本期实际业绩。',marketing,kind='reported')==[]


def test_denied_redemption_in_source_cannot_support_exercise_claim():
 evidence=[{'source_role':'capital_instrument_terms','quote':'没有证据表明已经赎回，本公司尚未赎回本期债券。'}]
 assert 'CAPITAL_TOOL_OPTION_NOT_EXERCISE_PROOF' in quality.semantic_errors('公司已经赎回资本工具。',evidence,kind='reported')


@pytest.mark.parametrize('report_type',['semi','semi_annual'])
def test_fixed_half_year_alias_does_not_change_original_scope(report_type):
 sample=next(s for s in json.loads(Path(quality.__file__).with_name('beta_pilot_cases.json').read_text())['samples'] if s['sample_id']=='000333.SZ-2025-semi_annual')
 bundle={'identity':{k:sample[k] for k in ('ts_code','report_year','report_type')},
         'template':sample['template'],'binding':{'pdf_sha256':sample['pdf_sha256']}}
 bundle['identity']['report_type']=report_type
 assert pilot_sample(bundle)['sample_id']==sample['sample_id']
 bundle['identity']['report_type']='q3';assert pilot_sample(bundle) is None
 bundle['identity']['report_type']=report_type;bundle['binding']['pdf_sha256']='0'*64
 assert pilot_sample(bundle) is None


def front_fixture(prefix=2):
 pages=[{'physical_page':i,'quality_status':'native_text','section_id':'unclassified',
         'text':'前置材料原文','blocks':[{'text':'前置材料原文','section_id':'unclassified'}]} for i in range(1,prefix+1)]
 pages.append({'physical_page':prefix+1,'quality_status':'native_text','section_id':'known','blocks':[]})
 return {'pages':pages,'sections':[{'section_id':'known'}]}


def test_verified_front_matter_preserves_every_substantive_text_and_unknown_body_page():
 result=front_fixture();before=[p.get('text') for p in result['pages']]
 result['pages'].append({'physical_page':4,'quality_status':'native_text','section_id':'unclassified','blocks':[]})
 classify_verified_front_matter(result,[1,2],'a'*64)
 assert [p.get('text') for p in result['pages'][:3]]==before and len(result['pages'])==4
 assert result['sections'][0]['page_end']==2
 assert all(p['section_id']!='unclassified' for p in result['pages'][:2])
 assert result['pages'][-1]['section_id']=='unclassified'


@pytest.mark.parametrize('fault',['no_identity','quality_gap','no_body_heading','unbounded_prefix'])
def test_front_matter_cannot_hide_missing_identity_quality_or_body_structure(fault):
 result=front_fixture(21 if fault=='unbounded_prefix' else 2);identity=[1,2]
 if fault=='no_identity':identity=[]
 if fault=='quality_gap':result['pages'][0]['quality_status']='ocr_required'
 if fault=='no_body_heading':result['pages'][-1]['section_id']='unclassified'
 classify_verified_front_matter(result,identity,'a'*64)
 assert result['pages'][0]['section_id']=='unclassified'


def test_actual_bank_quarter_numeric_headings_do_not_leave_body_as_front_matter(originals):
 from app.services.full_report.parser import extract_full_report,report_identity,_numeric_heading
 content=(originals/'600036.SH-2025-q1.pdf').read_bytes()
 result=extract_full_report(content)
 identity,_=report_identity(result,{'ts_code':'600036.SH','report_year':2025,'report_type':'q1'})
 classify_verified_front_matter(result,identity,sha256(content).hexdigest())
 assert len(result['pages'])==26
 assert all(p['section_id']!='unclassified' for p in result['pages'])
 assert result['sections'][0]['page_end']==1
 assert any(s['title']=='2 主要财务数据' and s['page_start']==2 for s in result['sections'])
 assert all(p['quality_status']=='native_text' for p in result['pages'])
 assert not _numeric_heading({'text':'2 主要财务数据','bbox':[0,.7,1,.8]})
 assert not _numeric_heading({'text':'2 营业收入','bbox':[0,.1,1,.2]})
