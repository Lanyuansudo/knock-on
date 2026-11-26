---
type: watchlist
updated: 2026-11-24
tickers:
  - NVDA
  - ORCL
  - TSM
  - AVGO
  - GOOGL
tags:
  - watchlist
---

# 观察列表（占位）

脚本读取同目录的 `watchlist.yaml`。`holding: true` 才是持仓，才会把产业链节点的披露算进信息源。`themes` 决定要不要打开 BIS、OFAC 或选举来源。

| 代码 | 名称 | 持仓 | 主题 | 备注 |
|------|------|------|------|------|
| NVDA | NVIDIA | 否 | export-control | AI 加速器，出口管制敏感 |
| ORCL | Oracle | 否 |  | 云与算力合同 |
| TSM | 台积电 | 否 | export-control | 先进制程代工 |
| AVGO | Broadcom | 否 |  | 占位 |
| GOOGL | Alphabet | 否 |  | 占位 |

## 按标的看最近事件

```dataview
TABLE date, tickers, event_type, severity, review_on, valid_until, status
FROM "Events"
WHERE type = "event"
SORT date DESC
LIMIT 30
```
