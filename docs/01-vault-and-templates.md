# 库目录结构与笔记模板

目标：用本地 Obsidian 库当唯一知识库，事件、公司、持仓、产业链都是 Markdown。字段名用英文，方便 Dataview / Full Calendar / 脚本解析；正文用中文。

把 `vault-template/` 放进 Obsidian 库。本机库已经在：

`/Users/rango/EventVault`

## 推荐目录

```
EventVault/
  00-Inbox/                 # 原始材料。抓取角色只写到这里
  System/
    agents.yaml             # 三个 AI 角色的提供方和模型，密钥不写在这里
    sources.yaml            # 常备信息源。每一类只留一个
  Events/                   # 已分析的事件笔记，按年/月分文件夹
    2026/
      11/
        2026-11-24-orcl-tencent-compute.md
  Companies/                # 一标的一页，被事件反向引用
  Chains/                   # 一持仓一页产业链：上游、下游、竞争对手
    TSM.md                  # 示范页
  Holdings/
    holdings-map.md         # 持仓/观察映射：哪些是持仓，哪些只是传导链上的相关方
  Watchlists/
    watchlist.yaml          # 脚本读取的观察列表（占位，先这几只）
    watchlist.md            # 给人看的同一份列表
  Templates/                # Obsidian 核心模板
    Event.md
    Company.md
    Chain.md
    Holdings-Map.md
  Queries/
    timeline.md             # 时间线主页：Dataview + Full Calendar 用法
  Attachments/              # 截图、PDF、原文
```

不要另建数据库。需要检索、过滤、日历，全部靠这些文件夹和 YAML 头信息。

## 事件笔记头信息（必用这套字段）

模板：`vault-template/Templates/Event.md`

| 字段 | 类型 | 说明 |
|------|------|------|
| `type` | `event` | 固定值，供 Dataview 过滤 |
| `title` | 文本 | 日历和列表上显示的标题 |
| `date` | `YYYY-MM-DD` | **Full Calendar 的日期字段**，取事件发生日或首次公开日 |
| `allDay` | `true` | 新闻类事件按全天处理，避免时区错位 |
| `tickers` | 列表 | 受影响的观察标的，用交易所代码，如 `TSM` 而不是 TSMC。全局事件可以留空 |
| `scope` | 单值 | `market` 全书（议息、战争、选举）/ `industry` 一个行业或一条持仓产业链 / `company` 点名的公司 |
| `industries` | 列表 | `scope: industry` 时填写，用词和公司页 `sector` 一致，如 `Semiconductors` |
| `event_type` | 单值 | `earnings` / `product` / `legal` / `mna` / `policy` / `election` / `conflict` / `geopol` / `management` / `other` |
| `status` | 单值 | `open` 跟踪中 / `watching` 观察 / `closed` 已结束。改成 `closed` 由人来做，日期过了只出现在待办里 |
| `severity` | 单值 | `low` / `medium` / `high` / `critical` |
| `impact_direction` | 单值 | `bullish` / `bearish` / `mixed` / `unclear` |
| `horizon` | 单值 | 影响落在多远的经营上：`immediate` / `short` / `medium` / `long`。这不是笔记截止日期 |
| `review_on` | `YYYY-MM-DD` | 下次必须重读这条笔记的日期 |
| `valid_until` | 日期或空 | 硬性截止。空字符串表示没有自然结束日 |
| `valid_basis` | 文本 | 一句人话：为什么是这个窗口 |
| `validity_judgment` | 单值 | `default` 用了种类默认窗口 / `editor` 编辑模型写了窗口 / `pending` 等待审核 / `grok` 审核已给出窗口 / `needs_human` 交给人 |
| `judged_by` | 文本 | 做出有效期判断的审核模型 id。还没审核则空 |
| `review_notes` | 文本 | 审核意见，一句 |
| `second_order` | 布尔 | 是否包含二级或更远传导。写出 `chain_hits` 时脚本会标成 `true` |
| `related_companies` | 列表 | 传导链上但未必在观察列表里的公司（如腾讯、英特尔） |
| `chains` | 列表 | 被这条新闻碰到的持仓代码，对应 `Chains/<代码>.md` |
| `chain_nodes` | 列表 | 新闻落到的产业链节点名称 |
| `chain_hits` | 对象列表 | `holding`、`role`（`upstream` / `downstream` / `competitor`）、`node`、`path` |
| `scenarios` | 对象列表 | 互斥分支：`id`、`label`、`confidence`（这一支的把握）、`knock_on`、`tickers`。没有分支则留空 |
| `source` | 文本 | `System/sources.yaml` 里的来源 id。名单外的材料标成原文里的名字 |
| `source_name` | 文本 | 来源的显示名 |
| `source_tier` | 单值 | `primary` 原始文件 / `wire` 通讯社 / `unverified` 名单之外 |
| `also_reported_by` | 列表 | 同一件事的其他来源，不再各写一条事件 |
| `source_url` | 文本 | 原文链接 |
| `confidence` | 单值 | `low` / `medium` / `high`（对事实与传导判断的把握） |
| `analyzed` | `YYYY-MM-DD` | 脚本或人工分析日期 |
| `model` | 文本 | 所用模型名；纯人工则写 `manual` |
| `tags` | 列表 | 至少含 `event` |

## 有效期

`date` 是事情发生的那天，`horizon` 是影响看多远，`scope` 是打到全书、一个行业，还是个别公司。`review_on` / `valid_until` 决定这条笔记还算不算数。有自然截止的填两个日期；选举跟原文里的节点；战争只设复核日。

信息源不按目录全开。`Watchlists/watchlist.yaml` 里的观察、持仓和 `themes`，加上持仓公司的 `Chains/`，决定最少要打开哪些。说明在 `vault-template/System/sources.md`。

| 种类 | `event_type` | 默认复核 | 硬性截止 |
|------|----------------|----------|----------|
| 财报 | `earnings` | 7 天 | 21 天。原文写了下一次财报日，就用那一天 |
| 产品 | `product` | 30 天 | 90 天 |
| 并购 | `mna` | 21 天 | 180 天，或原文里的交割日 |
| 人事 | `management` | 14 天 | 60 天 |
| 诉讼 | `legal` | 30 天 | 不设，按节点复核 |
| 政策 | `policy` | 30 天 | 不设，除非原文有生效日或到期日 |
| 选举（含中期选举） | `election` | 14 天，或下一个已知节点 | 不设。投票、认证、就职日写明了才填。选举之后的立法另记一条 |
| 战争 | `conflict` | 14 天 | 不设。停火日或明确期限写明了才填。阶段变了就关闭或另记 |
| 制裁等地缘 | `geopol` | 21 天 | 不设，除非原文有到期日 |
| 其他 | `other` | 14 天 | 不设 |

脚本在模型没给合法日期时套用上表。模型写了投票日、停火日、下次财报日，就保留模型的日期。`valid_basis` 空着时用该种类的默认一句。

日常只看时间线的三节，或在脚本目录运行 `python3 analyze_event.py --review`（只读文件，不调用模型）：

- **待复核**：`review_on` 已到。把日期往后推，或改成 `closed`。
- **已过有效期**：`valid_until` 已过但仍开着。关闭，或改日期并重写依据。
- **仍有效**：没关闭，且没有截止日或截止日还没到。

`status` 只由人改。复核日到了并不等于事情结束。

选举、战争、政策、诉讼、制裁若编辑模型没有写出日期或依据，笔记标成 `pending`，由 `System/agents.yaml` 里的审核角色（默认 Grok）判断窗口。它仍无把握时标 `needs_human`。把 `validity.review` 改成 `always` 则每条事件都先过审核；改成 `off` 则只在你运行 `--judge` 时调用。角色分工见 `vault-template/System/README.md`。

正文固定七个小节，便于扫描，也方便脚本追加，标题保持不变：

1. 摘要
2. 事实（已核验 / 待核验分开）
3. 传导链（一阶 → 二阶）
4. 产业链传导（持仓、角色、节点、路径）
5. 分标的影响
6. 监测点
7. 待验证问题

## 公司笔记

模板：`vault-template/Templates/Company.md`。一标的一页，文件名用代码，如 `NVDA.md`。

关键字段：`type: company`、`ticker`、`name`、`aliases`、`sector`、`watch`、`holding`。正文底部用 Dataview 列出直接标到该代码、以及经 `chains` 传导到该代码的事件。

本模板库已为示例里的 `NVDA`、`ORCL`、`TSM` 各放了一页占位公司笔记。

## 产业链

文件夹用 `Chains`。每只持仓一页，文件名用代码，如 `Chains/TSM.md`。模板：`vault-template/Templates/Chain.md`。

一页写三个方向：

- **上游**：供应商。设备、材料、晶圆、封装基板的交期或许可变化，会碰到扩产和制程节奏。
- **下游**：客户群体。投片、资本开支、产品周期变化，会碰到产能利用率和产品组合。
- **竞争对手**：对手的良率、报价、抢单会分流或送回订单。台积电这一页把英特尔、三星放在这里。英特尔有时也把芯片块交给台积电做，主角色写 `competitor`，兼角色写 `also: downstream`。

脚本读的是页眉 `nodes` 列表（`name`、`aliases`、`side`、`what`）。正文表格给人看传导路径，增删节点时两处一起改。链接必须带路径：`[[Chains/TSM]]`。`Companies/TSM` 与它同名。

分析脚本在调用模型前会把这些笔记放进提示词。模型只有写得出具体路径时才填 `chain_hits`；持仓代码若在观察列表里，会同时写入 `tickers`。公司页和时间线用 `contains(chains, this.ticker)` 把这类事件收进来。

模板库里的 `Chains/TSM.md` 是示范。持仓映射里台积电仍标「否」；真正持有后把持仓列改成「是」，并按同样格式为每一只持仓各建一页。份额和合同金额以公司披露为准，示范页只标出传导从哪一侧进来。

## 持仓映射

模板与示例：`vault-template/Holdings/holdings-map.md`。

用来回答：「这条新闻碰到的是我的持仓、我的观察列表，还是只是传导链上的第三方？」腾讯这类名字应出现在「相关方」，不要和持仓混在一列。持仓数字可先空着，有再填。

## 观察列表（占位，先用这几只）

默认只观察：`NVDA`、`ORCL`、`TSM`、`AVGO`、`GOOGL`。文件：`vault-template/Watchlists/watchlist.yaml`。

这不是最终宇宙。以后若要扩大，优先考虑质量股观察列表（如 Moat Keeper 那类约 50 只基本面名单），**不要**默认导入 Crypto Core 的 xStocks 白名单——那是交易白名单，和本事件系统不是同一套标的。

## 示例事件（假想案例，非已核实新闻）

路径：`vault-template/Events/2026/11/2026-11-24-orcl-tencent-compute.md`

设定：Oracle 取消腾讯算力合同 → 美国收紧对华算力获取 → 二级影响落到 NVDA、ORCL、TSM，监测点包括禁令、转售与走私执法。用于展示头信息、传导链和分标的写法，**不要当成已发生事实。**
