"""Source-table quote controls, including the official CATL physical page 192."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest
from pypdf import PdfReader

from app.services.full_report.analysis_contracts import DraftClaim
from app.services.full_report.analysis_validation import validate_claim
from app.services.full_report.preparation import _financial_inventory, key_field_coverage
from app.services.verified_report_revision import VerifiedReportRevision
from datetime import datetime, timezone


def page_192():
    path=Path(os.environ.get('FULL_REPORT_GOLDEN_DIR','/nonexistent'))/'300750.SZ-2023-annual.pdf'
    if not path.is_file():pytest.skip('Opt-in fixed original required')
    sha=hashlib.sha256(path.read_bytes()).hexdigest()
    assert sha=='6081f0377617dddb82f900569d6458c278a7ab26697b34c87684188eac083471'
    source=PdfReader(path).pages[191].extract_text(extraction_mode='layout')
    row=next(line.strip() for line in source.splitlines() if line.strip().startswith('租赁付款额'))
    b={'binding':{'pdf_sha256':sha},'identity':{'report_year':2023,'period_end':'2023-12-31'},'facts':{},
       'units':[{'segments':[{'ref':'p192:native-text:0','page':192,'block_id':'native','offset':0,
                              'source_channel':'native','text':source}]}]}
    return b,row


def draft(ref,quote):
    return DraftClaim(kind='reported',text='租赁付款额在原表列有期末与期初对照。',reasoning='原表说明相关负债项目。',
        limitations='仍需核对条款与偿付约束。',citations=[{'ref':ref,'quote':quote}])


def test_F06_actual_page192_complete_row_keeps_original_header_unit_and_physical_page():
    b,row=page_192()
    result,errors=validate_claim(draft('p192:native-text:0',row),b)
    assert not errors
    context=result['evidence'][0]['table_context']
    assert context['physical_page']==192 and context['qualification'].endswith('not_admitted_financial_fact')
    assert '期末余额' in context['rows'][0]['header']['excerpt']
    assert '期初余额' in context['rows'][0]['header']['excerpt']
    assert '万元' in context['rows'][0]['unit_evidence']['excerpt']
    assert '43,268.85' in context['rows'][0]['raw_row'] and '83,416.44' in context['rows'][0]['raw_row']


def test_F06_actual_page192_partial_numeric_row_cannot_hide_which_column():
    b,row=page_192()
    quote=row[:row.index('43,268.85')+len('43,268.85')]
    result,errors=validate_claim(draft('p192:native-text:0',quote),b)
    assert result is None and 'TABLE_QUOTE_CONTEXT_OR_COMPLETE_ROW_MISSING' in errors


def test_F06_positioned_read_order_does_not_override_native_table_column_order():
    b,_=page_192()
    quote='租赁付款额 83,416.44 43,268.85'
    b['units'][0]['segments'].append({'ref':'positioned','page':192,'block_id':'positioned',
                                    'source_channel':'positioned','text':quote})
    result,errors=validate_claim(draft('positioned',quote),b)
    assert result is None and 'TABLE_QUOTE_SOURCE_ORDER_AMBIGUOUS' in errors


def test_F01_equal_source_amounts_keep_two_metrics_and_only_revenue_fills_requirement():
    text='合并利润表\n单位：人民币元\n项目  2025年度  2024年度\n营业总收入  100  80\n营业收入  100  80'
    context={'report_year':2025,'report_type':'annual','period_end':'2025-12-31'}
    revision=VerifiedReportRevision(1,'000333.SZ','a'*64,'https://static.cninfo.com.cn/report.pdf',((1,text),))
    records,conflicts,_=_financial_inventory(context,revision,datetime.now(timezone.utc))
    assert not conflicts and len(records)==4
    current=[r['fact'] for r in records if r['fact']['period_end']=='2025-12-31']
    assert {r['metric'] for r in current}=={'revenue','total_revenue'}
    assert len({r['fact_id'] for r in current})==2
    required=next(r for r in key_field_coverage(context,records)['items'] if r['field']=='revenue')
    assert required['fact_ids']==[r['fact_id'] for r in current if r['metric']=='revenue']
