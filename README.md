# 事件驱动股票分析系统（MVP）

本目录是一套可直接拷到 Mac 使用的最小可行方案：用本地 Obsidian 库做知识库，用脚本只在「确有新事件」时才调用大模型，生成带 YAML 头信息的事件笔记，再在 Obsidian 里用 Dataview + Full Calendar 按标的过滤时间线。每只持仓在 `Chains/` 有一页产业链（上游、下游、竞争对手），链上的新闻可以传导回该持仓。

**不做：** 自定义数据库、配额空转的定时 AI 轮询、下单或改单。研究类机器人（Stock Analyst、Moat Keeper 等）只在你明确要求时再协作。

## 四份交付物

1. 库目录结构与笔记模板（含示例事件）：`docs/01-vault-and-templates.md`，模板与示例在 `vault-template/`
2. 最小可行时间线（先 Obsidian，后可选 Streamlit）：`docs/02-timeline.md`，查询片段在 `vault-template/Queries/`
3. 分析脚本骨架（编辑角色写事件笔记，抓取角色只写收件箱，Grok 审核有效期）：`scripts/analyze_event.py`、`scripts/fetch_events.py`。角色和模型在库里的 `System/agents.yaml`
4. Mac 上手清单：`docs/04-mac-getting-started.md`

程序跑在 OrbStack 里，库在本机 `/Users/rango/EventVault`，挂进容器的 `/vault`。Obsidian 打开的是同一个文件夹。

```bash
docker compose up -d --build
```

浏览器打开 http://127.0.0.1:8765 。左边是时间线、持仓、观察列表和配置，中间是事件和可折叠的预测分支，右边的 Grok 对话写进库里的 `System/grok-thread.json`。

网页容器由 OrbStack 保持运行，不依赖 Cursor。研究台（本机 3920 端口）和登录时拉起容器的两项，装在 `~/Library/LaunchAgents/`：`com.knock-on.web`、`com.knock-on.desk`。退出 Cursor 后页面和对话都还在。本机代理 `127.0.0.1:7897` 仍要开着，研究台才能连上模型。

在容器里跑脚本：

```bash
docker compose exec knock-on python scripts/analyze_event.py --help
docker compose exec knock-on python scripts/fetch_events.py --sources
```
