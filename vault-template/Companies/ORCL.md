---
type: company
ticker: ORCL
name: Oracle Corporation
aliases:
  - Oracle
  - 甲骨文
sector: Software / Cloud
watch: true
holding: false
status: active
tags:
  - company
---

# ORCL

## 一句话

企业软件与云基础设施厂商；在本系统中先作为「算力/云合同与合规」的观察标的。

## 注意什么事件

- 大额云合同的签署、取消或履约变更
- 对特定地区或实体的合规弃单
- 云收入增速与剩余履约义务（RPO）
- 与 GPU 供应商、代工厂的产能安排

## 相关事件

```dataview
TABLE date, title, event_type, severity, review_on, valid_until, status
FROM "Events"
WHERE type = "event" AND (scope = "market" OR contains(tickers, this.ticker) OR contains(chains, this.ticker) OR (scope = "industry" AND contains(industries, this.sector)))
SORT date DESC
```
