# Inbox

把原始新闻、纪要、摘录丢在这里，文件名随意。抓取角色（`fetch_events.py`）也只写到这里，而且只收 `System/sources.yaml` 里的来源。同一件事的重复报道会并进已有笔记。

分析时在终端运行：

```bash
python3 analyze_event.py --file "$EVENT_VAULT_PATH/00-Inbox/某条原文.txt"
```

脚本会把结构化事件笔记写到 `Events/年/月/`。分析并确认后再把 Inbox 里的原材料移到 `Attachments/` 或删除，避免重复分析。
