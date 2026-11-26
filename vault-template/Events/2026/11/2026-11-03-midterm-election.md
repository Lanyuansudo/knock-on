---
type: event
title: "美国中期选举"
date: 2026-11-03
allDay: true
tickers: []
scope: market
industries: []
event_type: election
status: open
severity: high
impact_direction: unclear
horizon: medium
review_on: 2026-11-04
valid_until: 2027-01-03
valid_basis: 投票日次日复核计票。新一届国会就位是这条选举笔记的截止，其后的法案另记。
validity_judgment: editor
judged_by: ""
review_notes: ""
second_order: true
related_companies: []
chains: []
chain_nodes: []
chain_hits: []
scenarios:
  - id: A
    label: 民主党赢得参众两院
    confidence: 0.98
    knock_on: 产业政策与出口管制的框架更可能沿用。NVDA、TSM、AVGO 的政策前提少一次重开。
    tickers:
      - NVDA
      - TSM
      - AVGO
  - id: B
    label: 民主党赢得参议院，共和党赢得众议院
    confidence: 0.63
    knock_on: 拨款和产业法案更难一次过关。ORCL、GOOGL 的云资本开支先看拨款，不先看成单一芯片禁令。
    tickers:
      - ORCL
      - GOOGL
  - id: C
    label: 民主党赢得众议院，共和党赢得参议院
    confidence: 0.72
    knock_on: 确认权在参议院，支出发起在众议院。出口管制的行政延续性强于新立法。
    tickers:
      - NVDA
      - TSM
  - id: D
    label: 共和党赢得参众两院
    confidence: 0.02
    knock_on: 补贴与对华限制可能一起改写。半导体设备与云资本开支的政策前提要整页重看。
    tickers:
      - NVDA
      - TSM
      - AVGO
      - ORCL
      - GOOGL
source: ap-elections
source_name: 美联社选举
source_tier: primary
also_reported_by: []
source_url: ""
confidence: low
analyzed: 2026-11-24
model: manual
tags:
  - event
  - election
---

# 美国中期选举

> 分支是工作底稿，用来演示可折叠的预测推理。百分比是每一支的把握，不是四支相加为 100% 的概率。不是已核实的选举预测。

## 摘要

2026-11-03 的国会选举影响全书，不落在单一公司。四条互斥路径分别写参议院和众议院归谁。投票次日复核计票，新国会就位后这条笔记截止，之后的法案另记。

## 事实

### 已核验

- （示例）无。

### 待核验

- 参议院与众议院的实际归属。
- 计票争议是否把复核日推过 11 月 4 日。

## 传导链

1. 一阶：国会两院归属改变立法和确认权。
2. 二阶：出口管制、产业补贴、云资本开支的政策前提是否重开。

## 产业链传导

- （无）

## 分标的影响

| 代码 | 方向 | 逻辑 | 监测点 |
|------|------|------|--------|
| 全书 | unclear | 先看哪一院易手，再写到具体代码。 | 美联社计票、新国会就位 |

## 监测点

- 美联社对参议院、众议院的判定。
- 2027-01-03 前后新国会就位。

## 待验证问题

- 这一夜的结果，是改写出口管制，还是只改拨款节奏？
