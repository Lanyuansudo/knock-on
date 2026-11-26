---
type: query
title: 事件时间线
tags:
  - query
  - timeline
---

# 事件时间线

本页是日常入口。Full Calendar 按 `Events/` 文件夹、字段 `date` 显示；下面的 Dataview 负责列表过滤。把本页钉到 Obsidian 侧栏即可。

## 日历

打开本库后，Full Calendar 应已能看到 `Events/` 下带 `date` 和 `allDay: true` 的笔记。示例事件在 2026-11-24。

若日历是空的，检查插件设置里的日历源是否指向 `Events`，日期字段是否为 `date`（不要用 `startTime` 去读全天新闻）。

## 即将发生

`date` 在今天或之后的笔记是预判对象，按日期从近到远排。议息、财报、选举都写在发生日上，分支用来判断对市场的影响。

```dataview
TABLE date, title, scope, event_type, severity, review_on
FROM "Events"
WHERE type = "event" AND date >= date(today)
SORT date ASC
```

## 已发生

```dataview
TABLE date, title, scope, event_type, severity, status
FROM "Events"
WHERE type = "event" AND date < date(today)
SORT date DESC
```

## 全局事件

议息、战争、选举结果这一类。`scope: market` 的笔记会出现在每家公司页上。

```dataview
TABLE date, title, event_type, severity, review_on, valid_until
FROM "Events"
WHERE type = "event" AND scope = "market"
SORT date DESC
```

## 行业事件

只打到一条产业链或一个行业，不是全书，也不是单家公司。

```dataview
TABLE date, industries, chains, tickers, title, severity
FROM "Events"
WHERE type = "event" AND scope = "industry"
SORT date DESC
```

## 待判断有效期

编辑模型没写出窗口，或审核角色也交给了人。`pending` 还没送给审核；`needs_human` 要你来定。

```dataview
TABLE validity_judgment, event_type, tickers, title, review_on, valid_basis, review_notes
FROM "Events"
WHERE type = "event" AND (validity_judgment = "pending" OR validity_judgment = "needs_human")
SORT date DESC
```

## 待复核

`review_on` 已到、状态还没关闭。打开笔记后三选一：把复核日往后推、改写有效期和依据，或把 `status` 改成 `closed`。战争和选举通常走这一列，而不是等一个结束日。

```dataview
TABLE review_on, event_type, tickers, title, valid_until, valid_basis
FROM "Events"
WHERE type = "event" AND status != "closed" AND review_on AND date(review_on) <= date(today)
SORT review_on ASC
```

## 已过有效期

`valid_until` 已过，笔记仍开着。财报、产品、并购、人事会进这里。关闭，或改 `valid_until` 并重写 `valid_basis`。

```dataview
TABLE valid_until, event_type, tickers, title, review_on, valid_basis
FROM "Events"
WHERE type = "event" AND status != "closed" AND valid_until AND valid_until != "" AND date(valid_until) < date(today)
SORT valid_until ASC
```

## 仍有效

未关闭，并且没有硬性截止，或截止日还没到。过了复核日的笔记仍会留在这里，所以每天先看上面两节。

```dataview
TABLE date, tickers, title, event_type, review_on, valid_until, severity
FROM "Events"
WHERE type = "event" AND status != "closed" AND (valid_until = null OR valid_until = "" OR date(valid_until) >= date(today))
SORT review_on ASC
```

示例事件的复核日是 2026-12-24，在那天之前不会出现在「待复核」里。

## 全部事件（新到旧）

```dataview
TABLE date, tickers, event_type, severity, impact_direction, horizon, status
FROM "Events"
WHERE type = "event"
SORT date DESC
```

## 只看某一标的（把 NVDA 换成要看的代码）

```dataview
TABLE date, title, event_type, severity, impact_direction, status
FROM "Events"
WHERE type = "event" AND contains(tickers, "NVDA")
SORT date DESC
```

## 只看高严重度事件

```dataview
TABLE date, tickers, title, event_type, impact_direction, confidence
FROM "Events"
WHERE type = "event" AND (severity = "high" OR severity = "critical")
SORT date DESC
```

## 仍在跟踪

```dataview
TABLE date, tickers, title, severity, impact_direction
FROM "Events"
WHERE type = "event" AND status = "open"
SORT date DESC
```

## 日历视图（Dataview 自带，可作 Full Calendar 的备份）

```dataview
CALENDAR date
FROM "Events"
WHERE type = "event"
```

## 经产业链传导的事件

`chains` 里是被供应链或竞争对手碰到的持仓。节点名称在 `chain_nodes`。

```dataview
TABLE date, chains, chain_nodes, title, severity, impact_direction
FROM "Events"
WHERE type = "event" AND length(chains) > 0
SORT date DESC
```

## 有二级传导的事件

```dataview
TABLE date, tickers, title, related_companies, impact_direction
FROM "Events"
WHERE type = "event" AND second_order = true
SORT date DESC
```
