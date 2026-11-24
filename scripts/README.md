# analyze_event.py

把一段事件原文分类、分析，并写成 Obsidian 库里的结构化事件笔记。

密钥只从环境变量或同目录 `.env` 读取。默认先走 NVIDIA NIM，没有再走 OpenRouter。

```bash
cd ~/Documents/event-system/scripts   # 按你的实际路径
source .venv/bin/activate
cp .env.example .env                  # 然后编辑密钥与 EVENT_VAULT_PATH

# 不调用模型，只看会生成什么样的笔记
python3 analyze_event.py --dry-run --stdout --text "在这里贴新闻"

# 占位写入库（仍不调用模型）
python3 analyze_event.py --dry-run --write --file ~/Documents/EventVault/00-Inbox/draft.txt

# 正式分析并写入 Events/年/月/
python3 analyze_event.py --file ~/Documents/EventVault/00-Inbox/draft.txt
```

相同原文默认不会重复调用模型；要重跑就加 `--force`。
