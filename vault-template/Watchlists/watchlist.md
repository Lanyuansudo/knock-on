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

脚本读取同目录的 `watchlist.yaml`。本页给人看。

| 代码 | 名称 | 备注 |
|------|------|------|
| NVDA | NVIDIA | AI 加速器，出口管制敏感 |
| ORCL | Oracle | 云与算力合同 |
| TSM | 台积电 | 先进制程代工 |
| AVGO | Broadcom | 占位 |
| GOOGL | Alphabet | 占位 |

## 按标的看最近事件

```dataview
TABLE date, tickers, event_type, severity, impact_direction
FROM "Events"
WHERE type = "event"
SORT date DESC
LIMIT 30
```
