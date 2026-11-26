---
type: company
ticker: NVDA
name: NVIDIA Corporation
aliases:
  - NVIDIA
  - 英伟达
sector: Semiconductors
watch: true
holding: false
status: active
tags:
  - company
---

# NVDA

## 一句话

AI 加速器与 CUDA 生态的核心供应商；对出口管制、云资本开支和先进封装最为敏感。

## 注意什么事件

- 对华芯片出口、云上算力租用、转售与最终用户限制
- 数据中心营收指引、大云客户资本开支
- TSMC 先进制程 / CoWoS 产能与交期
- 竞争对手加速器导入（云厂商自研芯片等）

## 相关事件

```dataview
TABLE date, title, event_type, severity, review_on, valid_until, status
FROM "Events"
WHERE type = "event" AND (scope = "market" OR contains(tickers, this.ticker) OR contains(chains, this.ticker) OR (scope = "industry" AND contains(industries, this.sector)))
SORT date DESC
```
