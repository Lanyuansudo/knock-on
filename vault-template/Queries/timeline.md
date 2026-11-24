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

## 有二级传导的事件

```dataview
TABLE date, tickers, title, related_companies, impact_direction
FROM "Events"
WHERE type = "event" AND second_order = true
SORT date DESC
```
