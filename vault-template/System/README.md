# 角色设置

三个 AI 分开配，都由脚本调用。改同目录 `agents.yaml` 里的 `provider` 和 `model`，密钥放在 `scripts/.env`。

| 角色 | 脚本 | 能写的目录 | 职责 |
|------|------|------------|------|
| `fetcher` 新闻抓取 | `fetch_events.py` | `00-Inbox/` | 判断材料值不值得收下。不写事件笔记，不给有效期结论 |
| `editor` Obsidian 编辑 | `analyze_event.py` | `Events/` | 把原文写成事件笔记，并给出初步有效期 |
| `grok` 审核 | 编辑之后自动接着做，或 `analyze_event.py --judge` | 只改事件笔记页眉里的有效期和审核意见 | 协调和审核。有效期难判断时由它定 `review_on`、`valid_until`、`valid_basis` |

`validity.review` 决定审核何时出手：

- `uncertain`：选举、战争、政策、诉讼、制裁，且编辑模型没有写出日期或依据时，才叫 Grok
- `always`：每条事件都先过审核
- `off`：不自动叫。之后可以用 `--judge` 处理标成 `pending` 或 `needs_human` 的笔记

Grok 仍无法从原文判断时，把 `validity_judgment` 写成 `needs_human`。`status` 仍由人改成 `closed`。

模型 id 用你账号里实际开通的名字。`model` 是默认值，`.env` 里的 `FETCHER_MODEL`、`EDITOR_MODEL`、`XAI_MODEL` 可以单独盖过它。

信息源见 [[sources]]。抓取只收那份名单。
