---
type: company
ticker: {{ticker}}
name: ""
aliases: []
sector: ""
watch: true
holding: false
status: active
tags:
  - company
---

# {{ticker}}

## 一句话

（这个公司为什么在观察列表里。）

## 注意什么事件

- 政策 / 出口管制
- 财报与指引
- 关键客户或平台变化

## 产业链

标成持仓后，用 `Templates/Chain.md` 建 `Chains/{{ticker}}.md`：向上写供应商，向下写客户，并单列竞争对手。链接写 `[[Chains/{{ticker}}]]`。

## 相关事件

```dataview
TABLE date, title, event_type, severity, review_on, valid_until, status
FROM "Events"
WHERE type = "event" AND (scope = "market" OR contains(tickers, this.ticker) OR contains(chains, this.ticker) OR (scope = "industry" AND contains(industries, this.sector)))
SORT date DESC
```
