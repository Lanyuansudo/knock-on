# Mac 上手清单

按顺序做。全部在你的 Mac 上完成。本系统不需要先在 Linux 盒子上跑通。

## 1. 安装 Obsidian 并复制模板库

1. 从 https://obsidian.md 安装官方 Mac 版。
2. 本机 Obsidian 库已经在：

   `/Users/rango/EventVault`

   模板已经放进这个文件夹。
3. 打开 Obsidian，确认打开的是这个库。
4. 建议关掉「将链接改成最短形式」之外的自动重构，直到你熟悉目录结构。

模板已经在 `/Users/rango/EventVault`。Obsidian 打开这个文件夹作为库。

## 2. 安装插件

设置 → 社区插件 → 关闭安全模式 → 浏览并安装、启用：

- **Dataview**（必须）
- **Full Calendar**（必须）

然后用核心插件「模板」：设置 → 核心插件 → 打开「模板」，模板文件夹填 `Templates`。

Full Calendar 设置：

- 新增本地日历源，目录选 `Events`（包含子文件夹）
- 日期字段：`date`
- 全天字段：`allDay`

打开 `Queries/timeline.md`。日历上应能看到 2026-11-24 的示例事件《Oracle 取消腾讯算力合同…》。若列表是空的：确认 Dataview 已启用，且示例笔记在 `Events/2026/11/` 下。

可选：Templater（自动填今天日期）、Calendar（侧边小月历）。

## 3. 运行

程序在 OrbStack 的 `knock-on` 容器里，不在 Mac 上另开 Python 环境。在项目目录：

```bash
docker compose up -d --build
```

浏览器打开 http://127.0.0.1:8765 。库是 `/Users/rango/EventVault`，挂到容器里的 `/vault`。Obsidian 打开的是同一个文件夹。

```bash
docker compose exec knock-on python scripts/analyze_event.py --help
docker compose exec knock-on python scripts/fetch_events.py --sources
docker compose logs -f knock-on
docker compose down
```

## 4. 环境变量与密钥

```bash
cd /Users/rango/knock-on/scripts
cp .env.example .env
```

用编辑器打开 `.env`，至少检查这几项。容器内的库路径由 `compose.yaml` 固定为 `/vault`，会盖过这里的 `EVENT_VAULT_PATH`。

| 变量 | 怎么填 |
|------|--------|
| `EVENT_VAULT_PATH` | Mac 上的库：`/Users/rango/EventVault` |
| `LLM_PROVIDER` | 先保持 `auto` |
| `NVIDIA_API_KEY` | 在 https://build.nvidia.com 申请并开通要用的模型，把密钥贴这里 |
| `NVIDIA_NIM_MODEL` | 改成你实际开通的模型 id，不要想当然用示例名 |
| `OPENROUTER_API_KEY` | 作为后备，在 https://openrouter.ai 创建密钥后填入。抓取角色默认用这份密钥 |
| `XAI_API_KEY` | 审核角色 Grok。在 https://console.x.ai 创建密钥。模型 id 写在库里的 `System/agents.yaml`，或用 `XAI_MODEL` 盖过 |

三个角色各用哪个模型，改库里的 `System/agents.yaml`。密钥只放在 `.env`。改完后 `docker compose up -d` 让容器读到新密钥。

```bash
docker compose exec knock-on python scripts/analyze_event.py --roles
```

不要把密钥写进脚本、不要写进 Obsidian 笔记、不要提交 `.env`。

## 5. 第一次运行（先 dry-run，再正式分析）

```bash
cd /Users/rango/knock-on

# ① 不调用模型，只在终端预览笔记
docker compose exec knock-on python scripts/analyze_event.py --dry-run --stdout --text "Oracle 取消与腾讯的算力合同，可能收紧对华算力获取，影响 NVDA、ORCL、TSMC。"

# ② 仍不调用模型，但把占位笔记写入库
docker compose exec knock-on python scripts/analyze_event.py --dry-run --write --text "Oracle 取消与腾讯的算力合同，可能收紧对华算力获取，影响 NVDA、ORCL、TSMC。"

# ③ 在 Obsidian 里刷新，确认 Events/年/月/ 下出现新文件

# ④ 密钥配好后，正式分析
docker compose exec knock-on python scripts/analyze_event.py --file /vault/00-Inbox/draft.txt
```

成功时终端会打印 `已写入：.../Events/年/月/日期-别名.md`。回到 Obsidian 打开时间线或对应公司页（如 `Companies/NVDA.md`）即可看到。

同一段原文默认不会重复调用模型。要重跑，加 `--force`。

指定模型提供方：

```bash
docker compose exec knock-on python scripts/analyze_event.py --provider nim --file /vault/00-Inbox/draft.txt
docker compose exec knock-on python scripts/analyze_event.py --provider openrouter --file /vault/00-Inbox/draft.txt
```

## 6. 观察列表

先用占位五只：`NVDA`、`ORCL`、`TSM`、`AVGO`、`GOOGL`。编辑：

`/Users/rango/EventVault/Watchlists/watchlist.yaml`

脚本会读这份文件。别名（如 `TSMC → TSM`）也在这里改。

不要默认导入加密交易白名单。若以后要换成质量股名单，再单独扩这一文件。

持仓与「只是相关方」的区分，改 `Holdings/holdings-map.md`。示例里腾讯是相关方。

每只持仓在 `Chains/` 建一页产业链（模板 `Templates/Chain.md`）：向上写供应商，向下写客户，并单列竞争对手。示范页是 `Chains/TSM.md`（英特尔、三星写在竞争对手）。脚本分析时会读这个文件夹。链接写 `[[Chains/TSM]]`。

## 7. 同步（可选）

库是普通文件夹，任选一种即可，不要同时开两种双向同步以免打架：

- iCloud Drive（把库放进 iCloud 的 Documents 或单独文件夹）
- Obsidian Sync（官方收费）
- Syncthing / Git（用 Git 时务必排除 `.env`，也建议忽略 `.obsidian/workspace*`）

脚本在哪台电脑跑，那台电脑就要能写这个库路径，并读到 `.env`。

## 8. 以后要自动化时（现在先不要做）

第一次先手动跑第 5 步。真正需要定时时，用 Mac 的 `launchd` 或 cron **只扫描 Inbox 或 RSS 是否有新原文**；检测到尚未记录的新事件，再调用 `analyze_event.py`。

不要设置「每隔一小时问一次 AI 有没有新闻」的定时任务，也不要在未明确允许时创建会空转配额的 Bot 例行任务。

## 9. 常见问题

- **找不到库目录**：检查 `EVENT_VAULT_PATH` 是否指向已复制的库，`~` 是否被展开（本脚本会展开）。
- **日历是空的**：Full Calendar 的源目录是否为 `Events`，字段是否为 `date`，笔记是否有 `allDay: true`。
- **Dataview 空白**：插件是否启用；`type: event` 是否存在；日期是否为 `YYYY-MM-DD`。
- **HTTP 401 / 403**：密钥或模型 id 不对，或免费额度用尽。先 `--dry-run` 确认写文件正常，再换模型或改用 OpenRouter。
- **不想下单、也不该下单**：本脚本只写 Markdown，不会连接券商或交易所。
