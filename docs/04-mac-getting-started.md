# Mac 上手清单

按顺序做。全部在你的 Mac 上完成。本系统不需要先在 Linux 盒子上跑通。

## 1. 安装 Obsidian 并复制模板库

1. 从 https://obsidian.md 安装官方 Mac 版。
2. 把本项目里的 `vault-template/` 文件夹完整复制到：

   `~/Documents/EventVault`

   复制的是模板库的**内容**（`00-Inbox`、`Events`、`Companies` 等应直接出现在 `EventVault` 下），不要多套一层 `vault-template` 目录。
3. 打开 Obsidian →「打开文件夹作为库」→ 选 `~/Documents/EventVault`。
4. 建议关掉「将链接改成最短形式」之外的自动重构，直到你熟悉目录结构。

若库要放在 iCloud 或其他路径，复制后设置环境变量 `EVENT_VAULT_PATH` 指向实际文件夹（见第 4 步）。路径里可以有空格，但要加引号。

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

## 3. Python 环境

系统自带 Python 3 通常可用。建议 3.11 或更新。终端里：

```bash
python3 --version

mkdir -p ~/Documents/event-system
# 把本项目的 scripts/ 整夹复制到 ~/Documents/event-system/scripts
cd ~/Documents/event-system/scripts
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

`requirements.txt` 里只有 `python-dotenv` 和 `PyYAML`，不是硬性依赖，但建议装上，这样 `.env` 和观察列表更好用。

把脚本放到任何目录都行，真正写笔记的位置由 `EVENT_VAULT_PATH` 决定，不要求脚本在库里面。

## 4. 环境变量与密钥

```bash
cd ~/Documents/event-system/scripts
cp .env.example .env
```

用编辑器打开 `.env`，至少检查这几项：

| 变量 | 怎么填 |
|------|--------|
| `EVENT_VAULT_PATH` | `~/Documents/EventVault`（若库不在这里，改成实际路径） |
| `LLM_PROVIDER` | 先保持 `auto` |
| `NVIDIA_API_KEY` | 在 https://build.nvidia.com 申请并开通要用的模型，把密钥贴这里 |
| `NVIDIA_NIM_MODEL` | 改成你实际开通的模型 id，不要想当然用示例名 |
| `OPENROUTER_API_KEY` | 作为后备，在 https://openrouter.ai 创建密钥后填入 |

不要把密钥写进脚本、不要写进 Obsidian 笔记、不要提交 `.env`。`scripts/.gitignore` 已忽略 `.env`。

本仓库和模板里都不含密钥。没有密钥时也能用 `--dry-run` 打通「写入笔记」这条路。

若不想用 `.env`，也可以在 `~/.zshrc` 里 `export NVIDIA_API_KEY=...`，效果相同。

## 5. 第一次运行（先 dry-run，再正式分析）

```bash
cd ~/Documents/event-system/scripts
source .venv/bin/activate

# ① 不调用模型，只在终端预览笔记长什么样
python3 analyze_event.py --dry-run --stdout --text "Oracle 取消与腾讯的算力合同，可能收紧对华算力获取，影响 NVDA、ORCL、TSMC。"

# ② 仍不调用模型，但把占位笔记写入库（确认路径正确）
python3 analyze_event.py --dry-run --write --text "Oracle 取消与腾讯的算力合同，可能收紧对华算力获取，影响 NVDA、ORCL、TSMC。"

# ③ 在 Obsidian 里刷新，确认 Events/年/月/ 下出现新文件，时间线能刷出来

# ④ 密钥配好后，正式分析（会调用 NIM 或 OpenRouter）
# 建议先把原文存进 Inbox，再给文件路径：
pbpaste > ~/Documents/EventVault/00-Inbox/draft.txt
python3 analyze_event.py --file ~/Documents/EventVault/00-Inbox/draft.txt
```

成功时终端会打印 `已写入：.../Events/年/月/日期-别名.md`。回到 Obsidian 打开时间线或对应公司页（如 `Companies/NVDA.md`）即可看到。

同一段原文默认不会重复调用模型。要重跑，加 `--force`。

指定模型提供方：

```bash
python3 analyze_event.py --provider nim --file ~/Documents/EventVault/00-Inbox/draft.txt
python3 analyze_event.py --provider openrouter --file ~/Documents/EventVault/00-Inbox/draft.txt
```

## 6. 观察列表

先用占位五只：`NVDA`、`ORCL`、`TSM`、`AVGO`、`GOOGL`。编辑：

`~/Documents/EventVault/Watchlists/watchlist.yaml`

脚本会读这份文件。别名（如 `TSMC → TSM`）也在这里改。

不要默认导入加密交易白名单。若以后要换成质量股名单，再单独扩这一文件。

持仓与「只是相关方」的区分，改 `Holdings/holdings-map.md`。示例里腾讯是相关方，不是持仓。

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
