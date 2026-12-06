---
目前完成的工作汇总：

已完成

1. 登录页语言选择及语言偏好联动。
- LoginView.vue 增加中文 / English 下拉框，保存界面和报告语言，重新配置 Google 按钮 locale；身份验证提交期间禁止切换，避免重复发起登录。
- settings.js 在英文界面强制使用 en-US 报告，修复旧的中文报告偏好覆盖英文选择；ChatCopilotView、分析 API 和公司财报问答使用一致语言设置。
- i18n.js 不再在英文缺词时回退中文，同步 HTML lang 和浏览器标题；英文语言列表使用英文名称。

2. 全站英文展示、图表和导出。
- frontend/plugins/localizedTemplates.js 在 Vue 编译阶段为固定文字、动态插值、提示属性和 v-html 加入展示翻译，不修改事件参数、表单值、证券代码、API 标识或存储数据。
- englishCopy.js、englishPresentation.js 复用中英词典并补充登录状态、行业、公司和常用研究文案。未知中文源文通过登录保护的 /api/v1/localization/english 批量翻译；长文分段，不切断数字、日期、代码和 URL。
- 动态翻译使用现有 LLM，缓存未命中会产生额外 token 费用。前后端有界内存缓存；源文翻译失败显示英文状态及重试，不以中文或未验证数值填充英文页面。
- 服务校验 JSON 结构、英文输出、数字多重集合及 URL/占位符保留。校验失败返回安全英文错误，不写回原始报告；数值校验并不证明所有语义翻译准确。
- 21 个 ECharts 组件的展示文字/formatter 结果随语言和翻译缓存更新，数值与字段键保持原样。
- Markdown、复制与 Excel 导出等待实际英文文本；打印等待页面翻译完成，避免导出加载占位符。历史报告原文不在数据库中重写。

3. 英文研究功能及 Prompt。
- bilingual_query.py 为已支持命令和常见证券名称提供确定性路由词汇；对意图分类、任务规划、技能、普通金融 Agent、layered runtime、股票搜索和官方报告意图解析接入。原始用户消息保留，操作确认要求不变。
- conversation_memory_service.py 支持 it / its / this company / this stock / this report 等英文指代。
- 专业 Agent、新手报告、四维/双维综合、LangGraph 和金融问答追加明确英文输出约束，覆盖标题、名称、新闻引用、术语、数字/期间/单位以及事实、分析、局限的边界。
- 财报 QA 分类、关键词匹配、检索向量和旧问答扩展支持英文金融术语；检索同时保留原英文与中文术语，避免损失英文材料的匹配能力。
- 此词汇表覆盖已测试的研究请求，不代表任意英文表达或未知公司英文名均已完成生产验证；无法解析的标的仍需主数据解析或用户提供股票代码。

4. 行业重复标签修复。
- industry_classification_service.list_industries 按市场/行业代码合并不同来源，优先 sw_2021_swsresearch 完整映射。
- listIndustries 与 IndustryHeatOverviewCard 增加前端去重防护；食品饮料、银行各显示一个标签，点击保留正确行业代码。
- 未删除数据库记录、有效行业或行业内股票；成分股列表不按行业代码折叠。

5. 验证及边界。
- 后端相关 18 个测试文件：441 passed，16 warnings，12.45 秒；新增英文/中文意图、规划、上下文、Prompt、财报检索、翻译契约/鉴权和行业去重用例 38 项。
- 前端全量：79 个文件、826 passed，17.10 秒；本次新增语言联动、Google locale、纯英文 DOM、动态翻译、导出等待、图表数值不变、分析/问答请求及行业去重等 12 项测试。
- 最终 npm run build 成功，977 modules，15.58 秒；保留既有 Vite CJS 弃用及大 chunk 提示。
- git diff --check 通过，23 个新增/修改 Python 文件 AST 语法检查通过。后端警告涉及既有弃用项和 AsyncMock 未等待。
- 已尝试隔离端口 3109 的浏览器验收，但浏览器控制连接失效，未取得可靠截图；组件 DOM 验证不等于真实浏览器/Google 登录验收。临时预览进程已停止。
- 未调用真实付费模型完成本轮翻译/完整分析，未向共享数据库写测试报告，未部署生产或执行数据库迁移；当前修改保留在本地工作区。

---
下一步：你需要操作

第一步：本地检查登录页。
- 若现有进程未自动重载，重启后端与前端；在 /login 选择 English，检查刷新后偏好保留，以及登录/异常文案和 Google 按钮语言。
- 新增 /api/v1/localization/english 需要后端加载最新路由；无需数据库迁移。

第二步：使用测试账户验收英文研究功能。
- 检查首页、行业、个股、财报、历史、Copilot 和导出；行业页食品饮料与银行应各一个标签。
- 可用请求：What is the stock price of 600519? / Compare CATL and BYD / Explain my latest report and the risks / Generate a full report for 600519。
- 真实动态翻译需要有效模型配置并可能计费；检查数字、单位、报告期、引用、操作确认和翻译失败重试，不能用本轮 mock 测试代替真实模型质量验收。

第三步：复跑检查。
- 项目根目录执行：env DATABASE_URL=postgresql+asyncpg://unit:unit@127.0.0.1:1/unit SECRET_KEY=unit-test-only-i18n-verification backend/.venv/bin/python -m pytest -q backend/tests/test_english_locale_parity.py。
- frontend 目录执行：npm test；npm run build。
- 当前实现与架构说明见 docs/i18n_implementation_notes.md 顶部更新；GitHub 推送及线上发布需按后续任务范围执行。
