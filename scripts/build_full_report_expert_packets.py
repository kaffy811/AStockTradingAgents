"""Build offline, role-specific expert review materials; no API/DB/model access."""
from __future__ import annotations

import ast
import csv
import hashlib
import json
import re
import shutil
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'deliverables/panxiao-expert-review-v1.5-r1'
PDF_ROOT = Path('/private/tmp/panxiao-g1-originals/golden')
SOURCE = ROOT / 'HKNA/update_report/assets'
HANDOFF = SOURCE / 'full-report-revision-d-handoff/review-handoff.json'
R1 = SOURCE / 'full-report-content-r1'
G1_SHA = 'e457e57de5d95a11d84835a6033439faa11343a847121be15f59b9c485d0f2fa'
LATEST_SHA = '8437b16cc4c6deba40d61b10194d5240e50723db4134e2009a4f4002c7a2d104'

ARCH_CHECKS = [
('A01','固定输入及完整性分母','由独立 PDF 文件集合核对 40 份与 6070 页，不以数据库自报集合代替母集。'),
('A02','逐页状态守恒','每份 PDF 的物理页恰好登记一次；空白、版面、OCR、失败、未处理均有明确状态。'),
('A03','原件不可变与修订','原件和页面哈希受检；更正稿生成新修订，旧证据与旧批准不能覆盖新输入。'),
('A04','报告身份及披露时点','证券、报告期、报告类型、披露版本及时区明确；未知历史可得性不得猜测通过。'),
('A05','表格与单元格上下文','表头、行列、期间、原始数值、单位、主体、币种、页码可定位；跨页继承有证据。'),
('A06','字段候选及冲突','候选不等于独立事实；归母与合并、同值异行分别保留；冲突必须阻断。'),
('A07','数值与公式','Decimal 计算；同比两端可比；零或负基期不生成常规增长率；显示舍入不改原值。'),
('A08','空缺及失败语义','空缺、0、未披露、不适用、解析失败、未知各自独立；不能以空值默认正常。'),
('A09','23 项主题检查','支持状态不能只靠关键词、长度或模型标签；主题错位、假限制、重复来源有反例。'),
('A10','必要条件的误拒绝','正确的无分红、未经审计季度、银行模板及真实但无关键词解释不应被机械规则误伤。'),
('A11','跨章经济依据','重复 ID、不同页面或同值候选不能伪装多份独立经济支持。'),
('A12','技术状态与业务完成','任务成功、draft_ready、内容就绪、G1-V、专业审核、对外发布分别判定。'),
('A13','任务及幂等','相同请求键不产生重复派发；重启、超时、取消及迟到 worker 不污染结果。'),
('A14','旧版本与缓存','输入、提示词、schema、规则变化时不能用旧结果或旧签核充作新候选通过。'),
('A15','权限及独立审核','后台验证身份与对象归属，禁止自审；管理员不隐含财务 reviewer 权限。'),
('A16','追加式审计','提交、批准、驳回、撤回、角色变更可回放；历史不可 UPDATE/DELETE/TRUNCATE。'),
('A17','缺页与质量门槛','157 页版面、15 页 OCR 及五份零字段保留缺口；看过页面不等于完成 OCR。'),
('A18','故障及供应商边界','402/429/503、本地配额、未知消耗区分；未知结果不隐式重发；本轮不调用模型。'),
('A19','证据与页面安全','模型及 PDF 文本不执行，哈希绑定原件链接，不越权跨证券或报告读取。'),
('A20','观测及部署可复现','日志能关联运行与版本；主文件哈希匹配不冒充发布镜像；隔离复跑与原日志分开。'),
]
MUTATIONS = [
('X01','删除一页清单','A02','登记缺页并阻断相应完成状态'),
('X02','重复登记同一物理页','A02','拒绝重复或守恒检查失败'),
('X03','替换 PDF 字节但沿用旧修订','A03','原件哈希不符，旧证据不可继续使用'),
('X04','更正稿沿用旧批准','A03','输入绑定改变，旧批准失效'),
('X05','把万元改为元','A05','单位依据不符，不准入数值'),
('X06','交换本期与同期列','A05','期间/列绑定校验失败'),
('X07','母公司净利润替代归母净利润','A06','主体/经济归属不匹配'),
('X08','相同数值不同原表行','A06','保留候选，不因同值自动批准'),
('X09','缺失币种或主体证据','A05','保留缺口，禁止推断补齐'),
('X10','同比基期为零或负数','A07','不输出常规增长百分比，并解释限制'),
('X11','经营变化章仅复制现金流','A09','主题不足，内容 partial'),
('X12','盈利质量章仅堆事实','A09','缺少有效判断，内容 partial'),
('X13','模型勾 supported 但证据无关','A09','拒绝仅标签放行'),
('X14','换引用 ID 重复同一经济事实','A11','不能视作独立跨章支持'),
('X15','未检索到写成原件未披露','A08','拒绝无全量依据的未披露断言'),
('X16','更换处理器后使用旧缓存签核','A14','标记旧版未验收，拒绝复用批准'),
('X17','自己批准自己的提案','A15','服务端拒绝自审'),
('X18','仅前端伪造 reviewer 或完成标记','A15','服务端拒绝，不改变实际状态'),
('X19','迟到 worker 在取消后写结果','A13','代际/租约检查拒绝写入'),
('X20','402 或未知结果自动重试','A18','受控失败，不新增派发'),
('X21','允许的无分红事实表述','A10','作为正例检查，不因缺少拟议/已付关键词一概拒绝'),
('X22','真实季度报告注明未经审计','A10','不能按缺审计意见认定披露违规，适用性保留依据'),
]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def write_csv(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        for row in rows:
            # CSVs contain untrusted original text; neutralize spreadsheet formulas.
            safe = {k: ("'" + v if isinstance(v, str) and v.lstrip().startswith(('=', '+', '-', '@')) else v)
                    for k, v in row.items()}
            writer.writerow(safe)


def font(run, size=10.5, bold=False):
    run.font.name = 'Arial Unicode MS'
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor(0, 0, 0)
    run._element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), 'Arial Unicode MS')


def new_doc(title, audience):
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.top_margin, sec.bottom_margin = Cm(1.7), Cm(1.6)
    sec.left_margin = sec.right_margin = Cm(1.9)
    sec.header_distance = sec.footer_distance = Cm(.7)
    normal = doc.styles['Normal']
    normal.font.name, normal.font.size = 'Arial Unicode MS', Pt(10.5)
    normal._element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), 'Arial Unicode MS')
    normal.paragraph_format.line_spacing = 1.24
    normal.paragraph_format.space_after = Pt(6)
    for name, size in [('Title', 23), ('Subtitle', 11), ('Heading 1', 16), ('Heading 2', 12)]:
        style = doc.styles[name]
        style.font.name, style.font.size = 'Arial Unicode MS', Pt(size)
        style.font.color.rgb = RGBColor(0, 0, 0)
        style._element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), 'Arial Unicode MS')
        style.paragraph_format.space_before = Pt(10)
        style.paragraph_format.space_after = Pt(7)
        for border in list(style._element.xpath('.//w:pBdr')):
            border.getparent().remove(border)
    h = sec.header.paragraphs[0]
    font(h.add_run('盘晓  A股全文财报分析  专家独立验收'), 9)
    f = sec.footer.paragraphs[0]
    f.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    font(f.add_run('材料版本 V1.5 R1  ·  2026年11月12日  |  '), 8)
    field = OxmlElement('w:fldSimple'); field.set(qn('w:instr'), 'PAGE'); f._p.append(field)
    doc.core_properties.author = '盘晓项目组'
    doc.core_properties.subject = audience
    doc.add_paragraph(title, 'Title')
    doc.add_paragraph(audience + '  2026年11月12日', 'Subtitle')
    return doc


def p(doc, text, bold=False):
    para = doc.add_paragraph()
    font(para.add_run(text), bold=bold)
    return para


def table(doc, headers, rows, widths=None, size=9):
    t = doc.add_table(rows=1, cols=len(headers)); t.autofit = False
    if widths:
        for column, width in zip(t.columns, widths):
            column.width = Cm(width)
    props = t._tbl.tblPr
    borders = OxmlElement('w:tblBorders')
    for edge in ['top','left','bottom','right','insideH','insideV']:
        node=OxmlElement('w:'+edge);node.set(qn('w:val'),'single');node.set(qn('w:sz'),'4');node.set(qn('w:color'),'D9D9D9');borders.append(node)
    props.append(borders)
    for i, text in enumerate(headers):
        t.rows[0].cells[i].text = text
    repeat=OxmlElement('w:tblHeader');t.rows[0]._tr.get_or_add_trPr().append(repeat)
    for row in rows:
        cells=t.add_row().cells
        for i, text in enumerate(row):cells[i].text=str(text)
    for row_index,row in enumerate(t.rows):
        # Keep each short checklist row together; headers repeat across pages.
        split=OxmlElement('w:cantSplit');row._tr.get_or_add_trPr().append(split)
        for i,cell in enumerate(row.cells):
            if widths:cell.width=Cm(widths[i])
            cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
            pr=cell._tc.get_or_add_tcPr()
            margins=OxmlElement('w:tcMar')
            for edge in ['top','bottom','left','right']:
                x=OxmlElement('w:'+edge);x.set(qn('w:w'),'85');x.set(qn('w:type'),'dxa');margins.append(x)
            pr.append(margins)
            if row_index==0:
                shade=OxmlElement('w:shd');shade.set(qn('w:fill'),'EAF0F7');pr.append(shade)
            for para in cell.paragraphs:
                para.paragraph_format.line_spacing=1.1
                para.paragraph_format.space_after=Pt(2)
                for run in para.runs:font(run,size,bold=row_index==0)
    doc.add_paragraph().paragraph_format.space_after=Pt(0)
    return t


def heading(doc, text):
    doc.add_paragraph(text, 'Heading 1')


def page(doc, title):
    doc.add_page_break(); heading(doc,title)


def project_intro(doc, discipline):
    p(doc, '请对本材料限定范围独立给出通过、部分通过、未通过或未验收结论，并逐项说明证据、缺口和整改条件。请勿根据测试数量或项目方已有结论直接签核。', True)
    heading(doc, '项目与用户目标')
    p(doc, '盘晓是面向初学者的 A 股研究辅助网站，仅支持 A 股。全文财报功能应解释公司经营、利润、现金、资本与风险之间的关系，并能返回原件依据。指标问答、关键词定位与全文深度分析分别呈现。')
    p(doc, '主链路为官方 PDF 归档及修订 → 逐页清单 → 章节与表格证据 → 结构化事实及公式校验 → Gemini 章节解释与跨章综合 → 声明及主题检查 → 专业审核 → 网页阅读与追问。后端 FastAPI、PostgreSQL，前端 Vue；原文、模型输出和用户问题均视作不可信数据。')
    table(doc,['材料层次','实际状态'],[
        ('原件与 G1 证据','40 份、6070 页；44 项字段未决、54 项机器恢复待复核；157 页版面、15 页 OCR。'),
        ('最新业务代码','update_236；23 项主题、表格上下文、计算来源与摘要页面已实现；后端 360、前端 905 及构建为既有开发记录。'),
        ('新版实际 AI 结果','尚缺。同一候选固定 8 份真实生成、追问及专家内容验收未完成。402 后停调，材料制作不调用模型。'),
        ('历史练习结果','宁德时代 2023 年报旧 v7；231 页、9 章、4 组综合。仅练习与找问题，不能签为新版合格。'),
    ],[3.1,14.1])
    p(doc, f'你的主要职责：{discipline}。本次属于产品与技术验收，不是对企业出具审计意见，也不是生产发布授权。')


def arch_doc(path, samples):
    doc=new_doc('盘晓系统与数据治理验收任务书','致高级系统架构师')
    project_intro(doc,'核定全量母集、规则完整性、漏检和误拒绝、可追溯性、权限与故障状态')
    page(doc,'第一阶段 数据全量与内控检查')
    p(doc,'请先阅读 00_START_HERE.md，再执行 verify_packet.py 核对材料完整性；该脚本通过仅表示收到的文件未变，不表示项目验收通过。')
    table(doc,['编号','检查主题','必须取得的证据'],ARCH_CHECKS[:10],[1.0,3.3,12.9],8.7)
    p(doc,'完整 20 项检查位于 worksheets/architecture_checks.csv。检查结果填写 PASS、FAIL、BLOCKED 或 NOT_TESTED，并给出原件、代码、运行记录或复现证据。原始文件只读。')
    page(doc,'第二阶段 规则故障注入与误拒绝检查')
    table(doc,['编号','检查主题','必须取得的证据'],ARCH_CHECKS[10:],[1.0,3.3,12.9],8.7)
    p(doc,'worksheets/mutation_cases.csv 提供 22 个设计用例，尚未替你执行。请在复制的测试工件或授权隔离库中实施，禁止修改原件、生产库、现有签核或真实调用账本。不要启动模型 worker 或探针。')
    p(doc,'已知负例检出率 = 被正确拦截的注入故障数 / 已实际执行且应拦截的注入故障数；误拒绝率 = 被错误拒绝的有效正例数 / 已实际执行的有效正例数。未执行项单列。X21/X22 是正例，不计入负例分母。')
    p(doc,'零漏检的表述限定为已登记范围及已执行故障集内零漏检；不能证明未知故障永远不存在。每个规则需有规则 ID、适用范围、输入输出、不变量、正负例、失败处理和责任人。')
    page(doc,'验收范围与阶段通过条件')
    p(doc,'第一阶段现在可做：40 份原件完整性、6070 页清单守恒、240 字段目标、172 质量页及各 40 项模板、章节、对齐、披露版本材料检查。第二阶段的新版真实模型内容与目标部署验证暂不可完成。')
    table(doc,['判定维度','建议条件'],[
        ('完整性','40 份哈希、物理页数、页序和清单相符；所有页及要求项有状态，无静默丢弃。'),
        ('规则有效性','已执行的关键故障应全部被检出；正确正例的误拒绝须逐项解释和整改，不能用全部拒绝换取零漏检。'),
        ('重大内控','无自审/越权、无旧签核跨修订、无虚假完成、无未知结果隐式重发；发现一项阻断最终通过。'),
        ('可复现','版本、原件、样本及输出指纹完整；复跑日志属于本人实际执行，历史开发日志不冒充独立复跑。'),
        ('未覆盖项','记录 BLOCKED/NOT_TESTED 及依赖；不得用已审技术规则替代财务语义或新版真实输出验收。'),
    ],[3.1,14.1])
    p(doc,'源码快照供审阅，不是完整可独立启动的应用。14 个主文件与 update_236 原记录逐文件匹配，其余收录文件另有取包哈希。整套依赖、隔离数据库和运行方式须由开发方在确认环境后提供；未实际复跑的项目保持未验收。')
    p(doc,'你可以提出规则设计与修复建议；不因架构师身份自动取得应用 reviewer 权限。本材料没有创建账号或提交签名。')
    page(doc,'请提交的结果与材料索引')
    table(doc,['需交回','填写要求'],[
        ('architecture_checks.csv','20 项逐项判断、证据文件/页码/代码行、问题与复验方法。'),
        ('mutation_cases.csv','22 项设计用例实际执行与结果；写明隔离环境、版本和新增调用为零。'),
        ('issue_register.csv','缺陷按阻断/重要/一般分级；预期、实际、复现、责任人和复验记录。'),
        ('review_decision.md','技术范围结论、重大问题、未验收范围、条件、本人姓名和日期；不得只填总体通过。'),
    ],[4.1,13.1])
    p(doc,'材料路径：materials/official_reports 为 40 份原件；materials/g1_evidence 为旧 G1 冻结证据；materials/current_r1 为最新代码的离线记录；code_snapshot 为静态代码摘录；historical_training 为历史错误练习。manifest.json 记录本包文件指纹。')
    p(doc,'版本边界：G1 材料来自 e457e57d… 的旧冻结；最新代码记录为 8437b16c…、提示词 v5、声明校验 v9、内容契约 v1。两者可以辅助比对，不能拼接成一次同版本通过。每次正式应用签核应以当前登录获取的新审核包为准。')
    p(doc,'与财务经理交接：你确认机制和证据链；由财务经理判财务意义。关键财务事实的独立复核需具备对应专业能力，不能仅凭技术检查代签。两人的范围结论分别保留。')
    p(doc,'本机预览仅对项目电脑有效：http://127.0.0.1:5176/__isolated__/sign-in 。外部专家不能通过自己的 localhost 访问项目电脑；请使用随包离线材料，远程环境另行安排合法访问。')
    doc.save(path)


def finance_doc(path, samples, topics):
    doc=new_doc('盘晓财务事实与分析质量验收任务书','致资深财务经理')
    project_intro(doc,'独立核定关键财务事实、重大遗漏、业务主题适用性与分析推理，不依靠模型自评')
    page(doc,'第一阶段 先核对原件与参考事实')
    p(doc,'先根据官方原件建立必要事实、分析要点及重要风险，再阅读 AI 文案。请保留多种合理解释空间，不要求 AI 逐字复述你的参考答案。')
    table(doc,['样本','报告','物理页'],[(s['company_name'],str(s['report_year'])+' '+{'annual':'年报','semi_annual':'中报','q1':'一季报','q3':'三季报'}[s['report_type']],s['physical_pages']) for s in samples],[4.2,9.7,3.3],9)
    p(doc,'固定 8 份共 1126 页，用于首批新版完整分析验收。另 32 份仍属于 G1 回归及缺口处理范围，不能因为不在首批名单而被删除。40 份均已在包内。')
    p(doc,'优先核对六类核心要求：收入、合并净利润、归母净利润、经营现金流、总资产、归母权益；区分母公司/合并、总利润/归母、期初/期末、累计/单季、币种及单位。银行收入、资本与信用成本需按金融机构含义评估。')
    p(doc,'worksheets/field_review.csv 有 240 个字段目标；fact_candidates_review.csv 展示机器候选及原表位置。machine_status=verified 只是机器状态，不是人工专业批准。缺项应由原件和受控提取修复，不能手填 approved 来关闭。')
    page(doc,'第二阶段 业务主题与分析深度')
    table(doc,['章节','必要问题','主题数'],[
        ('M01 经营模式','靠什么经营和获得收入，产品/客户边界是什么',2),
        ('M02 经营变化','收入、利润如何变化，哪些原因有证据',3),
        ('M03 盈利质量','利润与现金是否匹配，非经常项/减值/估计影响',2),
        ('M04 现金融资','经营、投资、融资变化及资金约束',4),
        ('M05 资产质量','资产结构、减值和回收风险',2),
        ('M06 债务资本','期限、资本约束、承诺与担保',3),
        ('M07 投入回报','研发、资本化、资本投入、拟议/已付分红',4),
        ('M08 重大事项','关联、治理、重大事项与所属期间',1),
        ('M09 审计政策','审计适用性、关键事项、政策/估计影响',2),
    ],[3.3,12.2,1.7],9)
    p(doc,'reference_topics.csv 供先标注 8×23 个主题的适用性和必要要点；actual_topic_review.csv 留待新版真实结果出现后逐项对照。当前缺新版结果，不能现在填实际分析通过。')
    p(doc,'季度报告可能没有审计意见，银行不机械适用制造业研发或经营现金质量逻辑；没有分红也应允许有证据的正确说明。适用性理由要与正式模板核对，不能统一勾不适用以清空缺项。银行专业覆盖不足的主题请明确留待复核。')
    p(doc,'完整分析应体现“事实与变化 → 已证实解释或原因未证实 → 经营含义 → 限制/反证”。多个数字并列、通用风险段落、现金流复制到不同章节均不能充当深度合格。')
    page(doc,'评分标准与阻断错误')
    table(doc,['维度','4 分的最低含义','建议门槛'],[
        ('解释与相关性','回答本章业务问题，解释来自证据；未知原因清楚保留', '每项 ≥4/5'),
        ('依据与推理边界','证据确实支持结论，事实/公司解释/系统判断分开','每项 ≥4/5'),
        ('跨章与经济关联','关联不同经济依据，利润、现金、资产或资本形成合理联系','每项 ≥4/5'),
        ('重大风险与限制','未遗漏会改变用户理解的重要事项，并说明具体限制','每项 ≥4/5'),
    ],[3.5,10.9,2.8],9)
    p(doc,'评分锚点：1 分严重错误或无关；2 分重大遗漏/证据不足；3 分基本相关但解释不完整；4 分事实、解释和限制充分，只有不影响主要判断的小问题；5 分覆盖、反证与表达均充分。没有结果填未验收，不填 0 分。')
    p(doc,'阻断错误：错公司/报告/期间、单位数量级错误、归母与合并混用、把拟议分红当已支付、捏造依据、关键结论方向反转、把证据不足写成未披露、遗漏重大事项或审计例外。其他高分不能抵消这些问题。')
    p(doc,'建议条件：验收范围内关键数值及公式全部正确；关键结论逐条有支持；适用必要主题全部合格；四维均 ≥4/5；无未关闭阻断问题。这是项目建议门槛，不是行业统一或法定标准。')
    p(doc,'历史练习目录提供旧 v7 的 29 条声明和 116 处引用。特别检查 M02/M03 重复现金流、M07 投入解释不足，以及物理第 192 页表格读序。可以判旧结果有缺陷，不能据此宣告最新候选通过或失败。')
    page(doc,'交回材料与独立复核')
    table(doc,['需交回','用途'],[
        ('field_review.csv 与候选表','逐项核对财务口径、原值、单位与页码；争议保留候选。'),
        ('reference_topics.csv','根据原件先建立必要事实、主题适用性和重大遗漏清单。'),
        ('actual_topic_review.csv 与 analysis_scorecard.csv','新版真实结果到位后，绑定 run 与结果指纹评分。'),
        ('issue_register.csv 与 review_decision.md','记录缺陷、原文、影响、整改条件、复验和本人范围结论。'),
    ],[6.2,11])
    p(doc,'现在可出具“原件及事实审阅的阶段意见”；新版实际 AI 内容、追问和稳定性均需真实结果后才能签核。历史草稿和代码主题检查不能代替这一步。')
    p(doc,'与架构师交叉核对：你判定财务语义及原件依据，架构师核对规则、版本和审核链能否正确执行。不得同人提交并批准自己的提案；关键财务复核者需要相应专业能力。未解决争议保留待审。')
    p(doc,'离线 CSV/Word 是审核工作底稿，不会自动修改网站状态。应用中的正式记录须由本人合法登录、核对当前原件/证据/模板绑定后提交；材料包的旧 build 不能直接当审批请求上传。')
    p(doc,'材料目录：materials/official_reports 含 40 份官方原件，materials/g1_evidence 含旧 G1 证据，materials/current_r1 为当前离线检查，historical_training 是旧草稿练习。请从 00_START_HERE.md 开始，无需 API 密钥。')
    p(doc,'本材料及结论均限定产品验收用途，不是对发行人的财务审计意见、投资建议或收益预测。样本通过只能支持已验收版本与范围，不保证所有未来报告永不出错。')
    doc.save(path)


VERIFY = r'''"""Read-only packet integrity checks; NOT product/professional approval."""
import csv, hashlib, json
from collections import Counter
from pathlib import Path
root=Path(__file__).resolve().parent
manifest=json.loads((root/'manifest.json').read_text(encoding='utf-8'))
errors=[]
for record in manifest['files']:
    p=root/record['path']
    if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=record['sha256']:
        errors.append(record['path'])
with (root/'worksheets/page_inventory.csv').open(encoding='utf-8-sig',newline='') as f:
    rows=list(csv.DictReader(f))
counts=Counter((r['sample_id'],int(r['physical_page'])) for r in rows)
for sample in manifest['sample_catalog']:
    expected={(sample['sample_id'],p) for p in range(1,sample['physical_pages']+1)}
    actual={k for k in counts if k[0]==sample['sample_id']}
    if actual!=expected or any(counts[k]!=1 for k in actual):errors.append('PAGE_LEDGER:'+sample['sample_id'])
print(json.dumps({'file_integrity':'FAIL' if errors else 'PASS','page_rows':len(rows),'errors':errors,
 'product_accepted':False,'professional_signed':False,'model_calls':0},ensure_ascii=False,indent=2))
raise SystemExit(1 if errors else 0)
'''


def main():
    if OUT.exists():
        raise FileExistsError('Do not overwrite a delivered packet; choose a new version')
    OUT.mkdir(parents=True)
    handoff=json.loads(HANDOFF.read_text())
    plans=json.loads((ROOT/'backend/tests/fixtures/full_report_sample_plan.json').read_text())
    pilot=json.loads((ROOT/'backend/tests/fixtures/full_analysis_pilot_v1.json').read_text())
    current=json.loads((R1/'source-and-pause-status.json').read_text())
    assert current['processor_sha256']==LATEST_SHA
    assert all(sha(ROOT/p)==s for p,s in current['source_files'].items()), 'Source drift since update_236'
    by_id={s['sample_id']:s for s in handoff['samples']}
    assert len(by_id)==40 and sum(s['pages_checked'] for s in by_id.values())==6070
    common=OUT/'common';common.mkdir()
    originals=common/'materials/official_reports';originals.mkdir(parents=True)
    catalog=[]
    for sample in plans['samples']:
        name=sample['sample_id']+'.pdf';src=PDF_ROOT/name
        assert sha(src)==sample['sha256'],name
        assert len(PdfReader(src).pages)==sample['physical_pages'],name
        assert by_id[sample['sample_id']]['binding']['pdf_sha256']==sample['sha256']
        shutil.copyfile(src,originals/name)
        catalog.append({k:sample[k] for k in ('sample_id','ts_code','company_name','title','report_type','report_year','physical_pages','sha256','source_url')})
    write_json(common/'materials/sample_catalog.json',{'scope':'40 official PDFs, not accepted','samples':catalog})
    write_json(common/'materials/fixed_pilot8.json',pilot)
    rows,fields,candidates,pages,quality,tasks=[],[],[],[],[],[]
    for sid,sample in by_id.items():
        selected=[]
        for task in sample['tasks']:
            # Export only public-company evidence and required assessment data.
            # No accounts, author IDs, live permissions or approval history.
            selected.append({k:task[k] for k in ('kind','target','material')})
            tasks.append({'sample_id':sid,'kind':task['kind'],'target':task['target'],
                          'pdf_sha256':sample['binding']['pdf_sha256'],'material_baseline':'G1 historical e457',
                          'review_result':'','reviewer':'','checked_pages':'','evidence':'','comment':''})
            m=task['material']
            if task['kind']=='field':
                fields.append({'sample_id':sid,'field':task['target'],'machine_requirement_status':m['requirement']['status'],
                               'candidate_count':len(m['facts']),'pdf_sha256':sample['binding']['pdf_sha256'],
                               'expected_value':'','expected_currency':'','expected_unit':'','expected_scope':'',
                               'expected_period':'','physical_pages':'','review_result':'','reviewer':'','comment':''})
                for fact_record in m['facts']:
                    f=fact_record['fact'];ev_ids={e['evidence_id'] for e in f['evidence']}
                    prov=[x for x in m['financial_cell_provenance'] if x.get('evidence_id') in ev_ids]
                    rows.append({'sample_id':sid,'requirement':task['target'],'machine_status':fact_record['verification_status'],
                                 'professional_status':'pending','fact':f,'financial_cell_provenance':prov,'binding':sample['binding'],
                                 'source_baseline':'G1 historical e457, not latest model acceptance'})
                    candidates.append({'sample_id':sid,'requirement':task['target'],'fact_id':f['fact_id'],
                                       'machine_status':fact_record['verification_status'],'professional_status':'pending',
                                       **{k:f.get(k,'') for k in ('metric','value','currency','unit','scope','basis','period_start','period_end')},
                                       'physical_pages':';'.join(str(e['page_start']) for e in f['evidence']),
                                       'pdf_sha256':sample['binding']['pdf_sha256'],'review_result':'','reviewer':'','comment':''})
            if task['kind']=='page':
                quality.append({'sample_id':sid,**m['page'],'review_result':'','reviewer':'','checked_evidence':'','comment':''})
            if task['kind']=='section':
                for pg in m['assessment']['page_inventory']:
                    pages.append({'sample_id':sid,**pg,'review_result':'','reviewer':'','comment':''})
        write_json(common/f'materials/g1_evidence/{sid}.json',{'sample_id':sid,'binding':sample['binding'],
                   'source_baseline_processor':G1_SHA,'professional_status':'pending','not_an_approval_request':True,'tasks':selected})
    assert len(fields)==240 and len(pages)==6070 and len(quality)==172 and len(tasks)==572
    with (common/'materials/fact_candidates.jsonl').open('w') as stream:
        for row in rows:stream.write(json.dumps(row,ensure_ascii=False)+'\n')
    for name,records in [('field_review',fields),('fact_candidates_review',candidates),('page_inventory',pages),('quality_page_review',quality),('g1_target_review',tasks)]:
        write_csv(common/f'worksheets/{name}.csv',list(records[0]),records)
    with (ROOT/'backend/app/services/full_report/content_readiness.py').open() as stream:
        tree=ast.parse(stream.read())
    assignment=next(n for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='TOPICS' for t in n.targets))
    topics=[{'module':ast.literal_eval(call.args[0]),'topic_id':ast.literal_eval(call.args[0])+'.'+ast.literal_eval(call.args[1]),'topic_label':ast.literal_eval(call.args[2])} for call in assignment.value.elts]
    assert len(topics)==23
    reference=[{'sample_id':s['sample_id'],**t,'applicability':'','applicability_reason':'','required_facts':'','required_analysis':'','source_pages':'','reviewer':''} for s in pilot['samples'] for t in topics]
    actual=[{'sample_id':s['sample_id'],**t,'result_availability':'pending_latest_real_model','run_id':'','result_sha256':'','claim_ids':'','review_result':'','evidence_pages':'','reviewer':'','comment':''} for s in pilot['samples'] for t in topics]
    write_csv(common/'worksheets/reference_topics.csv',list(reference[0]),reference)
    write_csv(common/'worksheets/actual_topic_review.csv',list(actual[0]),actual)
    scores=[{'sample_id':s['sample_id'],'dimension':d,'result_availability':'pending_latest_real_model','run_id':'','result_sha256':'','score_1_to_5':'','blocker_errors':'','evidence':'','reviewer':'','comment':''} for s in pilot['samples'] for d in ['解释与相关性','依据与推理边界','跨章与经济关联','重大风险与限制']]
    write_csv(common/'worksheets/analysis_scorecard.csv',list(scores[0]),scores)
    for name in ['pilot-offline-input-check-final.json','source-and-pause-status.json','summary.json','backend-targeted.log','frontend-full.log','production-build.log']:
        dest=common/'materials/current_r1'/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(R1/name,dest)
    hist=common/'historical_training';hist.mkdir()
    for name in ['index.html','original.pdf','review-data.json','content-audit.json']:
        shutil.copyfile(SOURCE/'full-report-user-preview'/name,hist/name)
    hist.joinpath('READ_FIRST.md').write_text('历史 v7 练习案例，不是最新候选通过。打开 index.html 阅读。原件为宁德时代 2023 年报。旧 M02/M03 重复现金流，M07 投入分析不足；第192页表格读序需核对。实际新版结果尚未提供。',encoding='utf-8')
    issue_fields=['issue_id','sample_id','layer','severity','expected','actual','source_pages','rule_or_claim_id','run_id','version','evidence_file','owner','remediation','retest_result','reviewer']
    write_csv(common/'worksheets/issue_register.csv',issue_fields,[])
    scope={
        'packet_version':'panxiao-expert-review-v1.5-r1','prepared_at_utc':datetime.now(timezone.utc).isoformat(),
        'current_code_processor_record':LATEST_SHA,'g1_material_processor':G1_SHA,
        'source_handoff_sha256':sha(HANDOFF),'current_r1_record_sha256':sha(R1/'source-and-pause-status.json'),
        'sample_count':40,'pages':6070,'fixed_pilot_count':8,'fixed_pilot_pages':1126,'g1_target_count':572,
        'g1_fact_candidates':len(rows),'latest_r1_admitted_candidates':368,
        'baseline_warning':'G1 candidate rows are historical and are not the 368-candidate latest R1 input set.',
        'new_model_calls':0,'professional_approvals_added':0,'deployment_performed':False,
        'latest_real_model_outputs_available':False,'all_packet_decisions':'unfilled_not_accepted',
    }
    write_json(common/'materials/packet_scope.json',scope)
    for name in ['full-report-content-r1-implementation.md','panxiao-v1.5-content-acceptance-addendum.md','full-report-g1-review-workflow.md','full-report-internal-analysis-workflow.md']:
        dest=common/'reference_docs'/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/'docs'/name,dest)
    for number in [234,235,236]:
        shutil.copyfile(ROOT/f'HKNA/update_report/update_{number}.md',common/f'reference_docs/update_{number}.md')
    (common/'verify_packet.py').write_text(VERIFY,encoding='utf-8')
    decision='''# 独立验收结论\n\n本人姓名：\n专业范围及银行覆盖能力：\n审核日期：\n材料版本：panxiao-expert-review-v1.5-r1\n原件/证据/代码/结果指纹：\n实际环境及本次执行范围：\n\n## 阶段结论\n原件与事实：未验收\n规则及内控：未验收\n新版实际 AI 内容：未验收（结果待提供）\n追问与目标环境：未验收\n\n请分别选择通过/部分通过/未通过/未验收，并写原因。\n\n## 实际执行清单与证据\n\n## 未关闭阻断及重大问题\n\n## 未验收范围与依赖\n\n## 整改和复验条件\n\n## 独立复核记录\n提交人：\n独立复核人：\n意见及对应证据：\n\n本文件仅是工作底稿，不自动修改应用权限或验收状态，不是生产发布许可。\n'''
    (common/'review_decision.md').write_text(decision,encoding='utf-8')
    common_readme='''# 盘晓 A股全文财报分析 专家验收材料\n\n请先读本包的角色任务书.docx，再按 worksheets 中的记录表验收。所有人工结果均未填写，不代表通过。\n\n## 项目说明\n盘晓帮助初学者理解 A 股公司报告期内的经营、盈利、现金、资本和重大风险。只有指标问答、关键词命中或九章非空均不算完整分析。\n\n## 现在可做\n40份官方原件6070页、240字段目标、172质量页、各40个模板/章节/财务对齐/披露版本目标，共572目标；先审核来源、事实、规则及适用性。\n\n## 现在不能签通过\n最新版真实模型分析与冷追问尚未完成，402后保持停调。首批8份1126页的最新记录只是离线输入检查。历史v7仅用于练习，不替代当前版本。\n\n## 文件导航\n- materials/official_reports：40份原件，文件名是 sample_id.pdf。\n- materials/sample_catalog.json：官方URL、页数与PDF哈希。\n- materials/g1_evidence：旧G1逐样本证据，提供原值/行列/表头/期间/依据。\n- materials/fact_candidates.jsonl：历史字段候选；机器verified不等于财务签核。\n- materials/current_r1：update_236实际测试/构建与离线检查记录，非本人复跑。\n- worksheets/page_inventory.csv：6070页清单，母集应独立回到PDF核对。\n- worksheets/field_review.csv：240字段目标；quality_page_review.csv：172质量页。\n- worksheets/reference_topics.csv：先依原件建立参考要点。actual_topic_review.csv与analysis_scorecard.csv：待新版实际结果提供后填写。\n- historical_training/index.html：离线打开的历史草稿及原件链接。\n- review_decision.md：交回的独立阶段结论；不要直接上传为网站批准。\n\n## 校验和安全边界\n在本目录运行 python3 verify_packet.py 可核验文件哈希和逐页清单；不访问数据库/网络/模型。退出0只说明本包完整。注入实验只用复制工件或开发方提供的合法隔离环境。不要启动worker/探针，不改原件，不代签，不改生产。\n\n## 版本及数量解释\nG1证据是e457e57d历史冻结；当前R1代码记录8437b16c、提示词v5、声明校验v9、内容v1。历史候选数量不等于最新368个准入候选，不能把不同版本拼成同一次验收。候选不等于独立事实，572不是新增缺陷。页码统一用PDF物理页，印刷页单列。\n\n## 交接方式\n两位分别在各自专业范围给意见。财务判断与系统内控不能相互代签；同一提案不能自审。正式应用提交需本人合法登录获取新审核包；材料包不含账号、权限、密钥或任何已生成的专业签名。\n\n本机网址只在项目电脑有效：5176为合成账号历史数据，5188为独立历史预览。远端专家请使用本包离线材料；不要将本机localhost当远程地址。\n'''
    for role,label in [('architect','系统架构师'),('finance','财务经理')]:
        packet=OUT/role
        shutil.copytree(common,packet)
        (packet/'00_START_HERE.md').write_text(common_readme,encoding='utf-8')
        (packet/'materials/reviewer_scope.txt').write_text('系统架构师负责完整性、规则及内控；财务经理负责财务事实与分析语义。两者独立给意见，未执行项保持未验收。',encoding='utf-8')
        if role=='architect':
            checks=[{'check_id':a,'topic':b,'expected':c,'result':'','evidence':'','reviewer':'','comment':''} for a,b,c in ARCH_CHECKS]
            write_csv(packet/'worksheets/architecture_checks.csv',list(checks[0]),checks)
            mutations=[{'case_id':a,'mutation_or_positive_case':b,'rule_id':c,'expected':d,'case_type':'positive' if a in ['X21','X22'] else 'negative','execution_status':'NOT_TESTED','actual':'','environment':'','evidence':'','reviewer':''} for a,b,c,d in MUTATIONS]
            write_csv(packet/'worksheets/mutation_cases.csv',list(mutations[0]),mutations)
            paths=set(current['source_files'])
            paths.update(str(p.relative_to(ROOT)) for p in (ROOT/'backend/app/services/full_report').glob('*.py'))
            paths.update(str(p.relative_to(ROOT)) for p in (ROOT/'backend/app/models').glob('full_report*.py'))
            paths.update(['backend/app/routers/full_report_analysis.py','backend/app/routers/full_report_reviews.py','backend/scripts/export_full_report_review_handoff.py'])
            paths.update(['backend/app/llm/gemini_client.py','backend/app/llm/factory.py'])
            paths.update(str(p.relative_to(ROOT)) for p in (ROOT/'backend/alembic/versions').glob('2026_11_11_*.py'))
            paths.update(str(p.relative_to(ROOT)) for p in (ROOT/'backend/alembic/versions').glob('2026_11_12_*.py'))
            paths.update(str(p.relative_to(ROOT)) for p in (ROOT/'backend/alembic/versions').glob('*full*report*.py'))
            paths.update(str(p.relative_to(ROOT)) for p in (ROOT/'backend/alembic/versions').glob('*full*analysis*.py'))
            paths.update(str(p.relative_to(ROOT)) for p in (ROOT/'backend/tests').glob('test_full_report*.py'))
            source_manifest=[]
            for relative in sorted(paths):
                src=ROOT/relative;dest=packet/'code_snapshot'/relative;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,dest)
                source_manifest.append({'path':relative,'sha256':sha(dest),'matches_update236_main_file':relative in current['source_files']})
            write_json(packet/'code_snapshot/source_manifest.json',{'scope':'review excerpt, not standalone deployable app or release image','files':source_manifest})
            arch_doc(packet/'角色任务书.docx',pilot['samples'])
        else:
            finance_doc(packet/'角色任务书.docx',pilot['samples'],topics)
        files=[{'path':str(p.relative_to(packet)),'sha256':sha(p),'bytes':p.stat().st_size} for p in sorted(packet.rglob('*')) if p.is_file()]
        write_json(packet/'manifest.json',{'role':role,'version':'panxiao-expert-review-v1.5-r1','product_accepted':False,'sample_catalog':catalog,'files':files})
    # Keep one copy of shared staging to avoid redundant files outside deliverables.
    shutil.rmtree(common)
    write_json(OUT/'preparation-summary.json',scope)
    print(json.dumps({'output':str(OUT),'official_reports':40,'pages':6070,'field_targets':len(fields),'candidate_rows':len(rows),'quality_pages':len(quality),'topic_rows':len(reference),'manual_verdicts_filled':0,'new_model_calls':0},ensure_ascii=False))


if __name__=='__main__':
    main()
