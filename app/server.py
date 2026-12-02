#!/usr/bin/env python3
"""Knock-on 本地界面。读 Obsidian 库，右侧对话走 knock-on-desk。"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import agents  # noqa: E402
import analyze_event as ae  # noqa: E402
import fear_index  # noqa: E402
import briefing  # noqa: E402
import rereason  # noqa: E402
import news_pull  # noqa: E402
import sources  # noqa: E402
import status_board  # noqa: E402
from read_vault import event_revision, read_companies, read_events, read_thread, write_thread  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
HOST = os.environ.get("KNOCK_BIND", "0.0.0.0")
PORT = int(os.environ.get("KNOCK_PORT", "8765"))
LOG_KEEP = timedelta(days=30)


def _log_dir() -> Path:
    raw = os.environ.get("KNOCK_LOG_DIR", "").strip()
    if raw:
        return Path(raw)
    return ROOT / "logs"


class RunLog:
    """运行日志写在项目的 logs/run-log.jsonl。只保留 30 天，重启后还在。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: list[dict[str, str]] = []
        self._path: Path | None = None
        self.started = datetime.now().astimezone()

    def open(self) -> None:
        path = _log_dir() / "run-log.jsonl"
        with self._lock:
            self._path = path
            self._items = self._read(path)
            self._drop_old(datetime.now().astimezone())
            self._write()

    def add(self, level: str, message: str) -> None:
        now = datetime.now().astimezone()
        item = {
            "at": now.isoformat(timespec="seconds"),
            "level": level if level in {"info", "warn", "error"} else "info",
            "message": _redact(message),
        }
        with self._lock:
            self._items.append(item)
            self._drop_old(now)
            self._write()

    def snapshot(self) -> dict:
        now = datetime.now().astimezone()
        with self._lock:
            self._drop_old(now)
            self._write()
            return {
                "started": self.started.isoformat(timespec="seconds"),
                "retain_days": 30,
                "items": list(self._items),
            }

    def _read(self, path: Path) -> list[dict[str, str]]:
        if not path.is_file():
            return []
        items: list[dict[str, str]] = []
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict):
                continue
            at = str(item.get("at") or "")
            level = str(item.get("level") or "info")
            message = _redact(str(item.get("message") or ""))
            if not at or not message:
                continue
            if level not in {"info", "warn", "error"}:
                level = "info"
            items.append({"at": at, "level": level, "message": message})
        return items

    def _write(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            body = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in self._items)
            tmp = self._path.with_suffix(".jsonl.tmp")
            tmp.write_text(body, encoding="utf-8")
            os.chmod(tmp, 0o600)
            tmp.replace(self._path)
        except OSError:
            return

    def _drop_old(self, now: datetime) -> None:
        cutoff = now - LOG_KEEP
        kept: list[dict[str, str]] = []
        for item in self._items:
            try:
                at = datetime.fromisoformat(item["at"])
            except ValueError:
                continue
            if at.tzinfo is None:
                at = at.replace(tzinfo=now.tzinfo)
            if at >= cutoff:
                kept.append(item)
        self._items = kept


RUNLOG = RunLog()


def resolve_vault() -> Path:
    ae._load_dotenv()
    return ae.vault_root()


_THEMES = ("export-control", "sanctions", "election")
_THEME_SOURCE = {
    "export-control": "美国工业与安全局 BIS",
    "sanctions": "美国财政部 OFAC",
    "election": "选举来源",
}
_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,14}$")


def book_rows(vault: Path) -> list[dict]:
    raw = ae.load_watchlist(vault)
    companies = {row["ticker"]: row for row in read_companies(vault)}
    alias_of: dict[str, list[str]] = {}
    for alias, target in (raw.get("aliases") or {}).items():
        alias_of.setdefault(str(target).upper(), []).append(str(alias))
    try:
        venues = (sources.load_sources(vault).get("venues") or {})
    except sources.SourceError:
        venues = {}
    edgar = {str(item).upper() for item in (venues.get("edgar") or [])}
    rows = []
    for item in raw.get("tickers") or []:
        if isinstance(item, str):
            symbol, holding, themes, notes, item_name = item.upper(), False, [], "", ""
        elif isinstance(item, dict) and item.get("symbol"):
            holding = bool(item.get("holding"))
            if item.get("watch") is False and not holding:
                continue
            symbol = str(item["symbol"]).upper()
            themes = [str(t) for t in (item.get("themes") or []) if str(t).strip()]
            notes = str(item.get("notes") or "")
            item_name = str(item.get("name") or "")
        else:
            continue
        company = companies.get(symbol, {})
        opens = []
        if symbol in edgar:
            opens.append("SEC EDGAR")
        for theme in themes:
            label = _THEME_SOURCE.get(theme)
            if label and label not in opens:
                opens.append(label)
        if holding:
            opens.append("产业链披露")
        rows.append({
            "symbol": symbol,
            "name": company.get("name") or item_name,
            "roster_name": item_name,
            "company": bool(company),
            "sector": company.get("sector") or "",
            "line": company.get("line") or "",
            "holding": holding,
            "themes": [theme for theme in themes if theme in _THEMES],
            "notes": notes,
            "aliases": alias_of.get(symbol, []),
            "opens": opens,
            "chain": (vault / "Chains" / f"{symbol}.md").is_file(),
        })
    return rows


def _yaml_scalar(value: str) -> str:
    if value == "":
        return '""'
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._/+\-]{0,80}", value):
        return value
    return json.dumps(value, ensure_ascii=False)


def _roster_rows(raw: dict) -> list[dict]:
    rows = []
    for item in raw.get("tickers") or []:
        if isinstance(item, str):
            rows.append({"symbol": item.upper(), "name": "", "holding": False, "themes": [], "notes": "", "watch": True})
            continue
        if not isinstance(item, dict) or not item.get("symbol"):
            continue
        themes = []
        for theme in item.get("themes") or []:
            text = str(theme).strip()
            if text in _THEMES and text not in themes:
                themes.append(text)
        rows.append({
            "symbol": str(item["symbol"]).upper(),
            "name": str(item.get("name") or ""),
            "holding": bool(item.get("holding")),
            "themes": themes,
            "notes": str(item.get("notes") or ""),
            "watch": item.get("watch") is not False,
        })
    return rows


def _write_watchlist(vault: Path, rows: list[dict], aliases: dict[str, str]) -> None:
    path = vault / "Watchlists" / "watchlist.yaml"
    head = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("tickers:"):
                break
            head.append(line)
    if not any(line.startswith("timezone:") for line in head):
        head.append("timezone: Asia/Shanghai")
    held = "、".join(row["symbol"] for row in rows if row["holding"]) or "（无）"
    refreshed = []
    seen_held = False
    for line in head:
        if line.startswith("# 持仓："):
            refreshed.append(f"# 持仓：{held}。")
            seen_held = True
        else:
            refreshed.append(line)
    if not seen_held:
        refreshed.insert(0, f"# 持仓：{held}。")
    head = refreshed
    lines = head + ["tickers:"]
    for row in rows:
        lines.append(f"  - symbol: {row['symbol']}")
        lines.append(f"    name: {_yaml_scalar(row['name'])}")
        lines.append(f"    holding: {'true' if row['holding'] else 'false'}")
        lines.append("    themes: [" + ", ".join(row["themes"]) + "]")
        lines.append(f"    notes: {_yaml_scalar(row['notes'])}")
        if not row["watch"]:
            lines.append("    watch: false")
    lines.append("aliases:")
    if aliases:
        for alias, target in aliases.items():
            lines.append(f"  {_yaml_scalar(alias)}: {target}")
    else:
        lines.append("  {}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)


_THEME_ZH = {"export-control": "出口管制", "sanctions": "制裁", "election": "选举"}


def _md_cell(value: str) -> str:
    return value.replace("|", " ").replace("\n", " ").strip() or "—"


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _patch_frontmatter(path: Path, updates: dict[str, str]) -> None:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return
    parts = text.split("---", 2)
    if len(parts) < 3:
        return
    seen: set[str] = set()
    out = []
    for line in parts[1].strip("\n").splitlines():
        replaced = False
        for key, value in updates.items():
            if re.match(rf"^{re.escape(key)}:", line):
                out.append(f"{key}: {value}")
                seen.add(key)
                replaced = True
                break
        if not replaced:
            out.append(line)
    for key, value in updates.items():
        if key not in seen:
            out.append(f"{key}: {value}")
    body = parts[2]
    if not body.startswith("\n"):
        body = "\n" + body
    _write_text(path, "---\n" + "\n".join(out) + "\n---" + body)


def _company_page(vault: Path, row: dict, aliases: list[str]) -> None:
    path = vault / "Companies" / f"{row['symbol']}.md"
    holding = "true" if row["holding"] else "false"
    watch = "true" if row.get("watch", True) else "false"
    if path.is_file():
        updates = {"holding": holding, "watch": watch}
        if row["name"]:
            updates["name"] = _yaml_scalar(row["name"])
        _patch_frontmatter(path, updates)
        return
    if aliases:
        alias_block = "aliases:\n" + "\n".join(f"  - {_yaml_scalar(alias)}" for alias in aliases)
    else:
        alias_block = "aliases: []"
    note = (row["notes"] or "（这个公司为什么在观察列表里。）").replace("{", "（").replace("}", "）")
    text = f"""---
type: company
ticker: {row['symbol']}
name: {_yaml_scalar(row['name'])}
{alias_block}
sector: ""
watch: {watch}
holding: {holding}
status: active
tags:
  - company
---

# {row['symbol']}

## 一句话

{note}

## 注意什么事件

- 政策 / 出口管制
- 财报与指引
- 关键客户或平台变化

## 相关事件

```dataview
TABLE date, title, event_type, severity, review_on, valid_until, status
FROM "Events"
WHERE type = "event" AND (scope = "market" OR contains(tickers, this.ticker) OR contains(chains, this.ticker) OR (scope = "industry" AND contains(industries, this.sector)))
SORT date DESC
```
"""
    _write_text(path, text)


def _sync_book_pages(vault: Path, rows: list[dict], aliases: dict[str, str], removed: str = "") -> None:
    today = datetime.now().strftime("%Y-%m-%d")
    by_symbol: dict[str, list[str]] = {}
    for alias, target in aliases.items():
        by_symbol.setdefault(target, []).append(alias)
    visible = [row for row in rows if row.get("watch", True) or row["holding"]]
    for row in visible:
        _company_page(vault, row, by_symbol.get(row["symbol"], []))
    if removed:
        company = vault / "Companies" / f"{removed}.md"
        if company.is_file():
            _patch_frontmatter(company, {"holding": "false", "watch": "false"})

    ticker_lines = "\n".join(f"  - {row['symbol']}" for row in visible) or "  []"
    table = ["| 代码 | 名称 | 持仓 | 主题 | 备注 |", "|------|------|------|------|------|"]
    for row in visible:
        themes = "、".join(_THEME_ZH.get(theme, theme) for theme in row["themes"]) or "—"
        table.append(
            f"| {row['symbol']} | {_md_cell(row['name'])} | {'是' if row['holding'] else '否'} | {themes} | {_md_cell(row['notes'])} |"
        )
    watch_path = vault / "Watchlists" / "watchlist.md"
    dataview = ""
    if watch_path.is_file():
        current = watch_path.read_text(encoding="utf-8")
        marker = "## 按标的看最近事件"
        if marker in current:
            dataview = current[current.index(marker):].rstrip() + "\n"
    if not dataview:
        dataview = """## 按标的看最近事件

```dataview
TABLE date, tickers, event_type, severity, review_on, valid_until, status
FROM "Events"
WHERE type = "event"
SORT date DESC
LIMIT 30
```
"""
    _write_text(watch_path, f"""---
type: watchlist
updated: {today}
tickers:
{ticker_lines}
tags:
  - watchlist
---

# 观察列表

这份表由观察页保存时重写。改代码、名称、持仓和主题用观察页，不必手改本页。

{chr(10).join(table)}

{dataview}""")

    chain_rows = ["| 代码 | 笔记 | 状态 |", "|------|------|------|"]
    for row in visible:
        chain = vault / "Chains" / f"{row['symbol']}.md"
        if row["holding"] and chain.is_file():
            chain_rows.append(f"| {row['symbol']} | [[Chains/{row['symbol']}]] | 持仓，产业链笔记已接入 |")
        elif row["holding"]:
            chain_rows.append(f"| {row['symbol']} | — | 已是持仓，还没有产业链笔记 |")
        elif chain.is_file():
            chain_rows.append(f"| {row['symbol']} | [[Chains/{row['symbol']}]] | 笔记已有。标成持仓后才打开上下游 |")
    kept = ""
    holdings_path = vault / "Holdings" / "holdings-map.md"
    if holdings_path.is_file():
        current = holdings_path.read_text(encoding="utf-8")
        marker = "## 相关方"
        if marker in current:
            kept = current[current.index(marker):].rstrip() + "\n"
    if not kept:
        kept = "## 相关方（非持仓）\n\n传导链上、但不在名单里的公司写在这里。\n"
    holding_table = ["| 代码 | 名称 | 持仓 | 观察 | 备注 |", "|------|------|------|------|------|"]
    for row in visible:
        holding_table.append(
            f"| {row['symbol']} | {_md_cell(row['name'])} | {'是' if row['holding'] else '否'} | {'是' if row.get('watch', True) else '否'} | {_md_cell(row['notes'])} |"
        )
    _write_text(holdings_path, f"""---
type: holdings-map
updated: {today}
tags:
  - holdings
---

# 持仓映射

持仓与观察、产业链状态这两张表由界面保存时重写。相关方仍留在本页后半，可以在 Obsidian 里改。

## 持仓与观察

{chr(10).join(holding_table)}

## 产业链

持仓为「是」时，产业链笔记里的上下游才会进入信息源。

{chr(10).join(chain_rows)}

{kept}""")


def save_book(vault: Path, payload: dict) -> dict:
    symbol = str(payload.get("symbol") or "").strip().upper()
    if not _SYMBOL_RE.fullmatch(symbol):
        raise ValueError("代码只接受字母、数字、点和短横线。")
    raw = ae.load_watchlist(vault)
    rows = _roster_rows(raw)
    aliases = {str(alias): str(target).upper() for alias, target in (raw.get("aliases") or {}).items()}
    action = str(payload.get("action") or "save")
    if action == "remove":
        if not any(row["symbol"] == symbol for row in rows):
            raise ValueError("名单里没有这个代码。")
        rows = [row for row in rows if row["symbol"] != symbol]
        aliases = {alias: target for alias, target in aliases.items() if target != symbol}
    elif action == "holding":
        current = next((row for row in rows if row["symbol"] == symbol), None)
        if current is None:
            raise ValueError("名单里没有这个代码。")
        current["holding"] = bool(payload.get("holding"))
    elif action == "save":
        name = str(payload.get("name") or "").strip()
        notes = str(payload.get("notes") or "").strip()
        if len(name) > 80 or len(notes) > 160:
            raise ValueError("名称或备注太长。")
        themes = []
        for theme in payload.get("themes") or []:
            text = str(theme).strip()
            if text not in _THEMES:
                raise ValueError("主题只能是出口管制、制裁或选举。")
            if text not in themes:
                themes.append(text)
        incoming = []
        for alias in payload.get("aliases") or []:
            text = str(alias).strip()
            if not text:
                continue
            if len(text) > 40 or any(char in text for char in "\n\r:#"):
                raise ValueError("别名里不要换行、冒号或井号。")
            if text.upper() == symbol or any(row["symbol"] == text.upper() for row in rows):
                raise ValueError(f"{text} 已经是代码，不能再当别名。")
            owner = aliases.get(text)
            if owner and owner != symbol:
                raise ValueError(f"别名 {text} 已经指向 {owner}。")
            if text not in incoming:
                incoming.append(text)
        current = next((row for row in rows if row["symbol"] == symbol), None)
        if current is None and len(rows) >= 40:
            raise ValueError("名单先停在 40 个代码。")
        entry = {
            "symbol": symbol,
            "name": name,
            "holding": bool(payload.get("holding")),
            "themes": themes,
            "notes": notes,
            "watch": True if current is None else current["watch"],
        }
        if current is None:
            rows.append(entry)
        else:
            current.update(entry)
        aliases = {alias: target for alias, target in aliases.items() if target != symbol}
        for alias in incoming:
            aliases[alias] = symbol
    else:
        raise ValueError("不认识的操作。")
    _write_watchlist(vault, rows, aliases)
    _sync_book_pages(vault, rows, aliases, removed=symbol if action == "remove" else "")
    verb = "移出" if action == "remove" else "更新"
    RUNLOG.add("info", f"名单已{verb} · {symbol}")
    return {"symbol": symbol, "book": book_rows(vault)}


_QUESTION = ("怎么样", "为什么", "如何", "怎么", "什么", "吗", "利好", "利空", "概率", "会不会", "传导", "有效期", "多少", "几点")
_TICKER_STOP = {"AI", "ETF", "SEC", "IPO", "CEO", "USA", "US", "OK", "FOMC", "GDP", "CPI", "EPS", "AND", "THE", "FOR", "OR"}
_NAME_SEED = {"苹果": "AAPL", "apple": "AAPL", "aapl": "AAPL"}
_ROW_SEED = {
    "AAPL": {
        "name": "Apple Inc.",
        "notes": "消费电子和自研芯片，代工和连接器的关系以公司披露为准。",
        "aliases": ["苹果", "Apple"],
        "themes": [],
        "sector": "Consumer electronics",
    },
}


def _roster_action(text: str) -> str | None:
    if any(word in text for word in _QUESTION) or "?" in text or "？" in text:
        return None
    if any(word in text for word in ("不再看", "别看了", "移出名单", "从名单去掉", "从观察名单去掉", "从观望名单去掉")):
        return "remove"
    if any(word in text for word in ("改回观察", "改为观察", "放到观察", "放回观察", "只观察", "不再持有", "改成观察", "改回观望", "移出持仓", "去掉持仓")):
        return "watch"
    if any(word in text for word in ("持仓", "持有", "标成持仓", "加进持仓", "加入持仓", "设为持仓", "标为持仓")):
        return "hold"
    if any(word in text for word in ("观察", "观望")):
        return "watch"
    return None


def _alias_map(vault: Path) -> dict[str, str]:
    raw = ae.load_watchlist(vault)
    found = {alias.casefold(): symbol for alias, symbol in _NAME_SEED.items()}
    for alias, target in (raw.get("aliases") or {}).items():
        found[str(alias).casefold()] = str(target).upper()
    for row in _roster_rows(raw):
        found[row["symbol"].casefold()] = row["symbol"]
        if row["name"]:
            found[row["name"].casefold()] = row["symbol"]
    return found


def _mentioned_symbols(text: str, alias_map: dict[str, str]) -> list[str]:
    found: list[str] = []
    occupied = [False] * len(text)
    folded = text.casefold()
    for alias, symbol in sorted(alias_map.items(), key=lambda item: len(item[0]), reverse=True):
        needle = alias.casefold()
        start = 0
        while True:
            index = folded.find(needle, start)
            if index < 0:
                break
            end = index + len(needle)
            if any(occupied[index:end]):
                start = index + 1
                continue
            if alias.isascii():
                before = folded[index - 1] if index else ""
                after = folded[end] if end < len(folded) else ""
                if (before.isascii() and before.isalnum()) or (after.isascii() and after.isalnum()):
                    start = index + 1
                    continue
            for cursor in range(index, end):
                occupied[cursor] = True
            if symbol not in found:
                found.append(symbol)
            start = end
    for match in re.finditer(r"[A-Za-z][A-Za-z.\-]{0,14}", text):
        token = match.group(0).upper()
        if token in _TICKER_STOP or not _SYMBOL_RE.fullmatch(token):
            continue
        if token in found or len(token) < 2:
            continue
        if any(occupied[match.start():match.end()]):
            continue
        found.append(token)
    return found


def _display_name(symbol: str, alias_map: dict[str, str]) -> str:
    for alias, target in alias_map.items():
        if target == symbol and any("\u4e00" <= char <= "\u9fff" for char in alias):
            return alias
    return symbol


def _stamp_sector(vault: Path, symbol: str) -> None:
    sector = str((_ROW_SEED.get(symbol) or {}).get("sector") or "")
    path = vault / "Companies" / f"{symbol}.md"
    if not sector or not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    if re.search(r"^sector:\s*\"\"\s*$", text, re.M) or re.search(r"^sector:\s*$", text, re.M):
        _patch_frontmatter(path, {"sector": _yaml_scalar(sector)})


def apply_roster_message(vault: Path, message: str) -> dict | None:
    """对话框里的持仓和观察指令。认得出就直接改名单，不调用模型。"""
    action = _roster_action(message)
    if action is None:
        return None
    alias_map = _alias_map(vault)
    symbols = _mentioned_symbols(message, alias_map)
    if not symbols:
        return {
            "reply": "没有认出代码。直接说名字或代码，例如「把苹果标成持仓」「把英伟达改回观察」「把迈威尔移出名单」。",
            "book": book_rows(vault),
        }
    raw = ae.load_watchlist(vault)
    rows = _roster_rows(raw)
    known = {row["symbol"]: row for row in rows}
    lines = []
    for symbol in symbols:
        label = _display_name(symbol, alias_map)
        current = known.get(symbol)
        if action == "remove":
            if current is None:
                lines.append(f"{label}不在名单里。")
                continue
            save_book(vault, {"action": "remove", "symbol": symbol})
            lines.append(f"{label}已移出名单。")
            continue
        if action == "watch":
            if current is None:
                seed = _ROW_SEED.get(symbol) or {}
                save_book(vault, {
                    "action": "save",
                    "symbol": symbol,
                    "name": seed.get("name") or symbol,
                    "holding": False,
                    "notes": seed.get("notes") or "从对话加入观察。",
                    "aliases": seed.get("aliases") or [],
                    "themes": seed.get("themes") or [],
                })
                _stamp_sector(vault, symbol)
                lines.append(f"{label}已加入观察。")
            elif current["holding"]:
                save_book(vault, {"action": "holding", "symbol": symbol, "holding": False})
                lines.append(f"{label}已改回观察。")
            else:
                lines.append(f"{label}已经在观察里。")
            continue
        if current is None:
            seed = _ROW_SEED.get(symbol) or {}
            save_book(vault, {
                "action": "save",
                "symbol": symbol,
                "name": seed.get("name") or symbol,
                "holding": True,
                "notes": seed.get("notes") or "从对话加入持仓。",
                "aliases": seed.get("aliases") or [],
                "themes": seed.get("themes") or [],
            })
            _stamp_sector(vault, symbol)
            lines.append(f"{label}已加入持仓。")
        elif current["holding"]:
            lines.append(f"{label}已经是持仓。")
        else:
            save_book(vault, {"action": "holding", "symbol": symbol, "holding": True})
            lines.append(f"{label}已标成持仓。")
    held = "、".join(row["symbol"] for row in book_rows(vault) if row["holding"]) or "（无）"
    lines.append(f"现在的持仓是 {held}。")
    return {"reply": "".join(lines), "book": book_rows(vault)}


def roles_public(vault: Path) -> list[dict]:
    cfg = agents.load_agents(vault)
    providers = []
    for pid, meta in agents.PROVIDERS.items():
        providers.append({
            "id": pid,
            "label": meta["label"],
            "key_name": meta["key_name"],
            "ready": agents.provider_ready(cfg, pid),
            "models": agents.FREE_MODELS.get(pid, []),
        })
    out = []
    roles = cfg.get("roles") or {}
    for name in agents.CONFIGURABLE:
        role = roles.get(name)
        if not isinstance(role, dict):
            continue
        try:
            model = agents.role_model(role)
        except agents.RoleError:
            model = str(role.get("model") or "")
        out.append({
            "id": name,
            "title": role.get("title") or name,
            "provider": role.get("provider") or "",
            "model": model,
            "enabled": role.get("enabled") is not False,
            "ready": agents.key_is_set(cfg, name),
            "configurable": True,
            "note": agents.ROLE_BLURB.get(name, ""),
            "providers": providers,
        })
    out.append({
        "id": "grok",
        "title": "协调、管理与审核",
        "configurable": False,
        "ready": bool(os.environ.get("KNOCK_DESK_TOKEN", "").strip()),
        "note": "事件推理、预测概率和仓位由这里完成。上面两项只负责收新闻和把原文归档。模型和密钥不在这里设置。",
    })
    return out


_MODEL_RE = re.compile(r"^[A-Za-z0-9_./:+@-]{1,120}$")


def _redact(text: str) -> str:
    secret_names = (
        "NVIDIA_API_KEY",
        "NVIDIA_NIM_API_KEY",
        "OPENROUTER_API_KEY",
        "CURSOR_API_KEY",
        "KNOCK_DESK_TOKEN",
        "XAI_API_KEY",
    )
    for name in secret_names:
        value = os.environ.get(name, "").strip()
        if len(value) >= 8 and value in text:
            text = text.replace(value, "〔密钥〕")
    return text


def save_role(vault: Path, payload: dict) -> dict:
    role = str(payload.get("role") or "")
    provider = str(payload.get("provider") or "").strip()
    model = str(payload.get("model") or "").strip()
    enabled = bool(payload.get("enabled"))
    api_key = payload.get("api_key")
    if role not in agents.CONFIGURABLE:
        raise ValueError("只能配置新闻抓取和 Obsidian 编辑。")
    if provider not in agents.PROVIDERS:
        raise ValueError("提供方只能是 NVIDIA NIM 或 OpenRouter。")
    if not _MODEL_RE.fullmatch(model):
        raise ValueError("模型 id 只接受字母、数字和 . _ / : + @ - 。")
    if api_key is not None and not isinstance(api_key, str):
        raise ValueError("密钥格式不对。")
    secret = (api_key or "").strip()
    if secret and (len(secret) < 8 or len(secret) > 400 or any(ch.isspace() for ch in secret)):
        raise ValueError("密钥长度或字符不对，没有写入。")
    agents.patch_role(vault, role, enabled, provider, model)
    status_board.note_save(role)
    env_name = agents.ROLE_MODEL_ENV[role]
    agents.clear_env_key(env_name)
    if secret:
        agents.write_env_key(agents.PROVIDERS[provider]["key_name"], secret)
    title = "新闻抓取" if role == "fetcher" else "Obsidian 编辑"
    RUNLOG.add("info", f"已保存{title}配置 · {provider} · {model}")
    return {"roles": roles_public(vault)}


def test_role(vault: Path, payload: dict) -> dict:
    role = str(payload.get("role") or "")
    if role not in agents.CONFIGURABLE:
        raise ValueError("只能测试新闻抓取和 Obsidian 编辑。")
    cfg = agents.load_agents(vault)
    title = "新闻抓取" if role == "fetcher" else "Obsidian 编辑"
    try:
        text, model = agents.complete(
            cfg,
            role,
            [{"role": "user", "content": "只回复 OK"}],
            max_tokens=16,
            timeout=25,
        )
    except agents.MissingKey as exc:
        status_board.note_test(role, False)
        RUNLOG.add("warn", f"{title}测试失败 · 缺密钥")
        raise ValueError(str(exc)) from exc
    except agents.RoleError as exc:
        status_board.note_test(role, False)
        message = _redact(str(exc))
        RUNLOG.add("warn", f"{title}测试失败")
        raise ValueError(message) from exc
    status_board.note_test(role, True)
    RUNLOG.add("info", f"{title}测试通过 · {model}")
    return {"ok": True, "model": model, "reply": (text or "").strip()[:80]}


def sources_public(vault: Path) -> dict:
    registry = sources.load_sources(vault)
    active = []
    for item in sources.active_sources(vault, registry):
        reason = str(item.get("_reason") or "")
        if item.get("feed") is False and "没有订阅" not in reason:
            reason = f"{reason} 还没有稳定订阅，这一轮不拉。".strip()
        active.append({
            "id": item.get("id"),
            "name": item.get("name"),
            "scope": item.get("scope") or "",
            "reason": reason,
            "covered": item.get("_covered") or [],
        })
    inactive = []
    for source, reason in sources.inactive_sources(vault, registry):
        inactive.append({"id": source.get("id"), "name": source.get("name"), "reason": reason})
    fetch = {}
    state_path = Path(os.environ.get("KNOCK_LOG_DIR", "") or (ROOT / "logs")) / "fetch-state.json"
    if state_path.is_file():
        try:
            loaded = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            loaded = {}
        if isinstance(loaded, dict):
            fetch = {
                "last_run": str(loaded.get("last_run") or ""),
                "last_success": str(loaded.get("last_success") or ""),
                "pulled": loaded.get("last_success_pulled") if loaded.get("error") else loaded.get("pulled"),
                "kept": loaded.get("kept") or 0,
                "error": str(loaded.get("error") or ""),
            }
    return {"active": active, "inactive": inactive, "fetch": fetch}


def bootstrap(vault: Path) -> dict:
    return {
        "vault": str(vault),
        "events": read_events(vault),
        "book": book_rows(vault),
        "roles": roles_public(vault),
        "sources": sources_public(vault),
        "thread": read_thread(vault),
        "brief": briefing.snapshot(vault),
        "events_rev": event_revision(vault),
    }


class DeskError(RuntimeError):
    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.status = status


def _desk_base() -> str:
    return os.environ.get("KNOCK_DESK_URL", "http://host.docker.internal:3920").rstrip("/")


def _desk_headers() -> dict[str, str]:
    token = os.environ.get("KNOCK_DESK_TOKEN", "").strip()
    if not token:
        raise DeskError("研究助手还没有口令。", 503)
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def _desk_state_path(vault: Path) -> Path:
    return vault / "System" / "grok-desk.json"


def _read_desk_state(vault: Path) -> dict:
    path = _desk_state_path(vault)
    if not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _write_desk_state(vault: Path, state: dict) -> None:
    path = _desk_state_path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _prompt(vault: Path, text: str, event: dict | None, history: list[dict]) -> str:
    book = []
    for row in book_rows(vault):
        mark = "持仓" if row.get("holding") else "观察"
        book.append(f"{row.get('symbol')} {mark}")
    lines = ["[书单] " + ("、".join(book) if book else "（空）")]
    if event:
        lines.append(
            f"[打开的事件] {event.get('title')}（{event.get('date')}，影响面 {event.get('scope')}，类型 {event.get('event_type') or '未标'}）"
        )
        lines.append(f"[摘要] {event.get('summary') or '（无）'}")
        def names(rows: list) -> str:
            found = [str(row.get("name") or "") for row in (rows or []) if isinstance(row, dict) and row.get("name")]
            return "、".join(found) or "无"

        branches = []
        for item in event.get("scenarios") or []:
            parent = f"，仅当 {item.get('parent')} 之后" if item.get("parent") else ""
            fork = item.get("fork") or "未分问"
            knock = str(item.get("knock_on") or "")[:80]
            branches.append(
                f"{item.get('id')}〔{fork}〕{item.get('label')} 概率 {item.get('confidence')}{parent}"
                f"；利好 {names(item.get('bullish'))}；利空 {names(item.get('bearish'))}；{knock}"
            )
        if branches:
            lines.append("[分支]\n" + "\n".join(branches))
    else:
        lines.append("[打开的事件] （没有选中）")
    recent = []
    for item in history[-6:]:
        role = "用户" if item.get("role") == "user" else "助手"
        recent.append(f"{role}：{item.get('content')}")
    if recent:
        lines.append("[最近对话]\n" + "\n".join(recent))
    lines.append("[这次的问题]\n" + text)
    return "\n".join(lines)


def _post_json(url: str, payload: dict, timeout: int = 30) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=_desk_headers(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        if exc.code == 409:
            raise DeskError("会话已过期", 409) from exc
        raise DeskError(f"研究助手拒绝了这次发送（HTTP {exc.code}）。{detail}", 502) from exc
    except urllib.error.URLError as exc:
        raise DeskError("研究助手没有启动。", 503) from exc
    if not isinstance(body, dict):
        raise DeskError("研究助手返回的不是会话。", 502)
    return body


def _read_turn(session_id: str, start_index: int) -> tuple[str, int]:
    url = f"{_desk_base()}/v1/session/{session_id}/stream?startIndex={start_index}"
    req = urllib.request.Request(url, headers=_desk_headers(), method="GET")
    reply = ""
    error = ""
    last = start_index - 1
    try:
        resp = urllib.request.urlopen(req, timeout=180)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise DeskError(f"读不到研究助手的回复（HTTP {exc.code}）。{detail}", 502) from exc
    except urllib.error.URLError as exc:
        raise DeskError("研究助手没有启动。", 503) from exc
    try:
        while True:
            raw = resp.readline()
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            index = event.get("index")
            if isinstance(index, int):
                last = index
            kind = event.get("type")
            data = event.get("data") if isinstance(event.get("data"), dict) else {}
            if kind == "message.completed" and not data.get("parentCallId"):
                text = str(data.get("text") or "").strip()
                if text:
                    reply = text
            elif kind == "turn.completed":
                if not reply:
                    reply = str(data.get("result") or "").strip()
                break
            elif kind in {"turn.failed", "session.failed"}:
                error = str(data.get("message") or "研究助手这一轮失败了。")
                break
    finally:
        resp.close()
    if error:
        if "Invalid User API Key" in error or "did not authenticate" in error:
            raise DeskError(
                "这把密钥不能登录 Cursor。请在仪表盘新建密钥时选择 Cursor 类型，换好后告诉我。",
                503,
            )
        raise DeskError(error, 502)
    if not reply:
        raise DeskError("研究助手没有给出回复。", 502)
    return reply, last + 1


_desk_lock = threading.Lock()


def ask_desk(vault: Path, prompt: str) -> str:
    """综合简报单独开一轮，不续右侧对话，也不在待机时探询。"""
    return _send_to_desk(vault, prompt, persist=False)


def _send_to_desk(vault: Path, prompt: str, persist: bool = True) -> str:
    """对话只在用户发出一条消息时调用。待机不读会话。"""
    with _desk_lock:
        return _send_locked(vault, prompt, persist)


def _send_locked(vault: Path, prompt: str, persist: bool) -> str:
    state = _read_desk_state(vault) if persist else {}
    session_id = str(state.get("sessionId") or "")
    token = str(state.get("continuationToken") or "")
    start_index = state.get("nextIndex")
    if not isinstance(start_index, int) or start_index < 0:
        start_index = 0
    base = _desk_base()
    opened = None
    if session_id and token:
        try:
            opened = _post_json(
                f"{base}/v1/session/{session_id}",
                {"continuationToken": token, "message": prompt},
            )
        except DeskError as exc:
            if exc.status != 409:
                raise
            session_id = ""
            start_index = 0
    if not session_id:
        opened = _post_json(f"{base}/v1/session", {"message": prompt, "title": "Knock-on 研究台"})
        start_index = 0
    if not opened:
        raise DeskError("研究助手没有建立会话。", 502)
    new_id = str(opened.get("sessionId") or session_id)
    new_token = str(opened.get("continuationToken") or token)
    if not new_id:
        raise DeskError("研究助手没有返回会话编号。", 502)
    reply, next_index = _read_turn(new_id, start_index)
    if persist:
        _write_desk_state(
            vault,
            {"sessionId": new_id, "continuationToken": new_token, "nextIndex": next_index},
        )
    return reply


def chat(vault: Path, message: str, event: dict | None) -> dict:
    text = message.strip()
    if not text:
        raise ValueError("空消息")
    event_title = str((event or {}).get("title") or "未选事件")
    history = read_thread(vault)
    roster = apply_roster_message(vault, text)
    model = "grok-4.7"
    book = None
    if roster is not None:
        reply = roster["reply"]
        model = "rule"
        book = roster["book"]
    else:
        try:
            reply = _send_to_desk(vault, _prompt(vault, text, event, history)).strip()
        except DeskError as exc:
            RUNLOG.add("error", f"对话失败 · {event_title} · {exc}")
            raise
    now = datetime.now().isoformat(timespec="minutes")
    history.append({"role": "user", "content": text, "at": now, "event": event_title if event else ""})
    history.append({"role": "assistant", "content": reply, "at": now, "event": event_title if event else "", "model": model})
    write_thread(vault, history)
    RUNLOG.add("info", f"已回复 · {event_title}")
    result = {"reply": reply, "model": model, "thread": history}
    if book is not None:
        result["book"] = book
    return result


class Handler(BaseHTTPRequestHandler):
    vault = resolve_vault()

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict) -> None:
        self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _events(self) -> None:
        rev = event_revision(self.vault)
        if self.headers.get("X-Knock-Rev") == rev:
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Knock-Rev", rev)
            self.end_headers()
            return
        body = json.dumps({"rev": rev, "events": read_events(self.vault)}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Knock-Rev", rev)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in {"/", "/index.html"}:
            self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/app.css":
            self._send(200, (STATIC / "app.css").read_bytes(), "text/css; charset=utf-8")
            return
        if path == "/app.js":
            self._send(200, (STATIC / "app.js").read_bytes(), "text/javascript; charset=utf-8")
            return
        if path == "/api/bootstrap":
            self._json(200, bootstrap(self.vault))
            return
        if path == "/api/events":
            self._events()
            return
        if path == "/api/run-log":
            self._json(200, RUNLOG.snapshot())
            return
        if path == "/api/fear":
            self._json(200, fear_index.snapshot())
            return
        if path == "/api/status":
            self._json(200, status_board.snapshot(self.vault))
            return
        if path == "/api/brief":
            self._json(200, briefing.snapshot(self.vault))
            return
        self._send(404, b"not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/chat":
            self._chat()
            return
        if path == "/api/config":
            self._config_save()
            return
        if path == "/api/config/test":
            self._config_test()
            return
        if path == "/api/book":
            self._book_save()
            return
        if path == "/api/brief":
            self._brief_refresh()
            return
        if path == "/api/reason":
            self._reason()
            return
        self._json(404, {"error": "没有这个接口"})

    def _read_json(self, limit: int = 8000) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > limit:
            raise ValueError("请求太大或是空的。")
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError("请求不是 JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("请求不是 JSON")
        return payload

    def _chat(self) -> None:
        try:
            payload = self._read_json()
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        message = str(payload.get("message") or "")
        event_id = str(payload.get("event") or "")
        event = next((item for item in read_events(self.vault) if item["id"] == event_id), None)
        try:
            result = chat(self.vault, message, event)
        except DeskError as exc:
            self._json(exc.status, {"error": str(exc)})
            return
        except ValueError as exc:
            RUNLOG.add("warn", f"对话被拒绝 · {exc}")
            self._json(502, {"error": str(exc)})
            return
        self._json(200, result)

    def _config_save(self) -> None:
        try:
            payload = self._read_json()
            result = save_role(self.vault, payload)
        except ValueError as exc:
            self._json(400, {"error": _redact(str(exc))})
            return
        except agents.RoleError as exc:
            self._json(400, {"error": _redact(str(exc))})
            return
        self._json(200, result)

    def _book_save(self) -> None:
        try:
            payload = self._read_json()
            result = save_book(self.vault, payload)
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, result)

    def _reason(self) -> None:
        try:
            payload = self._read_json()
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        event_id = str(payload.get("id") or "")
        try:
            result = rereason.rereason(self.vault, event_id)
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        except Exception as exc:
            RUNLOG.add("warn", f"重新推理没有写成 · {str(exc)[:120]}")
            self._json(502, {"error": str(exc)[:180]})
            return
        event = next((item for item in read_events(self.vault) if item["id"] == result["id"]), None)
        self._json(200, {**result, "event": event})

    def _brief_refresh(self) -> None:
        try:
            result = briefing.refresh(self.vault, force=True)
        except DeskError as exc:
            self._json(exc.status, {"error": str(exc), "brief": briefing.snapshot(self.vault)})
            return
        except Exception as exc:
            self._json(502, {"error": str(exc)[:180], "brief": briefing.snapshot(self.vault)})
            return
        self._json(200, result)

    def _config_test(self) -> None:
        try:
            payload = self._read_json()
            result = test_role(self.vault, payload)
        except ValueError as exc:
            self._json(400, {"error": _redact(str(exc))})
            return
        except agents.RoleError as exc:
            self._json(400, {"error": _redact(str(exc))})
            return
        self._json(200, result)


def main() -> None:
    vault = resolve_vault()
    Handler.vault = vault
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    RUNLOG.open()
    RUNLOG.add("info", "界面进程启动")
    fear_index.start()
    status_board.start(vault)
    news_pull.start(vault)
    briefing.start(vault)
    print(f"Knock-on  http://{HOST}:{PORT}")
    print(f"库  {vault}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        fear_index.stop()
        status_board.stop()
        news_pull.stop()
        briefing.stop()


if __name__ == "__main__":
    main()
