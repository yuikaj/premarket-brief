---
description: 跑今天的美股盘前早报（--plan → 联网搜新闻填草稿 → --render），全程在本窗口完成
argument-hint: "[日期 YYYY-MM-DD] [--force]"
---

跑一份美股盘前早报。完整流程你全包，**不要让用户去终端敲命令**，三步都在本窗口用 Bash 工具完成：

1. **出清单 + 空草稿**：运行 `python3.9 daily_brief.py --plan $ARGUMENTS`
   - 非交易日会自动跳过并打印下一个交易日；用户若想强制出报告，命令里带 `--force`。
   - 不带日期参数则默认今天。

2. **搜新闻、填草稿**（这步是早报的"大脑"，必须你亲自做）：
   - 针对 `--plan` 列出的**每只持仓**和**每个板块**，用 WebSearch 搜隔夜/盘前新闻（避开 --plan 回显的"已缓存旧闻"，别重复）。
   - **写每只持仓的 `stance` 前，先读 `config/lenses.md`，用那四道分析镜头（护城河/估值纪律/趋势vs故事/能力圈）逐一过一遍已搜到的事实**，再据此写 `basis`/`counter`/`confidence`/`direction`。镜头只逼问已有事实、不生成新事实；说不清就把倾向压到"中性观望"、把风险写进 counter——宁可承认看不懂，不要编一个笃定。
   - 编辑 `data/brief_draft_<date>.json`，严格遵守 `src/verify.py` 的硬约束，否则会被拒绝渲染：
     - 持仓：`overnight`（隔夜动态）+ `stance`{`direction`∈偏多/偏空/中性观望, `confidence`∈高/中/低且**禁数字百分比**, `basis`, `counter` —— 有 stance 必须同时有 basis 和 counter} + `sources`[{title,url,source}]。
     - 关注列表（watchlist，只盯不持有）：每只**轻量**扫一句隔夜动态 `overnight` + `sources`，**不给 stance、不写 watch**；没有显著动态的就**留空**（渲染时会自动略过，无动态则整节显示"无显著动态"）。别为了填满而硬凑。
     - 板块：`logic` / `catalysts_risks` / `movers` + `sources`。
     - **任何带数字/金额的论述（持仓或板块）必须至少挂一条 source**，否则拒渲染。
     - `price_change` 须形如 `+1.2%`/`-3.7%` 或留空；`highlights[].kind` 只能 fact/opinion。
     - 名词解释 `glossary` 按需补，受 settings.explain_terms 控制。

3. **渲染落盘**：运行 `python3.9 daily_brief.py --render $ARGUMENTS`
   - 这一步会自动过 verify.py 结构校验 + 来源回链核验（抓每条 source 标 ✓已核对/✓可访问/⚠未核验）。

4. 把生成的 **HTML 路径**告诉用户，并用三五句话**口头小结今天的主线**（最强叙事、持仓里最该留意的一只）。

5. **校准提醒**：`--plan` 末尾若提示"有 N 条历史判断到期可评"，顺带告诉用户可以打 `/calibrate` 回头给那些旧判断打分（攒命中率，让早报越用越准）。不强制，提一句即可。

注意：本流程走订阅、持仓数据不出本机。$ARGUMENTS 可传日期（如 `2026-06-12`）和/或 `--force`。
