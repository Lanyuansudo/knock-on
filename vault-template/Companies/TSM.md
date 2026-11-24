---
type: company
ticker: TSM
name: Taiwan Semiconductor Manufacturing Company
aliases:
  - TSMC
  - 台积电
sector: Semiconductors
watch: true
holding: false
status: active
tags:
  - company
---

# TSM

## 一句话

先进制程与先进封装的关键代工；事件影响多从客户（如 NVDA）的投片和限制政策间接传来。

## 注意什么事件

- 大客户 AI GPU / 加速器投片指引
- 先进封装（如 CoWoS）产能与扩产进度
- 设备出口限制、地理或最终用户新规
- 海外扩产进度（美国、日本、欧洲）

## 相关事件

```dataview
TABLE date, title, event_type, severity, impact_direction
FROM "Events"
WHERE contains(tickers, this.ticker)
SORT date DESC
```
