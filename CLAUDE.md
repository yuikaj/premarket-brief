# CLAUDE.md — premarket-brief 项目上下文

> 美股每日盘前简报 agent。个人使用，每交易日开盘前产出一份带信心度、带反方观点的私人研究早报。
> 完整需求见 `premarket-brief-PRD.md`。本文件是快速上下文，每次有意义改动后更新。

---

## 进度表

| Phase | 内容 | 状态 |
|---|---|---|
| Phase 1 | 项目初始化 + 安全配置（.gitignore / .env / SQLite schema / watchlist.json） | ✅ 完成 |
| Phase 2 | 最小闭环 M0：读配置 → 1-2 只持仓抓隔夜新闻 → LLM 梳理 → 输出 HTML+MD | ✅ 完成 |
| Phase 2.5 | 防幻觉地基：渲染前结构硬约束 + 来源回链核验 + 域名黑名单（见偏差 #6） | ✅ 完成 |
| Phase 3 | 板块/主题分析 + 术语自动解释（名词解释节，受 explain_terms 控制） | ✅ 完成 |
| Phase 4 | 信心度与观点系统（倾向/信心/依据/反方 + 事实vs观点标注，stance 仅持仓） | ✅ 完成 |
| Phase 5 | 财报采集与解读（SEC EDGAR：识别 10-Q/10-K + XBRL 官方数字 + 通俗点评） | ✅ 完成 |
| Phase 6 | 半自动化（① 交易日判断 ✅ → ② launchd 定时备料 → ③ claude -p 全自动 → ④ 可选邮件） | 🚧 进行中 |
| Phase 7 | 调优迭代（① 分析镜头 lens ✅ → ② 校准回路 calibration 脚手架 ✅ → ③ 攒数据看命中率） | 🚧 进行中 |

---

## 与原始 PRD 的偏差记录

1. **watchlist.json 加入 .gitignore（安全加固）**
   - PRD 第 56–61 行的 .gitignore 示例只排除了 `.env` / `data/*.db` / `reports/`，**遗漏了 `watchlist.json`**。
   - 但 watchlist 含 `shares`（持股数）和 `cost_basis`（成本价），正是 PRD 反复强调"严禁推远程"的持仓隐私。
   - **改动**：真实 `config/watchlist.json` 进 .gitignore；提交 `config/watchlist.example.json` 模板（占位数据）。
   - **原因**：贯彻 PRD 的隐私第一原则，堵住示例配置的漏洞。

2. **Python 版本定为 3.9（而非未指定的 3.x）**
   - 机器默认 `python3` 是 3.6.8（过旧，不支持 `from __future__ import annotations`）。可用的较新解释器为 `python3.9`（3.9.21）。
   - **改动**：项目统一用 `python3.9`。代码用 `from __future__ import annotations`，使 `X | None` 类型注解以字符串形式存在，兼容 3.9。
   - **待办**：未来换 Apple Silicon 常开主机时，建议升级到 3.11+ 并改用 venv。

3. **watchlist 表先建不写**
   - PRD Phase 1 要求 schema 含 `watchlist` 表，但 PRD 第 104 行又说"起步用 watchlist.json，跑通后再迁 SQLite"。
   - **改动**：`watchlist` 表已建（预留迁移），但 MVP 阶段**唯一权威数据源是 `config/watchlist.json`**，该表暂不写入。

4. **交付格式：HTML 为主、不直接做 PDF（Phase 2 决策）**
   - 用户 audience 不愿装 Obsidian，但旧 Intel Mac + Python 3.9 上 PDF 库（weasyprint 等）原生依赖/中文字体易踩坑。
   - **改动**：主交付物为**带样式的 HTML**（浏览器双击即开、中文渲染完美、零三方依赖），Markdown 作内部存档。真要 PDF 时浏览器 ⌘P 或 Phase 6 邮件阶段再用无头浏览器转，不引入重型 PDF 库。

5. **LLM 分工架构（Phase 2 决策）：Claude 搜+写，Python 渲染落盘**
   - PRD 约束额度走订阅、不用 API key。**智能部分（联网搜新闻 + 通俗梳理）由 Claude 在会话内完成**，确定性部分（去重/渲染/落盘/存库）由 Python。
   - 二者用**草稿 JSON**（`data/brief_draft_YYYYMMDD.json`，已 gitignore）交接：Claude 填，`--render` 消费。

6. **防幻觉做成代码硬约束（Phase 2.5，用户强要求）—— `src/verify.py`**
   - 用户明确"幻觉必须是强约束"，不能只靠 Claude 自律。`save_report` 渲染前强制三道关：
     - **① 结构硬约束**（违反则**拒绝渲染**抛 `DraftValidationError`）：`kind` 只能 fact/opinion；`price_change` 须形如 `±x.x%` 或留空（杜绝随手编涨跌）；`overnight` 出现数字/金额的持仓**必须有 source**（事实可追溯）；source URL 必须合法。
     - **② 域名管控**（`config/source_blocklist.json`，可编辑，**三档双向**）：`blocked` 域名 → 拒绝渲染；`low_trust` → 允许但标"⚠低可信源"；`trusted`（Phase 7 新增）→ 标"✓可信源"正向徽章。**姿态 = default-allow + 双向声誉信号**：不在 trusted ≠ 被拒，未知源照样放行、靠回链核验背书（主防线是"验证"不是"声誉"，故不上重型白名单）。`trusted` 已种一线源（sec/reuters/bloomberg/cnbc/wsj/ft/ap/barrons/nasdaq）；blocked/low_trust 仍留空由用户按经验填。
     - **③ 来源回链核验**：用 urllib 抓每条 source；source 可带 `verify:["字面",...]`，命中页面才算"已核对"。徽章三档诚实区分——`✓已核对`(字面命中) / `✓可访问`(仅链接有效) / `⚠未核验`(403/超时/字面没找到)。
   - **关键教训**：核验**必须在代码里用浏览器 UA 抓**。GuruFocus 对 WebFetch 服务 UA 返回 403，但 urllib 带浏览器 UA 能 200——所以回链核验放 Python、不依赖 Claude 的 WebFetch。

7. **报告节序保持 PRD 原编号（Phase 3 决策）**
   - 模板五节中「四、财报日历」属 Phase 5。Phase 3 渲染「一、二、三、五」，**四暂缺**（三→五有小跳），换取 Phase 5 上线时不必重排号。已与用户确认接受。
   - 防幻觉同样套到**板块**：板块 logic/催化剂/标的动态带数字也必须有 source，走同一套 `verify.py`（避免板块成为幻觉后门）。
   - 草稿新增 `themes`（name/logic/catalysts_risks/movers/sources）和 `glossary`（term/plain）两段；`--plan` 现覆盖**全部持仓**（去掉 M0 的 `[:2]`）并列出板块。

8. **信心度与观点系统（Phase 4）——四要素做成硬约束，仅持仓**
   - 草稿持仓加 `stance`（direction/confidence/basis/counter），渲染为「倾向 ｜ 信心 🟡AI推测 / 依据 / 反方」。受 `settings.confidence_mode` 控制。
   - `verify.py` 强约束（违反拒绝渲染）：`direction` ∈ {偏多,偏空,中性观望}；`confidence` ∈ {高,中,低} 且**禁止百分比/数字概率**（PRD 4.2）；**有 stance 必须同时有 basis 和 counter**（PRD 4.1 铁律：每条倾向必附反方）。
   - `stance_present()`：全空脚手架视为"无倾向"跳过；**部分填写**仍会被校验（防半填）。
   - 信心 = 依据扎实度、非涨跌把握（写 basis/counter 时贯彻）。**板块不做 stance**（与用户确认，避免板块层过度推断）。

9. **财报采集与解读（Phase 5）——SEC EDGAR + XBRL 官方数字**
   - `src/edgar.py`：ticker→CIK（缓存 `data/company_tickers.json`）、`submissions` 查近 60 天 10-Q/10-K（+8-K 仅相关才进报告）、**`key_financials()` 取 XBRL `companyconcept` 的营收/净利/摊薄EPS + 去年同期算 YoY**。
   - **关键反幻觉设计**：财报数字**直接取 SEC 官方 XBRL 结构化数据、不经 LLM 改写**，Claude 只写数字外面的通俗解读。（验证：AMD XBRL 营收 +37.8% 与新闻面数字吻合。）
   - 草稿加 `earnings` 段（`--plan` 自动用 EDGAR 预填 form/日期/URL；summary/vs_expectations 由 Claude 填）。报告渲染「四、财报日历」节，补上之前留的空。
   - **合规**：所有 EDGAR 请求带 `.env` 的 `SEC_USER_AGENT`（`edgar.py` 内置极简 .env 读取，不引三方库）。
   - **再次印证 403 教训**：WebFetch 对 `sec.gov` 也 403——抓取/取数必须在 Python 里用合规 UA，不依赖 Claude 的 WebFetch。

10. **半自动化（Phase 6，进行中）**
    - **① 交易日判断（已完成）**：`src/trading_calendar.py` 算法生成 NYSE 假日（周末 + 固定假日落周末顺延 + MLK/总统日/阵亡/劳动/感恩等浮动假日 + Good Friday 用 computus 算复活节）。已对 2026 官方日历 10 个假日全部断言通过。`daily_brief.py --plan` 非交易日自动跳过（打印下一个交易日），`--force` 可覆盖。手动早上跑时靠它自动跳周末/假日（原 launchd 也用它，现已退役）。
    - **② 导航条（已完成）**：HTML 报告顶部加置顶吸附 nav，只列实际存在的节。
    - **②b launchd 定时备料（曾完成，2026-06-12 已退役）**：脚本仍在（`scripts/run_plan.sh` + `scripts/com.premarket-brief.plan.plist`，周一至五 06:00 弹通知跑 `--plan`），但**已 `launchctl unload` 卸载、并删除 `~/Library/LaunchAgents/` 里的副本**。退役原因见下条：用户权衡后选择"手动跑 + 放回 Documents 看着舒服"，而 launchd 与 Documents 不兼容。想恢复自动化时：把 `scripts/` 里的 plist 拷回 LaunchAgents 并 `launchctl load`（但需先解决 TCC，见下）。
    - **⚠ 关键路径变更史（务必读）**：项目位置反复过——(1) 原始在 `~/Documents/Projects/premarket-brief`；(2) 为上 launchd 曾迁到 `~/premarket-brief`（因 macOS TCC 把 `~/Documents`/`~/Desktop` 列为受保护目录，**launchd 后台进程无权访问**，报 `Operation not permitted`，python 跑 exit 126 / launchd 框架层 exit 78 + 日志全空）；(3) 2026-06-12 放弃自动化、搬回 Documents 手动跑；(4) **2026-06-25 用户重新要"每天定时自动跑 /brief"，再次搬出到 `~/premarket-brief`，并在 `~/Documents/Projects/premarket-brief` 建 symlink 入口（给 Finder 看，两全）。当前权威路径 = `/Users/jian227/premarket-brief`（真实目录，非 Documents）。** **⚠ symlink 陷阱（实测）**：plist/脚本里的路径**必须用真实路径**，绝不能写 Documents 下的 symlink——launchd 解析 symlink 仍要遍历 Documents、照样被 TCC 拦（exit 78）。交互式终端在 Documents 下不受拦，只有无人值守后台才拦。
    - **③ 全自动方案（2026-06-25 落地，6-28 两个 bug 修完才真正稳）**：**launchd 调 `claude -p "/brief"` headless** 本地无人值守跑完搜+写+渲染、走订阅、持仓不出本机。落地物：`scripts/run_brief.sh` + `scripts/com.premarket-brief.brief.plist`（**周一至五 08:50 PT**——2026-06-29 从 06:00 改到开盘后约 2h20m，为带上「开盘以来」盘中走势，见偏差 #13；已拷 `~/Library/LaunchAgents/` 并 load）。**关过验证**：搬出 Documents 后 TCC✓、鉴权✓（后台直接复用订阅登录态，无需 `setup-token`）；想停 `launchctl unload ~/Library/LaunchAgents/com.premarket-brief.brief.plist`。
      - **⚠ 踩坑一：`--allowedTools` 精确放行会卡死（已改用 `--dangerously-skip-permissions`）**。实测 6-26：launchd 06:00:00 准时触发，但那天 /brief 用了 allowlist 外的工具，headless 下**弹权限确认框、卡死 4 小时**（直到 10:01 用户点掉才完成）。allowlist 永远可能漏、漏一次冻一次，对定时任务是致命伤。改用 skip-permissions 保证绝不弹框。**隐私不破**：shares/cost_basis 从不外发，/brief 本就靠 WebSearch(含 ticker)+邮件送信息，此 flag 只是不再逐个弹框、不新增对外暴露面。
      - **⚠ 踩坑二：成功通知/自动开浏览器从不触发（文件名 bug，已修）**。`daily_brief.py` 产物是紧凑日期 `brief_YYYYMMDD.html`，但 `run_brief.sh` 原来去找带横杠的 `brief_YYYY-MM-DD.html`，永远"找不到"→ 不弹通知、不开浏览器、还误报"没找到报告"，让用户以为失败（其实报告早生成+已邮件投递）。已改 `run_brief.sh` 用 `$(date +%Y%m%d)`、并支持日期参数。
      - **行为提醒**：launchd 06:00 触发依赖机器醒着（用户 Mac 不睡眠只锁屏 → 正常 6 点跑）。最可靠的交付是**邮件**（不依赖 GUI 醒没醒）；通知+自动开浏览器是锦上添花。撞订阅 session limit 时会失败（用量上限，定时重置），属偶发非结构问题。
    - **④ 邮件投递（已落地，默认关闭）**：`src/mailer.py`（纯标准库 smtplib，复用 edgar.load_env 读 .env）。`--render` 在 `settings.delivery=email` 时把 HTML 报告作为 HTML 邮件发到 `settings.email`；失败只告警、不阻断（文件已落盘）。SMTP 凭据走 .env（`SMTP_HOST/PORT/USER/PASS/FROM`，Gmail 须用应用专用密码），已加进 .env.example。自检 `python3.9 src/mailer.py`（不发信、不显密码，只看 .env 读到没）。**⚠ 隐私**：这是报告（含持仓 ticker）**唯一离开本机的口子**——经邮件商中转、存收件箱；默认 `delivery=file` 关闭，由用户有意识开启，mailer 绝不自动启用。

---

11. **调优迭代（Phase 7，进行中）—— 分析镜头 + 校准回路**
    - **背景**：用户看到"蒸馏股神 skill"的风潮想优化项目。结论是**不照搬"人格 prompt"**（人格化最擅长生成无来源的笃定，正撞 verify.py 防幻觉红线），而是把股神框架做成**审视已有事实的镜头**、并补一台**自我打分的发动机**。两者都不破坏现有架构、不引依赖。
    - **① 分析镜头（lens，已落地，纯 markdown 零代码）**：`config/lenses.md` 四道镜头——护城河(巴菲特/芒格)/估值纪律(格雷厄姆)/趋势vs故事(德鲁肯米勒/利弗莫尔)/能力圈(林奇)。**铁律：只逼问已有事实、不生成新事实**，结论压进 `stance.basis/counter/confidence/direction`，说不清就标"中性观望"。`/brief` step 2 已要求写 stance 前先过这四道镜头。
    - **② 校准回路（calibration，已落地脚手架）**：`src/calibration.py` + `calibration` 表 + `/calibrate`。`--render` 时自动把每只持仓的 stance 快照进表(`snapshot_stances`，幂等、已打分的不覆盖)；约一周后该判断"到期可评"，`/calibrate` 在窗口里**联网查实际走势→标 对/错/平(带 move 来源)→`--score` 落库**；`--summary` 按信心档(高/中/低)算命中率(命中率=对/(对+错)，平与未定不计入)。`--plan` 末尾会提醒有几条到期可评。
    - **关键设计（贴合防幻觉）**：打分**半人工、靠真实价格走势**(不接付费行情源、不让模型凭印象判对错)；命中率样本 <~20 仅供参考。价值是**慢热**的——靠每天 render 自动攒快照，几周后命中率才有意义。已用 6/12 草稿回填 4 条 stance 作种子。
    - **防前视泄漏（评分窗口口径）**：用户敏锐指出"开盘后才出报告，预测会被 bias"。修正：`/calibrate` 评分**起点 = 做判断那一刻的价位（≈早报当天开盘/早报引用价），不是前一日收盘**——开盘后才跑时，做判断前已发生、被看到的那段涨跌**不算战绩**，只衡量"开口之后"的走势。这样无论哪天/多晚跑，校准都不掺水。created_at 已留快照时刻。
    - **定位（重要）**：本质**首先是 morning brief（让用户早上心里有数）**，校准只是旁挂的可选反馈刻度、非主菜——别让校准这条尾巴摇了早报这条狗。用户在 **US Pacific**。2026-06-29 起定时改到 **08:50 PT（开盘后约 2h20m）**，以便带上「开盘以来」盘中走势（用户要求，见偏差 #13）；`brief_time` 已改 `08:50 PT`。
    - **为何先做这两个**：用户 token 富裕、想把项目做"厚实"(深度/严谨)而非"虚胖"(堆功能)。镜头立刻让单篇更深，校准是长期"底气"发动机。token 主战场仍在"跑"(每天研究挖更深)，不在"建"。

12. **关注列表 watchlist 独立档（Phase 7）—— 持仓/关注/板块 三层**
    - 用户实际持仓 10 只 + 关注 15 只（具体标的只存本地 `config/watchlist.json`，不写进文档——ticker 组合本身就会暴露持仓）。原结构只有 holdings + themes，**新增第三档 `watchlist`**（与用户确认采用独立档，而非塞进 themes）。
    - **三层语义**：`holdings`=真持有 → 深度分析 + stance（倾向/信心/反方）+ 进校准回路；`watchlist`=只盯不持有 → **轻量隔夜扫描**（一句 `overnight` + sources，过同一套防幻觉，但**不给 stance、不进校准**）；`themes`=板块叙事。
    - **改动 6 处**：`config/watchlist.json`(+example) 加 `watchlist` 数组；`config_loader.py` 加 `WatchItem` dataclass + 解析（按 ticker 去重）；`daily_brief.py --plan` 列关注列表 + 写 skeleton(`{ticker,overnight,sources}`)；`report.py` 渲染「三、关注列表」节（**只渲染有 overnight 的，空的略过；全空显示"无显著动态"**）；`verify.py` 给 watchlist 套 figure→source 校验 + 来源核验；新增节后**节序重排为 一隔夜/二持仓/三关注列表/四板块/五财报/六名词**。
    - 关注档里有若干 ETF，其中现金管理类标了"关注利率非个股逻辑，不做个股判断"。shares/cost_basis 多数留 null（隐私可选，仅少数保留旧值）。

13. **盘中行情「开盘以来」+ 定时改 08:50（Phase 13，2026-06-29）—— `src/quotes.py`**
    - **需求**：用户要早报带上"每天开盘到 8:50 前的个股盘中信息"。两步：① 定时从 06:00 改 **08:50 PT**（开盘后约 2h20m，plist 5 个工作日的 Hour/Minute 改 8/50 并重载）；② 每只持仓/关注股显示**开盘以来涨跌**。
    - **数据源选型踩坑**：Stooq 已挂 JS 人机验证（404+JS 挑战页）、Yahoo chart API 429（要 crumb+cookie，对无人值守太脆）——**最终选 CNBC** `quote.cnbc.com/quote-html-webservice`（免 key、JSON、**竖线 `|`(%7C) 批量**一个请求取全部、纯 urllib+浏览器 UA）。逗号千分位价（'1,139.08'）要去逗号。
    - **防幻觉一致**：`quotes.py` 取 open/last 算 since-open%（=`(last-open)/open`），**真数字由 Python 注入草稿 `intraday` 字段、不经 LLM**（同 edgar/XBRL 思路）。`--plan` 注入，`report.py` 直接渲染（持仓+关注内联「开盘以来」行 + 关注列表底部"全部关注一览"紧凑行，HTML 涨绿跌红）。`/brief` 指令已告知 Claude **引用而非新编**这些数字。verify.py 不受影响（结构化字段，不进 figure→source 文本校验）。
    - **盘前 open=0 的语义**：未开盘时 CNBC `open=0.00`（当日还没开盘价）→ `quotes.py` 视为暂缺、渲染"盘中数据暂缺"。**8:50 跑时市场已开盘 2h20m、open 为真今开**，正常。约延迟 15 分钟（用户已接受），渲染处诚实标 `asof` 时间戳 + "来源 CNBC 行情（约延迟15分钟）"。
    - **待真机验证**：建于 6-29 盘前（open=0），渲染用假数据单测通过 + verify 零报错；真实 since-open 数字要等某个交易日 08:50 那班定时（或盘中手动 `--force`）跑出来才算活体确认。

## 关键文件速查表

| 路径 | 说明 |
|---|---|
| `premarket-brief-PRD.md` | 完整产品需求文档（权威需求来源） |
| `CLAUDE.md` | 本文件，项目快速上下文 |
| `.gitignore` | 安全前置：排除 .env / *.db / reports / 真实 watchlist.json |
| `.env.example` | 环境变量模板（提交版）。真实 `.env` 被忽略 |
| `config/watchlist.example.json` | watchlist 配置模板（提交版，占位数据） |
| `config/watchlist.json` | **真实持仓配置（被 .gitignore 排除，含隐私）** |
| `daily_brief.py` | **入口**。`--plan` 出研究清单+空草稿；`--render` 读草稿渲染落盘 |
| `src/db.py` | SQLite schema 初始化 + 连接助手。`python3.9 src/db.py` 建表 |
| `src/config_loader.py` | 读取/校验 watchlist.json（holdings/watchlist/themes/settings），返回 dataclass。`python3.9 src/config_loader.py` 自检 |
| `src/news_cache.py` | 新闻去重助手：hash(title\|url)，查/写 news_cache |
| `src/verify.py` | **防幻觉**：结构校验(assert_valid，含 stance 四要素) + 来源回链核验 + 域名管控 |
| `src/edgar.py` | **SEC EDGAR**：ticker→CIK、近期备案、XBRL 关键财务数字。`python3.9 src/edgar.py AAPL` 自检 |
| `config/lenses.md` | **分析镜头（Phase 7）**：护城河/估值/趋势vs故事/能力圈四道，写 stance 前过一遍。纯知识、可编辑 |
| `src/calibration.py` | **校准回路（Phase 7）**：render 时快照 stance、`--review`/`--score`/`--summary`/`--backfill`。`python3.9 src/calibration.py --summary` 看命中率 |
| `src/mailer.py` | **邮件投递（可选，默认关闭）**：smtplib 发 HTML 报告，凭据走 .env。`python3.9 src/mailer.py` 自检配置（不发信） |
| `src/trading_calendar.py` | **交易日判断**：算法生成 NYSE 假日。`python3.9 src/trading_calendar.py [日期]` 自检 |
| `scripts/run_brief.sh` | **★全自动入口（2026-06-25）**：封装 `claude -p "/brief"` 无头跑完整早报（--plan→搜新闻→render），由 launchd 调用、也可手动 `bash scripts/run_brief.sh [日期\|--force]`。路径用真实 `~/premarket-brief`，走订阅 |
| `scripts/com.premarket-brief.brief.plist` | **★launchd 全自动定时（2026-06-25 已 load）**：周一至五 **08:50 PT** 跑 run_brief.sh。已拷 `~/Library/LaunchAgents/`。停：`launchctl unload ~/Library/LaunchAgents/com.premarket-brief.brief.plist` |
| `src/quotes.py` | **盘中行情（开盘以来涨跌，Phase 13）**：从 CNBC 免 key 接口取 open/last，算 since-open%；`--plan` 注入草稿、报告渲染。`python3.9 src/quotes.py AAPL MSFT` 自检 |
| `scripts/run_plan.sh` | 旧·清晨只备料（跑 --plan + 弹通知）。**已被 run_brief.sh 取代**（那个只省 2 秒）。留作备份 |
| `scripts/com.premarket-brief.plan.plist` | 旧·只备料的 launchd 配置。**已退役**，仅留备份 |
| `config/source_blocklist.json` | 来源域名黑名单/低信任名单（提交版，用户自行增删） |
| `data/company_tickers.json` | EDGAR ticker→CIK 映射缓存（被忽略，自动下载） |
| `src/report.py` | 渲染 MD+HTML、落盘 reports/、写 reports 表、记缓存（渲染前先过 verify） |
| `data/brief_draft_*.json` | 早报草稿（Claude 填，被忽略，含 ticker=隐私） |
| `data/brief.db` | SQLite 库（被忽略）。表：reports / news_cache / watchlist |
| `reports/brief_*.{md,html}` | 报告输出（被忽略）。HTML 为主交付物 |

---

## 运行环境

- **Python**：`python3.9`（3.9.21）。⚠️ 系统默认 `python3` 是 3.6.8，**不要用**。
- **依赖**：截至 Phase 2 仍 **零三方依赖**，纯标准库（`sqlite3` / `json` / `dataclasses` / `pathlib` / `html` / `hashlib`）。新闻由 Claude 联网搜索提供（走订阅），不需新闻 API 库。
- **⚠ 项目根 = `/Users/jian227/premarket-brief`**（真实路径，**不是** Documents；Documents 下同名是 symlink 入口）。改文件、跑命令一律用真实路径，见偏差 #10。
- **跑一份早报 —— 推荐：在本项目窗口打 `/brief`**（slash command，`.claude/commands/brief.md`）。
  Claude 会全程在窗口里完成三步、用户不碰终端：`--plan` → 联网搜新闻按 verify.py 硬约束填草稿 → `--render` → 给出 HTML 路径 + 今日主线小结。
  支持 `/brief 2026-06-12`（补做某天）、`/brief --force`（非交易日强制）。不打 slash、直接说"跑今天的早报"等效。
- **全自动（2026-06-25 落地）**：launchd 每个交易日 **08:50 PT** 自动调 `claude -p "/brief"` 无头跑完整早报（`scripts/run_brief.sh`，走订阅、持仓不出本机）。手动补跑 `bash ~/premarket-brief/scripts/run_brief.sh`。见偏差 #10 ③、#13。
- **底层三步（slash 之外手动跑时）**：
  ```bash
  # 1) 出研究清单 + 空草稿（列出持仓 + 已缓存旧闻）。注意：--plan 打印的是"研究清单"，不写新闻进草稿
  python3.9 daily_brief.py --plan --date 2026-06-11
  # 2) ★关键★ Claude 联网搜每只持仓/板块的隔夜新闻，填好 data/brief_draft_YYYYMMDD.json —— 这步是"大脑"，
  #    不是命令、是叫 Claude 干活；跳过它直接 --render 只会得到空报告
  # 3) 渲染落盘 → reports/brief_YYYYMMDD.{html,md} + 写 DB（自动过 verify 校验 + 来源回链核验）
  python3.9 daily_brief.py --render --date 2026-06-11
  ```
- **其他命令**：
  ```bash
  python3.9 src/db.py              # 初始化/更新数据库 schema（幂等）
  python3.9 src/config_loader.py   # 校验 watchlist.json 配置
  cp config/watchlist.example.json config/watchlist.json   # 首次创建真实配置
  ```

---

## 数据库 schema（data/brief.db）

| 表 | 用途 | 关键列 |
|---|---|---|
| `reports` | 历史报告留存（模块 5.3） | report_date, content_md, verbosity, created_at |
| `news_cache` | 新闻去重缓存（模块 2.1） | content_hash(UNIQUE), subject, title, url, source, published_at |
| `watchlist` | 预留迁移表（MVP 不写入） | kind, payload(JSON), updated_at |
| `calibration` | 持仓 stance 快照 + 打分（Phase 7 校准回路） | report_date, ticker, direction, confidence, outcome(对/错/平), move |

---

## 已知问题 / 待决策

- **git 暂缓（由用户决定时机）**：当前目录尚非 git 仓库，**MVP 阶段不依赖 git**，现阶段数据纯本地、无泄露风险。`.gitignore` 已提前就位，将来一旦 `git init` 即自动生效。用户对 git 不熟，不要主动催促初始化；等用户明确想用时，再一步步带做（init → `git check-ignore config/watchlist.json data/brief.db .env` 验证隐私文件被忽略 → 首次提交）。
- **Python 3.6/3.9 并存**：所有命令须显式用 `python3.9`，避免误用 3.6。
- **昨日涨跌为尽力而为**：M0 不专门建行情模块；`price_change` 由 Claude 搜新闻时顺手填，拿不到则留空（模板优雅降级）。如需稳定行情，留待后续接免费行情源。
- **去重目前靠人/Claude**：`news_cache` 已落地（渲染时写入、`--plan` 时回显旧闻），但"搜索时跳过重复"这步由 Claude 看 `--plan` 输出判断，非代码强制。
- **核验徽章的含义边界**：`✓已核对` 才代表"声明的字面真在页面上"；`✓可访问` 只代表链接能打开（未声明 verify 字面）。给数字的 source 应尽量带 `verify:[...]` 字面，才拿得到"已核对"。`--render` 会对每条 source 发起网络抓取，离线时全部降级为 `⚠未核验`（不阻断出报告）。
- **域名名单**：`config/source_blocklist.json` 三档——blocked/low_trust 默认空（由用户按经验填，避免无依据贴标签）；trusted 已种 9 个一线/官方源，命中标"✓可信源"。机制 = 黑名单挡坏 + 信任名单加分（不当门槛），未知源不奖不罚、靠回链核验兜底。
- **⚠ SEC User-Agent 待填真实邮箱**：`.env` 现为占位 `your_email@example.com`。EDGAR 合规要求真实联系邮箱，正式使用前请改 `.env` 的 `SEC_USER_AGENT`（高频请求若用占位 UA 可能被限流）。
- **`company_tickers.json` 缓存不自动刷新**：首次下载后一直用缓存；新上市公司查不到 CIK 时，删该文件让其重下（或后续加定期刷新）。
- **市场预期数据未接入**：财报「关键数字 vs 预期」目前只给实际值 + YoY（XBRL 有），无免费的分析师一致预期源，`vs_expectations` 暂留空。
