# AGENTS.md — 给在本仓库工作的 AI Agent 的协议

> 本文件是人与多个 Agent（Kimi Code / Kimi Work / 其他）协作的交接协议。
> 任何 Agent 接到本仓库任务时**先读本文档**，再动代码。

---

## 0. 仓库现状

- 版本见根目录 `VERSION`；变更历史见 `CHANGELOG.md`（最新条目与之保持一致，
  pre-push hook 强制）。动手前先读 `README.md` 与 `CHANGELOG.md` 顶部。
  v1.5.0 含一次 breaking change：框架键名去名化（「经方六经辨证」体系），
  接入方与解析层必须按新键名对齐。
- 测试必须全绿（数量随开发变化，不写死——KNOWN_ISSUES #19）。改动完成后运行：
  ```bash
  python3 -m pytest tests/ -q
  ```
  `tests/conftest.py` 的共享 fixture 强制隔离 HOME、模型环境和数据目录；
  新增测试必须使用临时数据与 mock，禁止依赖真实 `.env`、健康记录或外部模型。
- 设计哲学（不可违背）：
  - **诊断体系以《经方探源》为主、《中医诊断学》为辅**（2026-10-21 主人拍板）：
    辨证框架（三观→四证→六病/方证对应/红线）以探源为准绳；中诊只做
    舌象体征的词汇与量化层。新增词条/判据先标出处再入库
    （台账：`docs/VOCAB_PROVENANCE_2026-10-16.md`），不得伪托。
  - `src/` 核心模块（dimensions/indicators/record/observations/scoring/alerts/text_analysis/confidence/governance/retrieval）**仅用标准库**，
    不 import 任何 LLM SDK、不发起 HTTP 请求、不绑任何框架。
  - **未标定辅助模式（2026-10-27 主人定策）**：项目无法取得真实医学标定数据，
    照片体征判读交由用户自配置的视觉模型，welcome 与手册披露非诊断、模型误差和
    人工复核责任；不把医学数据集或医学人员签认作为当前辅助模式的交付前置。
    现有权重/总分/剂量规则仍是未验证经验规则，不得让模型自评充当医学真值。
    医学规则变更须由主人明确决定并写迁移；如未来具备独立标定材料，再按
    `docs/GOVERNANCE_2026-10-27.md` 校验，不能用结构校验或 AI 输出冒充医学批准。
  - 失败要**可诊断**（stderr 告警），不静默吞错；同时正常路径**零告警**。
  - 无遥测、无统计上报。

## 1. 当前任务：Web 前端层（全部 5 切片已合入）

`web/` 目录已建立，做**完整望诊工作流的 Web 入口**。需求经 16 轮决策锁定，
**不要再重新讨论以下条目**；发现硬伤（与代码现实矛盾）时按 §4 上报，不擅自推翻：

进度：切片 1（骨架 + 设置页）、2（记录列表 + 单日详情）、3（修正流）、
4（拍照向导）、5（趋势页 + 辨证报告）已合入 main。
切片规格见 2026-09-30 实现任务书（一日任务书，仅本地，不入库）。

### 产品形态
- 完整工作流在页面上走：拍照/上传（七部位：舌面/舌底/头面/目/耳/手/皮肤）→
  vision 模型识图 → 结构化记录 → 评分 → 辨证 LLM 出报告。
- 使用者是**从 GitHub clone 后自托管的陌生人**，各自配置自己的 LLM key。
  数据一律留本机。

### 技术栈（已定，勿更换）
- 后端 **Flask**（`web/requirements.txt` 独立声明，不污染核心库依赖）。
- 前端 **vanilla HTML/JS + 本地下载的 ECharts**，无 node 构建链。
  **所有 JS/CSS/字体必须 vendor 到本地**——目标环境是局域网，手机不一定能上外网 CDN。
- 视觉：**浅色主题 only**。方向 = 现代暖纸底卡片 + 中医点缀：
  暖纸色背景（`#faf7f1`）、宋体标题、朱砂点缀（`#b0442a`）、
  分数用「彩色徽章 + 进度条」双编码（0 正常绿 `#4d7c58` / 1-3 轻 `#9a7b2d` /
  4-6 中 `#b05e21` / 7-10 重 `#b0442a`）、印章式 logo。
  背景纹理用纯 CSS/SVG data-URI（如 feTurbulence 纸纹），零图片资源。
  （曾出过 4 版风格稿均不满意已废弃，不要沿旧方向，按上面文字规格做。）

### 页面清单
0. **使用前须知页**（`/welcome` 门禁）：GPL 许可 + 免责声明 + 自配模型影响
  三勾选确认，POST 得 cookie 后放行；v1.7.0 合入。
1. **记录列表**（首页）：日历/列表，当日覆盖维度与总分一眼可见。
2. **单日详情**（核心页）：六维观察 + 评分 + 原图对照 + 修正入口。
3. **趋势页**：ECharts 消费 `scripts/generate_weekly_report.py` 里
   `generate_weekly_report_data()` / `extract_tongue_metrics()` /
   `compute_dimension_deviation()` 的 dict 输出（纯函数可 import），
   **不要**服务端生成 matplotlib PNG。
4. **拍照向导**：分步向导（一步一个部位，承载拍摄纪律：舌底禁闪光灯等），
   每步可声明正常、跳过、拒绝或无法拍摄，均写入独立 `declarations`，不写假观察；
   danger_flags 触发时**拦截式提示**。
5. **设置页**：视觉 LLM（`VISION_*`）与辨证 LLM（新增 `LLM_*`）在线配置，
   写回 `.env`（唯一存储）；含连通性测试；首次启动未配置则跳转引导。
   非回环监听必须先设口令（`WEB_ADMIN_TOKEN`），否则拒绝启动。
   局域网在设置页通过 POST 验证后取得会话；未认证时设置页只读，
   记录、趋势和照片均不可读，口令不得放入 URL 或页面脚本。

### 关键语义
- **双模型均可选**（2026-10-23 起，设置页开关写回 .env）：
  - `VISION_DISABLED=1` → 拍照页进**手动录入模式**（全指标选项化录入，
    草稿状态 `manual`，记录打 `manual_entry` 审计；`photo_coverage` 只认
    真实识图）。skip 后改主意允许真实录入覆盖（真实值优先于声明）。
  - `LLM_DISABLED=1` → 详情页报告区改**本地规则速览**（`web/local_report.py`：
    体质格局/四证聚类/饮食宜忌/问诊优先，确定性聚类+项目内置规则映射，
    不读取当前知识库，不构成库内引用，非辨证结论）。
  - 模式语义：启用且配置齐全走模型；关闭走本地；未配置未关闭时，
    记录已有模型期内容照旧展示、全无则走本地。
  - 设置页表单用隐藏标记 `FORM_VISION/FORM_LLM` 识别来源（BASE_URL 被
    环境变量锁定时输入框 disabled 不提交，不能靠它判断表单）。
- **修正**：改观察值 → 自动重评分 → 覆盖保存，旧版自动备份到 `records/_backup/`，
  JSON 里打 `manually_corrected: true` + 时间戳。保存前必须复用
  `scripts/input_validator.py` 的 `validate_record()`。
- 记录形状有三种（A 中文键 / B `observations` / C 顶层英文键），
  `DailyRecord` 自动识别；**写回必须形状感知**（路径以 `src/indicators.py` 注册表为准）。
- 新记录推荐形状 B v2（`schema_version=2`）：`observation_meta` 保存采集来源/
  方式/raw/certainty/evidence/value，`declarations` 与观察分离，`derived_meta`
  随输入变化重算；无比例尺/未暴露只记 unknown，不计真实覆盖。
- 辨证报告存进记录 JSON（形状 A 的 `diagnosis` 约定）+
  记 `prompt_template_version`。
- 当日已有记录再走向导：给「补充未覆盖维度 / 重新分析（旧版自动备份）/ 取消」三选。
- 照片存 `records/photos/<日期>/<部位>.jpg`（不入 git），详情页展示原图供肉眼复核。
- 服务**默认绑 127.0.0.1**，显式开关才绑 0.0.0.0。
- 空库首次启动提供「载入示例数据」按钮（`tests/fixtures/2026-06-25_analysis.json`
  可作 demo，其 `formula` 是合成数据）。

## 2. 协作规则（多 Agent 共用本仓库）

1. **分支隔离**：每个任务一条分支，命名 `feat/…` / `fix/…` / `docs/…`，
   完成后合并回 main。**同一时刻只允许一个 Agent 在本工作区干活**；
   需要并行时用 `git worktree add ../tcm-<任务> -b <分支>`。
2. **动仓库前先** `git status -sb` + 读 `docs/KNOWN_ISSUES.md`，
   确认没有别人留下的半成品。
3. **声称完成的标准**：`pytest tests/ -q` 全绿 + 真实调用路径跑通
   （不是只编译/导入成功）。做不到的不要标完成。
4. **提交风格**跟随仓库历史：`fix(scope): 中文描述`（conventional commits）。
   只 commit 相关文件；`records/`、`charts/`、`.env` 永不在提交内。
5. **改了文档描述的行为，同步改文档**；新增已知问题要更新 `docs/KNOWN_ISSUES.md`
   （其维护约定见该文件附录）。
6. 不擅自升级核心库（`src/`）的对外契约；确需变更时先在 `docs/` 写清动机与迁移说明。
7. **一日任务书不入库**：跨 Agent 派工单（`docs/*_TASK_*.md`）只供本地使用，
   已入 gitignore；完成后由 CHANGELOG 吸收其实质内容。写任务书时在文首注明
   「仅本地使用，不要提交进 git」。

## 3. 常见坑（前人以身试法）

- v1.5.0 键名已换：按旧键名写代码会静默落空——先用 `DailyRecord` 的形状探测确认。
- 评分词表外的措辞在新 `assess*` 接口返回 `unknown`（旧 `score*` 为兼容仍返回 0）：
  接视觉模型的 prompt 必须使用 `src/indicators.py` 注册表的封闭词表
  （评分规则见 `src/scoring.py`），换模型必须重新标定。
- 新预警用 `src.alerts.evaluate_alert(s)` / `danger_flags_for()`：`screening` 不等于确诊，
  `unknown` 不等于 `not_triggered`；旧 `detect_danger()` 空列表不代表已排除。
- `.env` 严格按 UTF-8 读取（允许起始 BOM），引号与转义需读写一致；非法换行拒绝。
  完整读—改—写—回读使用线程/进程锁，知识库导入、重置与模式切换共用同一配置锁；锁文件 `.write.lock` 不入库。
  导入／重置入口自身也获取 `.env` 所在目录写锁，路由继续传 `env_lock`，旧直接调用同等保护。
  Windows 直接锁定空文件第 0 字节，不在加锁前写入初始化字节，避免多进程新鲜锁竞态。
  Web 每请求只取一次配置快照，禁止用 `os.environ + importlib.reload` 传模型配置；
  `VISION_BASE_URL` 必填，不再回退默认第三方端点。私有历史配置路径须显式 opt-in。
- 模型出站统一走 `web.safe_fetch`：仅 HTTP(S)、同源重定向、响应限量和总时限；
  已存 key 只在同源端点复用。测试 mock `web.safe_fetch.urlopen`，默认拒绝未 mock HTTP。
- 记录/草稿写回必须携带同次读取的文件版本，经 `io_utils` 条件写入/删除；
  多文件事务在同一 `write_lock` 中完成。版本冲突返回 409，不得裸 `os.replace`
  覆盖目标；详见 `docs/MIGRATION_2026-10-27_KNOWN21.md`。
- 问诊统一经 `DailyRecord.get_inquiry_answers()` 读取，契约总数为 17；观察写入复用
  `records_store.validate_field_value()`，正式清空用 `action=clear` 并留修正审计。
  识图异常类型/词表外值保留 `_raw` 并列 `_type_errors`，注记单独放 `_notes`；不得转成已确认观察。
  文本规范化走 `src/textnorm.py`，不对整串盲目 NFKC。详见 `docs/MIGRATION_2026-10-27_B14.md`。
- 医学安全校验必须覆盖 `DailyRecord.get_formula_material()` 的结构化方剂与报告段落；
  LOW 禁具体方剂，非 HIGH 禁具体剂量。Web 写入口不得按 emoji 过滤 errors；
  `records_store.validate_candidate()` 传入 `previous_raw`，只阻断本次新增错误，存量错误转 warning。
  A/B 混合 `danger_flags` 读取取并集但写入校验拒绝。详见 `docs/MIGRATION_2026-10-28_B13.md`。
- 红线裁决统一走 `src/danger_review.py`：`danger_token` 绑定当前触发与证据，
  首次/过期确认返回 409；`dismiss` 不等于 `not_triggered`，`clear` 只在证据消失时追加。
  merge 不允许 dismiss 未触及旧项；裁决历史纳入报告指纹。详见 `docs/MIGRATION_2026-10-28_B15.md`。
- 恢复只走当前代 pristine 与 restore 安全备份，不按本地时间选最早备份；报告保留。
  上传必须经 `photo_store` 清洗并暂存，提交成功才转正并备份旧图，禁止直接 `file.save` 覆盖。
  `/wizard/submit` 只经 `web/wizard_submission.py` 的 `submit_wizard()` 进入提交事务，路由仅鉴权、
  解析与映射；危险第二次确认重新读取和组装，不复用准备对象。提交异常按保存的原始字节与版本
  补偿记录、草稿、照片及本事务登记且未被引用的快照；预期 `ValueError` 先补偿再转换，竞争版本
  不得覆盖，补偿失败必须明确诊断。记录／草稿／照片任一补偿失败时，本事务 pristine 与 wizard
  快照及索引全部保留，不再清理。不得宣称跨目录 ACID、断电或进程强杀后的自动恢复。
  普通备份按每日 20 份保留，删除必须管理员 POST `confirm=DELETE`，同时清理关联数据。
  锁按目录生效，不能嵌套不同目录写锁；跨目录提交要可回滚。详见 `docs/MIGRATION_2026-10-28_B16.md`。
- 知识库检索用户输入必须走 `retrieve()`（内部 re.escape）；`search()` 吃原始正则。
  KB_ROOT/词典与索引缓存共用归一化路径；RAG 低分噪声不返回，AND 按真实文件复核。
  选档统一走 `src/daily_files.py`，副本与特殊路径共用 scandir；首页限量摘要、月历
  复用按文件签名失效的缓存。week_id 用滚动窗口起止日期，正常 0 不等于无观测。
  详见 `docs/MIGRATION_2026-10-28_B17.md`。
- 前端请求须检查 HTTP/JSON/重定向并显示失败；设置开关走 `/settings/toggle`，不携带
  整张表单。上传回调固定发起部位，识图与提交有在途锁；warnings 用 sessionStorage
  一次性传入详情页。问诊再次点击已选项只撤销该题。窄屏轨道保持 minmax(0,1fr)，
  ECharts 随窗口 resize；原生 dialog 不加冗余角色/手工焦点陷阱。
- `TCM_TIMEZONE` 由 `web/time_utils.py` 用 ZoneInfo 解析；Web 从当前配置快照传入写入口，
  新时间戳带偏移。向导 POST 固定草稿日期，仅恢复已存在且不超过一天的草稿；提交按
  草稿日期。连续记录从今天/昨天起算并排除未来日期。详见 `docs/MIGRATION_2026-11-03_B18.md`。
- Web 模块统一使用顶层导入（`import records_store` / `from safe_fetch import …`），
  禁止混用 `web.records_store` / `from web import …`，避免双模块实例导致 mock、缓存和配置分叉。
  `lifecycle_store.py` 仅属于 Web 层，路径为 `web/lifecycle_store.py`。
  知识库路由在 `web/kb_routes.py`；候选检索在 `web/kb_evidence.py`；统一视图生命周期在
  `web/kb_view.py`；报告生成在 `web/report_store.py`；`web/trends_store.py` 只保留周报实现和兼容转发。
- 请求门禁集中在 `web/request_security.py` 的 `register_request_security()`；`create_app()` 保留
  `security_guard → require_boot_ack` 注册顺序，并接回 `is_local`、`has_admin_session`、
  `has_valid_admin_token`、`admin_allowed` 四个谓词，保持回环／会话／口令的惰性短路。
  内部按 Host、写来源、welcome、远程私有访问四段固定策略组织，`lan_ip=lambda: _lan_ip()` 延迟解析。
  公开文档和静态资源也只豁免 welcome 与管理认证；Origin 优先于 Referer，`Origin:null` 仅配
  `Sec-Fetch-Site:same-origin` 接受，缺少两者时仅凭请求体口令不得放行。
- Web 所有请求先校验 Host；写请求要求与当前请求同源，或凭有效会话兼容传统浏览器；
  `/welcome` POST 测试需加 `Origin: http://localhost`。局域网口令只走
  `/settings/login` POST，勿放入 URL/JS；非回环无口令配置必须拒绝。
  管理会话仅在登录成功后签发，自签发起固定 86400 秒过期且访问不续期；`web/admin_sessions.py`
  以线程锁保护内存签发、过期、轮换、注销与容量淘汰，最多 32 项，先清过期再淘汰最早签发项。
  非回环重新登录必须验证本次口令，成功后只撤销当前旧令牌；其他携带正确口令的请求不隐式签发。
  `/settings/logout` 仅注销当前设备，幂等清除同 Path Cookie 并返回成功提示；完成 welcome 后，
  无会话或过期会话也可进入。Cookie 固定 `Max-Age=86400`、`Path=/`、HttpOnly、SameSite=Strict，
  HTTPS 加 Secure；welcome 的 `boot_ack` 与管理会话分离，进程重启仍会清空全部会话。
- 视觉端点 temperature 有服务端下限（如 DashScope 钳到 0.6），传 0 ≠ 确定性输出。
- 部署使用 `web/server.py` 的 Waitress（8 线程、64 连接、通道超时 300 秒、backlog 32）；
  依赖只在 `web/requirements.txt` 声明，不污染核心库。辨证报告只经
  `report_store.generate_and_store_report()`，生产路由直接传同次请求物化的配置字典；旧 callable、
  三元组、`kb_references` 与 `trends_store` 转发兼容。可选 `llm_chat` 仅作测试注入，默认在调用时解析
  `llm_client.chat`。私有阶段保存同路径记录／版本、配置、证据与模型调用快照；同日非阻塞去重，
  忙时 409、finally 释放，模型期间不持任何目录写锁。最终按最初版本条件写回，提交冲突仍由全局
  处理器映射 409。非法日期必须在选档、读取、配置和模型调用前经 `date_utils.parse_date()` 拒绝，
  返回“记录解析失败”，不得执行配置、模型、备份或隔离；合法文件名与内部日期不一致仍告警并按文件名读取。
  只有取得非空白原文后的校验拒绝进入有界隔离；网络失败、空原文、截断与冲突不隔离。
  固定日期的真实路由测试须通过 `time_utils.today` 注入与测试记录一致的应用时钟，不得放宽生产草稿恢复窗口。
  不得擅自增加模型结束后的知识库指纹复核，也不得把备份来源改成最初记录字节。
- 知识库已公私分离：原内容完整保留在仓库外的私有目录，公开仓仅保留配置说明。
  通过 `TCM_KB_ROOT` 指向有权使用的目录；测试只用 `tests/fixtures/knowledge_base/` 合成资料，
  不依赖私有副本。公开历史按 F90 接受并登记，不重写、不 force push；远端可见性另行处理。
  图片按主人决定保留现版，不强制 AI 标识/C2PA。分离迁移见
  `docs/MIGRATION_2026-11-03_KB_SPLIT.md`，逐项闭环见 `docs/REVIEW_CLOSURE_2026-11-03.md`。
- 知识库分 `constitution`（中医体质辨证）、`diet`（食疗）、`formula`（方剂）三类。
  专用变量分别为 `TCM_KB_CONSTITUTION_ROOT`、`TCM_KB_DIET_ROOT`、`TCM_KB_FORMULA_ROOT`，
  新 clone 默认不读取外部旧库，程序管理的 `private_kb/` 副本自动启用；
  `TCM_KB_STRICT_CATEGORIES=1` 禁止综合回退，默认关闭。分类 ZIP 必须含 `kb.yaml`（`schema_version: 1`、匹配 `category`），
  导入只覆盖 `<TCM_DATA_ROOT>/private_kb/<类别>/`，**严禁移动、覆盖或删除其他类别或外部原库**。
  设置页保留三类专用知识库在综合库之前的顺序，作为未来按功能分级交付的界面基架；
  三类放入默认折叠的「子知识库」分组，展开后可分别导入、更新和重置，不折叠为综合包的附属。
  整组开关位于 `<details>` 外的分组标题右侧，折叠时必须可见可点击；严格分类模式在分组内，
  综合导入位于子知识库分组之后，标题可独立折叠，开关固定在折叠头右侧；个人自建以综合包为默认路线，
  专用包用于按类独立维护。设置页只保留必要操作提示，目录与清单以 `docs/KB_AUTHORING.md` 为准。
  整组、体质、食疗、方剂和综合库共五个独立开关，分别写 `TCM_KB_CATEGORIES_DISABLED`、
  三个既有类别停用键及 `TCM_KB_COMPOSITE_DISABLED`，统一走 `/settings/toggle`。整组关闭暂停
  三个子库及综合回退，但不覆盖各子库自身选择；综合开关只暂停综合根及分类回退，不影响独立专用根。
  开关只控制检索、模型报告、本地速览及旧报告有效来源判断，不删除文件；严格模式不与整组混用。
  综合包用 `diagnostics/`、`diet-lifestyle/`、`formulas/` 区分三类，`kb.yaml` 可省略，提供时为 `category: composite`。
  `composite` 导入仍写 `TCM_KB_ROOT`，替换综合副本时保留分类子目录，拒绝保留目录名，成功后刷新页面同步回退状态。
  导入只解除本类自身停用，不自动开启整组或改变其他类别。导入与重置共享 `kb_config_tx._KbTransaction`，
  在任何正式目录移动前检查管理父目录及目标链接、读取原始配置，并在临时副本预写 `expected_after`；
  正式只写本类 ROOT 与 DISABLED。回滚仅在当前等于原始或本轮预期内容时恢复，非追加竞争修改不得覆盖；
  配置与目录分别补偿并汇总诊断，任何失败保留 backup／failed／preserve。备份替换自身也进入同一回滚：
  backup 不存在且 final 原样存在时不误报竞争，backup 存在而 final 缺失时移回，双方同时存在且所有权不明时
  保留双方并报冲突；新根 active 时仍先 final→failed 再恢复旧副本。恢复成功清理本事务暂存，失败保留诊断。
  分类操作同时失效本类根和 `<data_root>/private_kb` 父管理根缓存。配置验证与缓存成功后才提交；提交后清理失败只告警并保留路径，
  不把已生效操作报告为整体失败，不宣称 `.env` 与目录 ACID 或崩溃自动恢复。
  自建选书指南为 `docs/kb-guide.md` 与同步的 `docs/kb-guide.html`，主线是选择著作资料、参考开发样本搭配、
  确认电子版与许可，再把著作电子版和 `docs/KB_AUTHORING.md` 交给 AI 生成一个综合 ZIP，人工复核后导入。
  指南不重复目录树、字段、命令或分阶段提示词，技术细节由规范承担；公开样本可写《中医诊断学》和
  ZYYXH/T 157-2009，其他资料只称方剂、经方类著作，不写“只公开”“不列书名”等刻意隐藏表述。
  `KB_AUTHORING.md` 必须自包含 ZIP 根目录与路径限制、词典精确语义、检索友好的正文组织、AI 取材与安全边界、
  非医学最小示例和交付检查，不得只覆盖导入格式而遗漏生成后的归类、检索与核验要求。
  经固定 `/kb-guide/` 路由复用 `guide_doc` 门禁豁免，设置页知识库卡片右上角必须保留新标签入口。
  公开规范下载固定为 `/kb-authoring.md`，复用公开文档门禁豁免，以附件返回本机 `docs/KB_AUTHORING.md`；
  设置页、指南顶部及交给 AI 的段落必须保留本机下载入口，不得只留 GitHub 地址或要求用户自行找文件。
  welcome 免责声明须覆盖自建资料的许可、准确性、人工复核责任及候选不等于实际引用，
  仍维持三勾选。自建格式见 `docs/KB_AUTHORING.md`；自定义内容只影响检索与候选参考，不改医学规则、不是训练。
- 分类重置只处理 `<TCM_DATA_ROOT>/private_kb/<类别>/`，禁止按当前配置根删除外部目录。
  `TCM_KB_<类别>_DISABLED=1` 优先于综合回退，重置后对应信息不可显示。每次新 ZIP 完整校验后
  重置本类旧副本并清除停用；配置恢复只针对本轮预期写入，非协作竞争修改保留并报冲突，
  配置与目录补偿失败保留全部恢复材料。重置备份只放 `.kb-reset-backup-*`，不得提交。
- Web 报告必须从同次 `cfg` 快照显式传递各类根，统一经 `inspect_kb_categories()` 获取状态；
  报告保存 `kb_categories` 及兼容字段，旧报告任一类根/版本变化触发过期；新外置报告按后述用途指纹处理。`kb_refs` 只是候选参考，
  不等于模型实际引用。缺体质库隐藏体质/辨证内容，缺食疗库隐藏饮食，缺方剂库隐藏方药及
  完整方药报告；即使旧记录已有内容也不得绕过。缺方剂时的方名/剂量、缺体质的结构化辨证输出
  还须写入前拒绝，不能只靠 prompt；新报告的模型食疗字段一律忽略。本地速览使用内置规则计算，但只有
  对应类别 `ready` 才展示。无库/无命中/失败必须在模型输入和页面披露。
  类别未配置或停用时状态根为空，不得把被忽略的外部旧根显示为当前目录。
  默认报告与独立饮食视图经 `kb_evidence.retrieve_record_evidence()` 按 `purpose="report"`／`"diet"` 装配用途参数，再调用既有 `_kb_references_unified()`；报告先结算含饮食根的全局预算再过滤饮食候选，饮食保留有序体质锚词、`domain="diet"` 与 `2n` 上限。旧注入回调签名、私有检索函数、缓存及原始正则接口不变；显式自定义 `kb_references` 必须原样保留并走原分类路径。
  共享综合根须在检索前剔除未启用类别。三类齐全时，未按专类目录组织的综合资料标为 `composite` 通用候选，不冒称体质；缺类时无法确定归属的资料明确报错。专用根任意目录按声明类别处理。
  标准三类目录下，三类齐全须与综合库结果一致，双模块须与源库对应子集一致；缺类不得把该类证据送入模型。统一视图不得静默覆盖同路径冲突文件。相同内容的重复路径按标准目录保持综合根归属，普通目录保留首个确定性归属。每类保存的 `refs` 只含本类候选，通用候选单独进入模型输入。
  统一视图构建与检索共用 `list_kb_files()`，只排除精确 `README.md` 文件或目录；合并别名通过 `syn_map` 直接传给 `retrieve()`，不得重写临时 YAML。文件内容或路径类型冲突必须明确报错。
  受管视图在 `web/kb_view.py`，缓存位于 `<TCM_DATA_ROOT>/cache/kb-unified/`，是可删除重建的派生数据，不得提交。键包含类别、规范根、路径及内容哈希；清单另存已发布正文哈希，加载复核，损坏重建前必须失效同路径文件行与 RAG 缓存。构建与原子发布在缓存根写锁内，检索在锁外。默认保留 8 个近期视图，超出先失效本进程缓存，目录经过 1 小时保护期才删除。启动及后续缓存操作只清理系统标记内可识别暂存，不得触碰源库、ZIP 或无关文件。缓存与源根重叠时回退一次性视图，退出必须清理本临时根缓存。视图语义变化须提升 `_VIEW_SCHEMA`。
  各类完整路径统一放入“技术详情”折叠区，默认只展示状态与可检索 Markdown 数。
  2026-11-25 起详情页显示可选年龄段，旧记录通过 `/record/<date>/age-band` 和
  `records_store.update_age_band()` 只修改顶层 `context.age_band`，复用同次文件版本、备份和审计；
  其他上下文不得借此新增到模型输入。
  2026-11-30 起饮食建议由 `web/diet_view.py` 从当前有效国标体质评估和当前食疗库实时生成；仅正式 `completed`
  且校验通过的评估进入，平和质接受“是／基本是”，偏颇体质接受“是／倾向是”。当前检索到且 `selectable`
  的候选全部由 `diet_control.candidate_to_advice()` 从同条原文组装并按体质分组，不让 LLM 选择，不新增医学排序。
  原则必须有正文，具体方案必须有制法和用法；不完整项只进入折叠的中性候选区。独立卡片紧跟体质评估，完成评估返回
  `#constitution-diet`；普通 GET 不调用模型、不写记录、不创建备份、不写失败隔离，也不新增饮食快照。
  体质评估弹窗标题右侧保留真实文字“关闭”按钮，按钮与原生 `cancel` 共用 `dismissConstitution()`；合法 `returnDate`
  返回来源记录 `#constitution-assessment`，缺失或非法日期仅关闭并留在向导，焦点回到 `#constitution-open`。
  关闭不调用完成、不清除已保存草稿或写正式记录；busy 时按钮禁用且 Esc 不关闭，请求完成后恢复。完成仍独立调用
  `action="complete"` 并返回 `#constitution-diet`。不新增 backdrop 关闭、冗余 ARIA 角色或手工焦点陷阱。
  新辨证报告保存 `diet_external=True`，不请求或保存旧食疗字段，模型返回的这些字段在校验前忽略。食疗库变化不使
  新报告过期；体质和方证类别保存 `report_revision`，共享综合根只纳入当前报告用途所需领域、通用文件与别名词典，
  专用根仍完整纳入。缺新指纹不得回退旧整根豁免。外置校验固定要求保存与当前的 `constitution`／`formula`
  均为字典且含合法 `report_revision`；空字典、缺类别或类型错误均报“报告知识库指纹无效”。
  旧 `controlled-v1`、`controlled-v2` 和无 `diet_mode` 的报告
  不重写、不迁移，过期判断沿用旧规则；页面不重复渲染其旧食疗区。同源校验函数保留供兼容与独立视图使用。
  记录页方药块从“方剂建议”起按原顺序搬移现有 DOM 节点，到下一个 `H3`／`H4` 主章节停止；
  混合 `P`／`UL`／`OL`／`BLOCKQUOTE`／`TABLE`／`HR` 均须保留，剂量与煎服升格逻辑不变，不改 Markdown。
  饮食卡以 `short_name` 为标题，显示类型徽标与 `result_label`，原始判定留在 `title`；每卡底部默认关闭的
  `details.diet-source` 展示同源 `full_name` 与路径行号。日常和药膳均显示 `purpose`（缺省为“资料未载明”），
  项目边界使用 `boundary`，药材警示只显示一次 `safety_note`，不与 `note` 重复渲染。
  报告生成成功后统一用 `history.replaceState()` 写入 `#record-report` 再显式刷新，并将本次历史项的
  `scrollRestoration` 设为 `manual`；加载后按报告卡绝对位置滚动。不得仅赋同路径哈希（不会刷新），其他功能刷新不受影响。
  `web/report_failures.py` 的失败原文只进入 `records/_report_failures/`，私有、有界、原子写入且不得提交；
  单份最多 200,000 字符、每日最多 5 份，敏感标记拒存，不保存密钥。真实模型重试须另行授权。
  B25 部署验收与配置并发修复见 `docs/MIGRATION_2026-11-04_B25.md`；B26–B29 检索与缓存修复见 `docs/MIGRATION_2026-11-04_B26.md`、`docs/MIGRATION_2026-11-04_B27.md`、`docs/MIGRATION_2026-11-04_B28.md`、`docs/MIGRATION_2026-11-04_B29.md`。

## 4. 与「另一个 Agent」的交接方式

- 跨 Agent 的长期决策**落盘到 `docs/`，不落对话**。对话记忆只属于单个 Agent。
- 发现协议与现实矛盾（本文档写错了、需求与代码冲突）：
  在本文件对应小节末尾加「⚠ 待裁决」标注并写明证据，不要静默按错的做。
