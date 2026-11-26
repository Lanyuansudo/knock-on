# 最小可行时间线：先 Obsidian，后可选 Streamlit

## 为什么先用 Dataview + Full Calendar

1. **库已经是数据源。** 事件笔记带 `date`、`tickers`、`severity` 等字段，Obsidian 打开就能过滤，不必再维护一份平行数据库。
2. **零常驻进程、零额外配额。** 时间线是本地查询，不是一个会去调用模型的服务。
3. **Mac 上当天能用。** 装两个社区插件、打开 `Queries/timeline.md` 就能按标的看列表和日历。示例事件会出现在 2026-11-24。
4. **和「只在有新事件时才叫模型」一致。** 时间线负责展示，脚本负责写入，二者分开。

Streamlit 留到后面：只有当你需要离开 Obsidian 的网页过滤、和别人只读分享、或做价格/成交叠加时再写。提前做 Viewer 是重复劳动。

## 要装的插件

在 Obsidian：设置 → 社区插件 → 关闭安全模式 → 浏览。

| 插件 | 用途 | MVP 是否必须 |
|------|------|----------------|
| Dataview | 按 `tickers` / `severity` / `status` 出表，公司页自动列出相关事件 | 必须 |
| Full Calendar | 按 `date` 把事件画到日历上 | 必须 |
| 核心「模板」 | 手工新建事件/公司时套模板 | 必须（自带） |
| Templater | 自动填今天的日期 | 可选 |
| Calendar | 侧边小日历 | 可选，有 Full Calendar 即可 |

## Full Calendar 怎么设

1. 打开 Full Calendar 设置，新增一个 **本地日历源**，根目录选 `Events`（含子文件夹）。
2. 日期字段填 `date`（不要改成 `start` / `startTime`，本系统新闻按全天处理）。
3. 确认笔记头信息有 `allDay: true`。
4. 标题用 `title`。没有 `title` 时插件通常会退回文件名。
5. 把 `Queries/timeline.md` 设为打开库后的默认页，或钉到左侧。

点日历上的某一天应能打开对应事件笔记。点空日期可以后来再考虑是否用模板新建；MVP 阶段更推荐走脚本，避免字段写乱。

## Dataview 怎么用

查询已经写在 `vault-template/Queries/timeline.md`。每天先看这三节：

- **全局事件**：`scope: market`，例如议息和战争，每家公司页也会列出
- **行业事件**：`scope: industry`
- **待判断有效期**：编辑没定窗口，或审核角色交给了人。终端里用 `python3 analyze_event.py --judge` 把 `pending` 和 `needs_human` 送给 Grok
- **待复核**：`review_on` 已到。战争、选举、还没落地的政策通常在这里续期
- **已过有效期**：`valid_until` 已过但状态仍开着。财报窗口过了就关，或改期
- **仍有效**：还没关闭，且没有硬性截止或截止日未到

同一条笔记可以同时出现在「仍有效」和「待复核」里。字段怎么填见 `docs/01-vault-and-templates.md` 的有效期一节。终端里等价的只读清单是 `python3 analyze_event.py --review`。

其余过滤：

- 全部事件，新到旧
- `contains(tickers, "NVDA")` 只看一只
- `severity` 为 `high` 或 `critical`

公司笔记底部的查询同时看 `tickers` 和 `chains`。打开 `NVDA.md` 能看到直接标到该代码的事件；打开 `Chains/TSM.md` 还能看到从供应商、客户或竞争对手传导过来的事件。时间线页有一节「经产业链传导的事件」。

若查询空白：确认 Dataview 已启用，笔记在 `Events/` 下，且 `type: event`、`date` 是 `YYYY-MM-DD`（不要写成 `2026/11/24` 或带时刻的字符串）。

## 按观察列表过滤

MVP 不写自动同步。要看「只含观察列表里的事件」，用 Dataview 的 `contains(tickers, "NVDA")` 或手工把代码换成当前关注的那一只。观察列表本身只有五只占位代码，事件写入时脚本会优先把影响映射到这五只（及其别名，如 TSMC → TSM）。

## 调度原则（时间线本身不调度）

- 时间线不轮询、不调用模型。
- 需要自动化时，在 Mac 上用 `launchd` 或 cron **只跑检测脚本**（RSS / 手工 Inbox 新文件）。**只有检测结果里出现尚未入库的新事件，才调用分析脚本。**
- 不要做「每小时问一次 AI 有没有新闻」的 Bot 定时任务。那会空转配额。
- 本 MVP 的第一次使用是手动：把文本交给 `analyze_event.py`。

## 以后何时才上 Streamlit

满足下面任一再做，否则不必：

- 想在浏览器里用下拉框切多个标的，而不打开 Obsidian
- 要把时间线和价格、成交量画在同一张图
- 需要只读链接给自己的其他设备，且不愿同步整个库

若要做，也只读库里的 Markdown + YAML，不要另存一套数据库。建议入口仍是 `EVENT_VAULT_PATH`。
