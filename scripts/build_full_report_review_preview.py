"""Export an existing historical result into a local, read-only review artifact.

No app authentication changes, database access, or model calls. Only public-company
report content and explicitly selected provenance fields enter the export.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'HKNA/update_report/assets/full-report-analysis-v1/historical-v7-nine-chapters.json'
OUTPUT = ROOT / 'HKNA/update_report/assets/full-report-user-preview'
PDF = Path('/private/tmp/panxiao-g1-originals/golden/300750.SZ-2023-annual.pdf')


def claim_export(claim):
    return {k: claim.get(k) for k in ('claim_id', 'kind', 'text', 'reasoning', 'limitations', 'evidence')}


def build():
    source = json.loads(SOURCE.read_text())
    result = source['result']
    pdf_hash = hashlib.sha256(PDF.read_bytes()).hexdigest()
    if pdf_hash != source['identity']['sha256']:
        raise ValueError('Original PDF does not match the historical result')
    # Group equal-value calculations for readability, retaining every source
    # candidate. Equal values do not prove that source rows are equivalent.
    seen, calculations = {}, []
    for calculation in result['calculations']:
        semantic = {k: calculation.get(k) for k in ('formula_id', 'unit', 'scope', 'ts_code', 'period_start', 'period_end', 'value_decimal')}
        semantic['operands'] = [{k: op.get(k) for k in ('metric', 'value', 'unit', 'currency', 'scope', 'basis', 'period_start', 'period_end')} for op in calculation['operands']]
        key = json.dumps(semantic, sort_keys=True, ensure_ascii=False)
        if key not in seen:
            seen[key] = dict(calculation, source_candidates=[])
            calculations.append(seen[key])
        seen[key]['source_candidates'].append(calculation)
    data = {
        'title': source['identity']['title'],
        'issuer': source['identity']['issuer_name'], 'code': source['identity']['ts_code'],
        'period_end': source['identity']['period_end'], 'pages': source['total_pages'],
        'run_id': source['run_id'], 'result_sha256': source['result_sha256'],
        'pdf_sha256': pdf_hash, 'versions': source['versions'],
        'source_artifact_sha256': hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
        'historical': True, 'professional_review': 'pending', 'release_eligible': False,
        'chapters': [{
            'module': chapter['module'], 'claims': [claim_export(c) for c in chapter['claims']],
            'gaps': chapter['gaps'],
        } for chapter in result['chapters']],
        'synthesis': {k: claim_export(v) for k, v in result['synthesis']['groups'].items()},
        'calculations': calculations,
        'raw_calculation_count': len(result['calculations']),
    }
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / 'review-data.json').write_text(json.dumps(data, ensure_ascii=False, indent=2))
    shutil.copyfile(PDF, OUTPUT / 'original.pdf')
    # Script text is data, not executable HTML. Do not interpolate any model text
    # into markup: render it with textContent below, including quotes and gaps.
    embedded = json.dumps(data, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    page = TEMPLATE.replace('__DATA__', embedded)
    (OUTPUT / 'index.html').write_text(page)
    print(json.dumps({'output': str(OUTPUT), 'chapters': len(data['chapters']),
                      'synthesis_groups': len(data['synthesis']), 'pdf_sha256': pdf_hash,
                      'calculation_rows': len(calculations)}, ensure_ascii=False))


TEMPLATE = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer"><title>宁德时代年报 · 盘晓只读评审</title>
<style>
:root{--blue:#175cda;--ink:#17283f;--muted:#61728a;--line:#e1e8f0;--bg:#f5f7fb}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:28px}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.8 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}
a{color:var(--blue);text-decoration:none}a:hover{text-decoration:underline}a:focus-visible,summary:focus-visible,button:focus-visible{outline:3px solid #70b9ff;outline-offset:3px}
.shell{max-width:1240px;margin:auto;padding:0 32px}.top{background:white;border-bottom:1px solid var(--line)}.top .shell{display:flex;align-items:center;justify-content:space-between;min-height:76px;gap:12px}.brand{font-size:24px;font-weight:750;letter-spacing:2px}.brand i{display:inline-grid;place-items:center;background:var(--blue);color:white;width:34px;height:34px;border-radius:10px;font-style:normal;margin-right:12px;font-size:24px}.top-note{font-size:13px;color:var(--muted)}
.banner{background:#fff8e9;border-bottom:1px solid #f2e3bd;color:#765419;padding:12px 0;font-size:13px}.hero{padding:38px 0 28px}.eyebrow{font-size:12px;letter-spacing:1px;font-weight:650;color:var(--blue)}h1{font-size:34px;line-height:1.3;margin:10px 0 12px;letter-spacing:-1px}h2{font-size:22px;line-height:1.4;margin:0 0 12px}h3{font-size:17px;margin:0 0 10px}p{margin:8px 0}.sub,.muted{color:var(--muted)}.pill{font-size:12px;background:#edf4ff;color:#285fa8;padding:4px 10px;border-radius:20px;white-space:nowrap}.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-top:25px}.metric{padding:18px 22px;background:white;border:1px solid var(--line);border-radius:14px}.metric strong{display:block;font-size:25px;font-weight:650}.metric span{font-size:12px;color:var(--muted)}
.layout{display:grid;grid-template-columns:206px minmax(0,1fr);gap:28px;padding-bottom:40px}.sidebar{align-self:start;position:sticky;top:24px}.sidebar p{font-size:12px;color:var(--muted);padding:0 10px}.sidebar a{display:block;padding:8px 11px;color:#536680;border-radius:8px;font-size:13px}.sidebar a:hover{background:#eaf0fa;color:var(--blue);text-decoration:none}.card{background:white;border:1px solid var(--line);border-radius:16px;padding:28px;margin-bottom:20px;min-width:0}.intro{font-size:13px;color:var(--muted);margin-bottom:20px}.group{padding:20px 0;border-top:1px solid var(--line)}.claim{padding:17px 0;border-top:1px solid var(--line)}.kind{font-size:11px;color:#3f6888;letter-spacing:.5px;font-weight:650}.claim p,.group p{line-height:1.95;overflow-wrap:anywhere}.reason{font-size:13px;color:var(--muted);margin:12px 0}.limit{font-size:12px;color:#8c6727;background:#fffbf2;border-radius:8px;padding:10px 12px;margin-top:12px}
summary{cursor:pointer;list-style:none}summary::-webkit-details-marker{display:none}.chapter>summary{display:flex;justify-content:space-between;align-items:center;gap:12px}.chapter>summary h2{margin:0}.chapter>summary:after{content:'＋';color:#70829a}.chapter[open]>summary:after{content:'−'}.chapter>summary .muted{font-size:12px;display:block;margin-top:4px}.evidence{margin-top:12px;font-size:13px}.evidence>summary{color:var(--blue);font-weight:550}.evidence>summary:before{content:'↗ ';font-size:14px}blockquote{margin:12px 0;padding:12px 16px;border-left:3px solid #bcd3f8;background:#f7faff;color:#4f647d;white-space:pre-line;overflow-wrap:anywhere}.page-link{font-size:12px;display:inline-block;margin-top:8px}.gap{font-size:13px;color:var(--muted);margin-top:18px}.gap ul{padding-left:20px}.calc-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}.calc{background:#f7f9fd;border:1px solid var(--line);padding:18px;border-radius:12px}.calc strong{font-size:25px}.calc small{display:block;color:var(--muted)}.fingerprint{overflow-wrap:anywhere;font-family:ui-monospace,monospace;font-size:11px;background:#f6f8fb;border-radius:8px;padding:12px;color:#61728a}.review-list{padding-left:20px;font-size:14px}.footer{font-size:12px;color:var(--muted);padding:10px 0 30px}.button{display:inline-block;padding:8px 14px;border:1px solid #c8d9f4;background:#f4f8ff;border-radius:9px;font-size:13px}.side-action{margin-top:16px}.section-no{color:#91a6bf;font-weight:500;font-size:13px;margin-right:12px}
@media(max-width:760px){.shell{padding:0 18px}.top .shell{min-height:65px}.top-note{font-size:11px}.brand{font-size:21px}.banner{font-size:12px}.hero{padding:25px 0 22px}h1{font-size:28px}.metrics{grid-template-columns:repeat(2,minmax(0,1fr));gap:9px;margin-top:20px}.metric{padding:13px 16px}.metric strong{font-size:23px}.layout{grid-template-columns:minmax(0,1fr);gap:8px}.sidebar{position:static;display:flex;gap:5px;overflow-x:auto;white-space:nowrap;padding-bottom:12px}.sidebar p,.sidebar .side-action{display:none}.sidebar a{background:white;border:1px solid var(--line);font-size:12px}.card{padding:20px;border-radius:13px;margin-bottom:14px}h2{font-size:20px}.group{padding:17px 0}.calc-grid{grid-template-columns:minmax(0,1fr)}.chapter>summary h2{font-size:18px}.section-no{margin-right:8px}.sub{font-size:13px}}
@media print{.sidebar,.top-note,.side-action{display:none}.shell{max-width:none;padding:0}.layout{display:block}.card{border-radius:0;break-inside:auto}.hero{padding-top:16px}.banner{background:white}.claim,.group{break-inside:avoid}body{font-size:11px}.metrics{margin-top:10px}.card{padding:16px}.fingerprint{font-size:8px}}
</style></head><body>
<header class="top"><div class="shell"><div class="brand"><i>⌁</i>盘晓</div><span class="top-note">A 股研究 · 只读评审预览</span></div></header>
<div class="banner"><div class="shell"><strong>历史草稿，未经专业复核。</strong> 使用旧版 v7 规则，仅用于评审内容与阅读体验，不能代表最新候选通过。此页面不调用 AI。</div></div>
<main class="shell"><section class="hero"><div class="eyebrow">FULL REPORT / 全文财报深度分析</div><h1>宁德时代 <span style="font-weight:400;color:#71839b">2023 年报</span></h1><p class="sub">300750.SZ · 报告期截至 2023-12-31 · 原件与分析依据可逐条核对</p><div class="metrics"><div class="metric"><strong>231</strong><span>原件页数</span></div><div class="metric"><strong>9</strong><span>章节解读</span></div><div class="metric"><strong>4</strong><span>跨章节综合</span></div><div class="metric"><strong style="font-size:19px;color:#98702d">待专业复核</strong><span>当前状态 · 历史内部草稿</span></div></div></section>
<div class="layout"><nav class="sidebar" aria-label="财报章节导航"><p>阅读目录</p><a href="#overview">综合结论</a><div id="chapter-nav" style="display:contents"></div><a href="#calculations">财务计算</a><a href="#review">审核说明</a><div class="side-action"><a class="button" href="original.pdf#page=1" target="_blank" rel="noopener">打开官方原件 ↗</a></div></nav><div>
<section id="overview" class="card"><h2>先看综合结论</h2><p class="intro">以下为历史模型生成的跨章节判断。展开每条依据，核对原文及物理页码；不表示专业审核通过。</p><div id="groups"></div></section>
<div id="chapters"></div><section id="calculations" class="card"><h2>财务计算与口径</h2><p class="intro">由历史快照中的操作数计算，不等同于 AI 推断。旧载荷 16 条计算按公式、期间、口径和操作数分为 4 个同值组，保留全部来源候选。数值相同不表示行身份相同；原始结果未改写。</p><div id="calculations-content" class="calc-grid"></div></section>
<section id="review" class="card"><h2>这次可以审核什么</h2><ol class="review-list"><li>综合结论是否讲清经营、利润、现金和风险之间的联系。</li><li>九个章节是否提供解释，而非只摘录关键词。</li><li>展开依据后，结论能否对应到正确的原件页及上下文。</li><li>手机阅读、章节跳转与原文展开是否顺畅。</li></ol><div class="limit">历史草稿中“未披露”等表述尚未通过最新规则复验；未检索到不等于原件没有披露。财务准确性、追问生成、最新模型可用性及正式发布，需分别验收。本页没有聊天或生成入口。</div><p><a class="button" href="original.pdf#page=1" target="_blank" rel="noopener">查看完整 PDF（231 页） ↗</a></p><details><summary style="color:var(--blue);font-size:13px">查看版本与结果指纹</summary><div id="provenance" class="fingerprint"></div></details></section>
</div></div><footer class="footer">仅供研究与产品评审，不构成投资建议。评审界面版本 Preview 0.1；展示历史结果，非生产网站。</footer></main>
<script id="snapshot" type="application/json">__DATA__</script>
<script>
'use strict';
const data=JSON.parse(document.getElementById('snapshot').textContent);
const modules={M01:'业务与经营模式',M02:'经营变化',M03:'盈利质量',M04:'现金与融资',M05:'资产质量',M06:'债务与资本',M07:'研发、投资与分红',M08:'治理及重大事项',M09:'审计与会计政策'};
const groups={operations:'经营变化',profit_quality:'盈利质量',cash_capital:'现金与资本',material_risks:'重大风险'};
const kinds={reported:'披露事实',issuer_explanation:'公司解释',judgment:'系统判断',hypothesis:'待证假说',system_judgment:'系统判断'};
function el(tag,text,cls){const n=document.createElement(tag);if(text!==undefined&&text!==null)n.textContent=text;if(cls)n.className=cls;return n}
function evidence(claim){const box=el('details',null,'evidence');box.append(el('summary',`查看原文依据 · ${claim.evidence.length} 处`));for(const e of claim.evidence){const q=el('blockquote',e.quote);const a=el('a',`原件第 ${e.page} 页 ↗`,'page-link');a.href=`original.pdf#page=${Number(e.page)}`;a.target='_blank';a.rel='noopener';q.append(el('br'),a);box.append(q)}return box}
function claim(cl,cls='claim'){const wrap=el('article',null,cls);wrap.append(el('span',kinds[cl.kind]||cl.kind,'kind'),el('p',cl.text));if(cl.reasoning)wrap.append(el('p',`分析依据：${cl.reasoning}`,'reason'));wrap.append(evidence(cl));if(cl.limitations)wrap.append(el('div',`历史局限说明（待复核）：${cl.limitations}`,'limit'));return wrap}
for(const [key,label] of Object.entries(groups)){if(!data.synthesis[key])continue;const section=claim(data.synthesis[key],'group');section.prepend(el('h3',label));document.getElementById('groups').append(section)}
data.chapters.forEach((chapter,i)=>{const label=modules[chapter.module]||chapter.module;const a=el('a',`${String(i+1).padStart(2,'0')}  ${label}`);a.href=`#${chapter.module}`;a.addEventListener('click',()=>{document.getElementById(chapter.module).open=true});document.getElementById('chapter-nav').append(a);const box=el('details',null,'card chapter');box.id=chapter.module;box.open=i===0;const s=el('summary');const head=el('div');const h=el('h2');h.append(el('span',String(i+1).padStart(2,'0'),'section-no'),document.createTextNode(label));head.append(h,el('span',`${chapter.claims.length} 条解释 · 展开阅读与核对依据`,'muted'));s.append(head);box.append(s);chapter.claims.forEach(c=>box.append(claim(c)));if(chapter.gaps.length){const gaps=el('details',null,'gap');gaps.append(el('summary',`历史缺口说明 · ${chapter.gaps.length} 项（待复核）`));const ul=el('ul');chapter.gaps.forEach(g=>ul.append(el('li',typeof g==='string'?g:JSON.stringify(g))));gaps.append(ul);box.append(gaps)}document.getElementById('chapters').append(box)});
const labels={parent_net_profit:'归母净利润',revenue:'营业收入',operating_cashflow:'经营现金流净额'};
data.calculations.forEach(c=>{const n=el('article',null,'calc');n.append(el('h3',c.formula_id==='parent_profit_margin'?'归母净利润 / 营业收入':'经营现金流净额 / 归母净利润'),el('strong',`${c.value_decimal}${c.unit==='percent'?'%':' 倍'}`),el('small',`${c.period_start} 至 ${c.period_end} · 合并口径`));const detail=el('details',null,'evidence');detail.append(el('summary',`核对操作数与原表 · ${c.source_candidates.length} 条来源候选`));c.source_candidates.forEach((candidate,index)=>{detail.append(el('p',`来源候选 ${index+1}（待核对行身份）`));candidate.operands.forEach(op=>{detail.append(el('p',`${labels[op.metric]||op.metric}：${op.value} 元`));op.evidence.forEach(e=>{const a=el('a',`原件第 ${e.page_start} 页 · 行 ${e.row_index} ↗`,'page-link');a.href=`original.pdf#page=${Number(e.page_start)}`;a.target='_blank';a.rel='noopener';detail.append(a)})})});n.append(detail);document.getElementById('calculations-content').append(n)});
document.getElementById('provenance').textContent=`历史运行：${data.run_id}\n结果指纹：${data.result_sha256}\n原件 SHA256：${data.pdf_sha256}\n校验规则：${data.versions.validator_version}\n对外可发布：否；专业复核：待完成`;
if(location.hash){const target=document.getElementById(location.hash.slice(1));if(target?.tagName==='DETAILS')target.open=true}
</script></body></html>'''

if __name__ == '__main__':
    build()
