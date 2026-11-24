# 库目录结构与笔记模板

目标：用本地 Obsidian 库当唯一知识库，事件、公司、持仓映射都是 Markdown。字段名用英文，方便 Dataview / Full Calendar / 脚本解析；正文用中文。

把 `vault-template/` 整份复制到 Mac 的 `~/Documents/EventVault` 即可开始（见上手清单）。

## 推荐目录

```
EventVault/
  00-Inbox/                 # 原始材料：粘贴新闻、纪要、PDF 摘录。未分析前不要改名入库
  Events/                   # 已分析的事件笔记，按年/月分文件夹
    2026/
      11/
        2026-11-24-orcl-tencent-compute.md
  Companies/                # 一标的一页，被事件反向引用
  Holdings/
    holdings-map.md         # 持仓/观察映射：哪些是持仓，哪些只是传导链上的相关方
  Watchlists/
    watchlist.yaml          # 脚本读取的观察列表（占位，先这几只）
    watchlist.md            # 给人看的同一份列表
  Templates/                # Obsidian 核心模板
    Event.md
    Company.md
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
| `tickers` | 列表 | 受影响的观察标的，用交易所代码，如 `TSM` 而不是 TSMC |
| `event_type` | 单值 | `earnings` / `product` / `legal` / `mna` / `policy` / `geopol` / `management` / `other` |
| `status` | 单值 | `open` 跟踪中 / `watching` 观察 / `closed` 已结束 |
| `severity` | 单值 | `low` / `medium` / `high` / `critical` |
| `impact_direction` | 单值 | `bullish` / `bearish` / `mixed` / `unclear` |
| `horizon` | 单值 | `immediate` / `short` / `medium` / `long` |
| `second_order` | 布尔 | 是否包含二级或更远传导 |
| `related_companies` | 列表 | 传导链上但未必在观察列表里的公司（如腾讯） |
| `source` | 文本 | 来源简称 |
| `source_url` | 文本 | 原文链接 |
| `confidence` | 单值 | `low` / `medium` / `high`（对事实与传导判断的把握） |
| `analyzed` | `YYYY-MM-DD` | 脚本或人工分析日期 |
| `model` | 文本 | 所用模型名；纯人工则写 `manual` |
| `tags` | 列表 | 至少含 `event` |

正文固定六个小节，便于扫描，也方便以后脚本追加，不要自由发挥改标题：

1. 摘要
2. 事实（已核验 / 待核验分开）
3. 传导链（一阶 → 二阶）
4. 分标的影响
5. 监测点
6. 待验证问题

## 公司笔记

模板：`vault-template/Templates/Company.md`。一标的一页，文件名用代码，如 `NVDA.md`。

关键字段：`type: company`、`ticker`、`name`、`aliases`、`sector`、`watch`、`holding`。正文底部用 Dataview 自动列出该标的的事件，不必手工维护反向链接。

本模板库已为示例里的 `NVDA`、`ORCL`、`TSM` 各放了一页占位公司笔记。

## 持仓映射

模板与示例：`vault-template/Holdings/holdings-map.md`。

用来回答：「这条新闻碰到的是我的持仓、我的观察列表，还是只是传导链上的第三方？」腾讯这类名字应出现在「相关方」，不要和持仓混在一列。持仓数字可先空着，有再填。

## 观察列表（占位，先用这几只）

默认只观察：`NVDA`、`ORCL`、`TSM`、`AVGO`、`GOOGL`。文件：`vault-template/Watchlists/watchlist.yaml`。

这不是最终宇宙。以后若要扩大，优先考虑质量股观察列表（如 Moat Keeper 那类约 50 只基本面名单），**不要**默认导入 Crypto Core 的 xStocks 白名单——那是交易白名单，和本事件系统不是同一套标的。

## 示例事件（假想案例，非已核实新闻）

路径：`vault-template/Events/2026/11/2026-11-24-orcl-tencent-compute.md`

设定：Oracle 取消腾讯算力合同 → 美国收紧对华算力获取 → 二级影响落到 NVDA、ORCL、TSM，监测点包括禁令、转售与走私执法。用于展示头信息、传导链和分标的写法，**不要当成已发生事实。**
