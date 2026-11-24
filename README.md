# 事件驱动股票分析系统（MVP）

本目录是一套可直接拷到 Mac 使用的最小可行方案：用本地 Obsidian 库做知识库，用脚本只在「确有新事件」时才调用大模型，生成带 YAML 头信息的事件笔记，再在 Obsidian 里用 Dataview + Full Calendar 按标的过滤时间线。

**不做：** 自定义数据库、配额空转的定时 AI 轮询、下单或改单。研究类机器人（Stock Analyst、Moat Keeper 等）只在你明确要求时再协作。

## 四份交付物

1. 库目录结构与笔记模板（含示例事件）：`docs/01-vault-and-templates.md`，模板与示例在 `vault-template/`
2. 最小可行时间线（先 Obsidian，后可选 Streamlit）：`docs/02-timeline.md`，查询片段在 `vault-template/Queries/`
3. 分析脚本骨架（NVIDIA NIM / OpenRouter → 写入事件笔记）：`scripts/analyze_event.py`
4. Mac 上手清单：`docs/04-mac-getting-started.md`

默认库路径：`~/Documents/EventVault`（可用环境变量 `EVENT_VAULT_PATH` 覆盖）。
