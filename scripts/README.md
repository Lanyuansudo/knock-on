# analyze_event.py

把一段事件原文分类、分析，并写成 Obsidian 库里的结构化事件笔记。

密钥只从环境变量或同目录 `.env` 读取。默认先走 NVIDIA NIM，没有再走 OpenRouter。

```bash
cd /Users/rango/knock-on

# 不调用模型，只看会生成什么样的笔记
docker compose exec knock-on python scripts/analyze_event.py --dry-run --stdout --text "在这里贴新闻"

# 占位写入库（仍不调用模型）
docker compose exec knock-on python scripts/analyze_event.py --dry-run --write --text "在这里贴新闻"

# 正式分析并写入 Events/年/月/
docker compose exec knock-on python scripts/analyze_event.py --file /vault/00-Inbox/draft.txt
```

相同原文默认不会重复调用模型；要重跑就加 `--force`。

查看哪些笔记到了复核日、或已经过了 `valid_until` 但仍未关闭：

```bash
docker compose exec knock-on python scripts/analyze_event.py --review
```

这条命令只读库里的事件笔记，不调用模型，也不改 `status`。续期或关闭在 Obsidian 里改页眉。

三个角色在库的 `System/agents.yaml` 里分开设置（提供方和模型）。密钥仍在 `.env`。

```bash
docker compose exec knock-on python scripts/analyze_event.py --roles
docker compose exec knock-on python scripts/fetch_events.py --sources
docker compose exec knock-on python scripts/fetch_events.py --pull
docker compose exec knock-on python scripts/fetch_events.py --source bbc --url "https://www.bbc.com/news/..." --text "一条新闻"
docker compose exec knock-on python scripts/analyze_event.py --judge
```

编辑写成事件笔记之后，若有效期难判断（选举、战争、政策、诉讼、制裁，且没有写出日期或依据），会按 `validity.review` 自动交给审核角色。默认是 `uncertain`。审核仍无把握时标 `needs_human`，不改 `status`。

脚本会读取库里的 `Chains/*.md`。新闻落在某持仓的上游、下游或竞争对手，并且说得清路径时，笔记里会多一段「产业链传导」，并把该持仓写入 `chains`。
