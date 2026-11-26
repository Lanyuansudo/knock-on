---
type: chain
ticker: TSM
name: Taiwan Semiconductor Manufacturing Company
sector: Semiconductors
updated: 2026-11-24
nodes:
  - name: ASML
    aliases: [阿斯麦, ASML Holding]
    side: upstream
    ticker: ASML
    what: EUV 与 DUV 光刻机
  - name: Applied Materials
    aliases: [AMAT, 应用材料]
    side: upstream
    ticker: AMAT
    what: 沉积、离子注入、CMP
  - name: Lam Research
    aliases: [LRCX, 泛林]
    side: upstream
    ticker: LRCX
    what: 刻蚀
  - name: KLA
    aliases: [科磊, KLAC]
    side: upstream
    ticker: KLAC
    what: 检测与量测
  - name: Tokyo Electron
    aliases: [TEL, 东京电子]
    side: upstream
    ticker: "8035"
    what: 涂胶显影、刻蚀与沉积
  - name: Shin-Etsu
    aliases: [信越化学, 信越]
    side: upstream
    what: 硅晶圆与部分光阻
  - name: SUMCO
    aliases: [胜高]
    side: upstream
    what: 硅晶圆
  - name: Entegris
    aliases: [英特格]
    side: upstream
    ticker: ENTG
    what: 特种化学品、过滤与晶圆传送
  - name: Unimicron
    aliases: [欣兴]
    side: upstream
    what: 先进封装基板
  - name: Apple
    aliases: [苹果, AAPL]
    side: downstream
    ticker: AAPL
    what: 手机与 PC 芯片
  - name: NVIDIA
    aliases: [英伟达, NVDA]
    side: downstream
    ticker: NVDA
    what: AI GPU 与先进封装
  - name: Broadcom
    aliases: [博通, AVGO]
    side: downstream
    ticker: AVGO
    what: 定制 ASIC 与网络芯片
  - name: AMD
    aliases: [超威]
    side: downstream
    ticker: AMD
    what: CPU 与 GPU
  - name: Qualcomm
    aliases: [高通, QCOM]
    side: downstream
    ticker: QCOM
    what: 手机 SoC
  - name: MediaTek
    aliases: [联发科]
    side: downstream
    what: 手机 SoC
  - name: Google
    aliases: [谷歌, Alphabet, GOOGL]
    side: downstream
    ticker: GOOGL
    what: 自研 TPU
  - name: Amazon
    aliases: [亚马逊, AMZN, AWS]
    side: downstream
    ticker: AMZN
    what: 自研 Trainium / Inferentia
  - name: Microsoft
    aliases: [微软, MSFT]
    side: downstream
    ticker: MSFT
    what: 自研加速器
  - name: Intel
    aliases: [英特尔, INTC, Intel Foundry]
    side: competitor
    also: downstream
    ticker: INTC
    what: 先进制程代工竞争；部分芯片块也可能委外给台积电
  - name: Samsung
    aliases: [三星, Samsung Foundry, 三星电子]
    side: competitor
    what: 先进逻辑代工
  - name: GlobalFoundries
    aliases: [格芯, GFS]
    side: competitor
    ticker: GFS
    what: 成熟制程
  - name: UMC
    aliases: [联电]
    side: competitor
    ticker: UMC
    what: 成熟制程
  - name: SMIC
    aliases: [中芯国际]
    side: competitor
    what: 中国本土代工
  - name: Rapidus
    aliases: [Rapidus]
    side: competitor
    what: 日本先进制程新进入者
tags:
  - chain
---

# TSM 产业链

台积电这一页按「持有 TSM」来写，是产业链笔记的示范。持仓映射里它仍是占位，标成持仓后再把这一页当成正式底稿维护。

收入集中在少数大客户，设备端有明显的单点（尤其 EUV）。份额和合同金额以最新年报、20-F 和法说会为准，下表只回答：别人出事时，从哪一侧碰到台积电。

链到本页写 `[[Chains/TSM]]`。`Companies/TSM` 是公司页，两边同名。

## 怎么用

- 上游出事：光刻、刻蚀、沉积、晶圆、光阻、先进封装基板的交期或出口许可变化，先看扩产能不能按原节奏走、先进制程和 CoWoS 会不会被卡住。
- 下游出事：苹果周期、英伟达与云厂商的加速器投片、博通 ASIC、手机芯片备货，先看产能利用率和先进制程占比。云厂商自研芯片要分开看：多出来的投片是增量，从英伟达手里分走的才是替代。
- 竞争对手出事：英特尔、三星在先进制程上的良率、报价和抢单，先看定价权和客户会不会分流。格芯、联电主要在成熟制程。中芯看的是中国本土替代和设备管制，不是同一档先进制程的对等替代。Rapidus 周期长，先记着，不把它当成当期份额。

三星还有存储业务（含 HBM）。那一条通常先碰到英伟达的整机出货，再间接改台积电的 GPU 投片。本页把三星的主角色写成代工竞争。

## 上游

| 节点 | 提供什么 | 怎么传到台积电 | 备注 |
|------|----------|----------------|------|
| ASML | EUV、DUV 光刻机 | 先进制程的扩产和节点节奏几乎卡在光刻机交付与出口许可上 | 上游里最需要单列的点 |
| Applied Materials | 沉积、离子注入、CMP | 设备延迟会拖晶圆厂装机，不一定立刻反映在当季营收 | |
| Lam Research | 刻蚀 | 同上，跟节点微缩绑在一起 | |
| KLA | 检测、量测 | 良率爬坡和先进制程放量时，量测产能跟不上会拖产线 | |
| Tokyo Electron | 涂胶显影、刻蚀、沉积 | 和 ASML 的光刻环节连在一起，许可或交期一起看 | |
| 信越化学、SUMCO | 硅晶圆 | 晶圆规格或数量不够时，投片先受影响 | 两家都写，不合并成一个节点 |
| 信越等光阻供应商 | 光阻 | 短缺或配方切换会影响特定节点的良率与排产 | 具体供应商以采购披露为准 |
| Entegris | 特种化学品、过滤、晶圆传送 | 材料中断更多体现在良率和特定产线，而不是需求消失 | |
| 欣兴等基板厂 | 先进封装基板 | CoWoS 一类封装出货会被基板卡住，晶圆做出来也不等于能交货 | 封装环节的上游 | 

## 下游

| 节点 | 买什么 | 怎么传到台积电 | 备注 |
|------|--------|----------------|------|
| Apple | 手机、PC 芯片 | 消费电子备货和机型周期直接改成熟的大客户投片 | 历史收入集中度高，比例以年报为准 |
| NVIDIA | AI GPU、先进封装 | 数据中心资本开支、出口管制、云上转售限制，都会改先进制程和 CoWoS 的投片 | 观察列表里已有 NVDA |
| Broadcom | 定制 ASIC、网络芯片 | 云厂商 ASIC 项目延期或加单，会改代工需求 | 观察列表里已有 AVGO |
| AMD | CPU、GPU | 与英伟达在数据中心的份额变化会改投片组合 | |
| Qualcomm、联发科 | 手机 SoC | 手机出货和库存周期 | 两家分开记 |
| Google | TPU | 自研加速器投片；相对英伟达可能是增量，也可能是替代 | |
| Amazon | Trainium、Inferentia | 同上 | |
| Microsoft | 自研加速器 | 同上 | 进度往往慢于新闻标题，先放待核验 |

## 竞争对手

| 节点 | 在争什么 | 怎么传到台积电 | 备注 |
|------|----------|----------------|------|
| Intel | 先进制程代工（18A 等）、客户分流 | 良率、外部客户、美国本土产能补贴落地，会改大客户是否双供应商。英特尔拿到单，通常分流台积电；其制程延期，订单往往留在台积电 | 主角色是竞争对手。部分芯片块也会委外给台积电，那种新闻按下游客户读 |
| Samsung | 先进逻辑代工 | 3nm / 2nm 的良率、报价、抢单，影响定价权和旗舰客户是否双代工 | 存储和 HBM 另走英伟达整机那条间接路径 |
| GlobalFoundries、联电 | 成熟制程 | 先进制程主业平时关系弱；成熟节点价格战或客户从先进节点下修时再看 | |
| 中芯国际 | 中国境内可获得的代工 | 设备出口限制收紧时，部分中国需求留在境内，台积电的对华先进制程暴露本来就受许可约束 | 不是领先制程的对等替代 |
| Rapidus | 日本先进制程 | 有客户试点或政府订单时再评估分流，当前不把单季份额算进去 | 长周期 |

## 相关事件

直接写到 TSM 的事件，和从这条产业链传导过来的事件，都列在这里。

```dataview
TABLE date, title, event_type, severity, review_on, valid_until, status
FROM "Events"
WHERE type = "event" AND (scope = "market" OR contains(tickers, this.ticker) OR contains(chains, this.ticker) OR (scope = "industry" AND contains(industries, this.sector)))
SORT date DESC
```
