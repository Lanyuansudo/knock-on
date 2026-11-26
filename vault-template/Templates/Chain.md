---
type: chain
ticker: {{ticker}}
name: ""
sector: ""
updated: {{date}}
nodes: []
tags:
  - chain
---

# {{ticker}} 产业链

一持仓一页。向上写供应商，向下写客户，并单列竞争对手。链上或对手的事件可以传导回 `{{ticker}}`。

脚本只读本页 YAML 里的 `nodes`。正文表格给人看，节点增删时两处一起改。`side` 只用 `upstream`、`downstream`、`competitor`。同一家公司可以兼两种角色：主角色写在 `side`，另一种写在 `also`。

链接本页时写 `[[Chains/{{ticker}}]]`。库里已有 `Companies/{{ticker}}`，不带路径的 `[[{{ticker}}]]` 会指错笔记。

## 怎么用

- 上游出事：设备、材料、晶圆、厂务的交期或许可变化，先看扩产、制程节奏和成本。
- 下游出事：客户投片、资本开支、产品周期变化，先看产能利用率和产品组合。
- 竞争对手出事：份额、报价、良率、抢单，先看定价权和订单流向。对手变强通常会分流订单，对手受阻则相反；方向写不清就标 `unclear`。

## 上游

| 节点 | 提供什么 | 怎么传到 {{ticker}} | 备注 |
|------|----------|---------------------|------|
|      |          |                     |      |

## 下游

| 节点 | 买什么 | 怎么传到 {{ticker}} | 备注 |
|------|--------|---------------------|------|
|      |        |                     |      |

## 竞争对手

| 节点 | 在争什么 | 怎么传到 {{ticker}} | 备注 |
|------|----------|---------------------|------|
|      |          |                     |      |

## 相关事件

```dataview
TABLE date, title, event_type, severity, review_on, valid_until, status
FROM "Events"
WHERE type = "event" AND (scope = "market" OR contains(tickers, this.ticker) OR contains(chains, this.ticker) OR (scope = "industry" AND contains(industries, this.sector)))
SORT date DESC
```
