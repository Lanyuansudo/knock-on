"""持仓综合简报。

固定更新：每天 8 点写一次。当天 8 点前如果已经因为事件写过，8 点仍会再写一次，
把「几天后」按新的一天算清。8 点之后的事件更新，就当作这一天的固定更新已经完成。

事件更新：事件文件新增、改动或删除，影响消退，以及持仓进出，巡查发现后写一次。
巡查只比较本地文件。打开页面不调用模型。
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from read_vault import event_revision, is_hypothetical, read_companies, read_events

CHECK_SECONDS = 300
DAILY_HOUR = 8
RETRY_MINUTES = 30
AHEAD_DAYS = 21
WATCH = "day+events"

_stop = threading.Event()
_thread: threading.Thread | None = None
_lock = threading.Lock()
_running = False


def _note(level: str, message: str) -> None:
    try:
        import server
    except ImportError:
        return
    server.RUNLOG.add(level, message)


def _path(vault: Path) -> Path:
    return vault / "Holdings" / "brief.json"


def _load(vault: Path) -> dict:
    path = _path(vault)
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _holdings(vault: Path) -> list[dict]:
    import server

    return [row for row in server.book_rows(vault) if row.get("holding")]


def _days(iso: str) -> int | None:
    if not iso:
        return None
    try:
        return (date.fromisoformat(iso) - date.today()).days
    except ValueError:
        return None


def _hypothetical(vault: Path, event: dict) -> bool:
    try:
        return is_hypothetical((vault / event["id"]).read_text(encoding="utf-8"))
    except OSError:
        return False


def _touches(event: dict, symbols: set[str]) -> bool:
    if event.get("scope") == "market":
        return True
    if symbols.intersection(event.get("tickers") or []):
        return True
    if symbols.intersection(event.get("chains") or []):
        return True
    return False


def material_events(vault: Path) -> list[dict]:
    symbols = {row["symbol"] for row in _holdings(vault)}
    chosen = []
    for event in read_events(vault):
        if event.get("status") == "closed" or event.get("impact_phase") in {"faded", "priced_in"}:
            continue
        if _hypothetical(vault, event):
            continue
        if not _touches(event, symbols):
            continue
        days = _days(str(event.get("date") or ""))
        due = bool(event.get("review_on")) and str(event.get("review_on")) <= date.today().isoformat()
        major = event.get("severity") in {"high", "critical"}
        soon = days is not None and 0 <= days <= AHEAD_DAYS
        if not (major or soon or due or event.get("pending")):
            continue
        item = dict(event)
        item["hypothetical"] = _hypothetical(vault, event)
        item["days"] = days
        chosen.append(item)
    chosen.sort(key=lambda item: (item.get("hypothetical"), item.get("date") or "9999"))
    return chosen


def _inbox_sig(vault: Path) -> list[str]:
    folder = vault / "00-Inbox"
    if not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.glob("*.md")):
        if path.name == "README.md":
            continue
        found.append(f"{path.name}:{path.stat().st_mtime_ns}")
    return found


def _chain_line(vault: Path, symbol: str) -> str:
    path = vault / "Chains" / f"{symbol}.md"
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return ""
    parts = text.split("---", 2)
    if len(parts) < 3:
        return ""
    try:
        import yaml
    except ImportError:
        return ""
    meta = yaml.safe_load(parts[1]) or {}
    bits = []
    for node in (meta.get("nodes") or [])[:8]:
        if not isinstance(node, dict):
            continue
        bits.append(f"{node.get('side') or ''} {node.get('name') or ''}：{node.get('what') or ''}".strip())
    return "；".join(bit for bit in bits if bit)


def fingerprint(vault: Path) -> str:
    """事件文件的增删改，加上持仓代码和未进窗口的财报名单。收件箱和产业链原文不触发重写。"""
    symbols = ",".join(sorted(row["symbol"] for row in _holdings(vault)))
    schedule = vault / "System" / "earnings-schedule.yaml"
    extra = ""
    if schedule.is_file():
        try:
            stat = schedule.stat()
        except OSError:
            stat = None
        if stat is not None:
            extra = f"\nsched:{stat.st_mtime_ns}:{stat.st_size}"
    return hashlib.sha256(f"{event_revision(vault)}\n{symbols}{extra}".encode()).hexdigest()[:20]


def _now() -> datetime:
    return datetime.now().astimezone()


def _day_of(raw: str) -> str:
    text = str(raw or "")
    if len(text) < 10:
        return ""
    try:
        return datetime.fromisoformat(text).astimezone().date().isoformat()
    except ValueError:
        return text[:10]


def _daily_due(stored: dict, now: datetime | None = None) -> bool:
    now = now or _now()
    if now.hour < DAILY_HOUR:
        return False
    return str(stored.get("daily_on") or "") != now.date().isoformat()


def _cooling(stored: dict, now: datetime | None = None) -> bool:
    raw = str(stored.get("retry_after") or "")
    if not raw:
        return False
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return False
    return moment > (now or _now())


def _save(vault: Path, brief: dict) -> None:
    path = _path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(brief, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _align(vault: Path, stored: dict, fp: str) -> dict:
    """换了观察口径时，把新指纹记下来，不因此请模型重写。"""
    if not stored.get("headline") or stored.get("watch") == WATCH:
        return stored
    now = _now()
    stored["fingerprint"] = fp
    stored["watch"] = WATCH
    if _day_of(str(stored.get("updated") or "")) == now.date().isoformat() and now.hour >= DAILY_HOUR:
        stored["daily_on"] = now.date().isoformat()
    _save(vault, stored)
    return stored


def snapshot(vault: Path) -> dict:
    current = fingerprint(vault)
    data = _align(vault, _load(vault), current)
    changed = data.get("fingerprint") != current or not data.get("headline")
    daily = _daily_due(data)
    return {
        "updated": data.get("updated") or "",
        "headline": data.get("headline") or "",
        "holdings": data.get("holdings") or [],
        "ahead": data.get("ahead") or [],
        "actions": data.get("actions") or [],
        "reason": data.get("reason") or "",
        "changes": data.get("changes") or [],
        "stale": changed,
        "due": "event" if changed else ("daily" if daily else ""),
        "refreshing": _running,
        "error": data.get("error") or "",
    }


def _when(event: dict) -> str:
    days = event.get("days")
    if event.get("pending") and (days is None or days < 0):
        review = event.get("review_on") or ""
        return f"尚未落地 · 复核 {review}" if review else "尚未落地"
    if days is None:
        return str(event.get("date") or "日期未定")
    if days < 0:
        return f"已在 {event.get('date')}"
    if days == 0:
        return "今天"
    return f"{days} 天后 · {event.get('date')}"


def _fork_text(event: dict) -> str:
    groups: dict[str, list[dict]] = {}
    for item in event.get("scenarios") or []:
        if item.get("parent"):
            continue
        groups.setdefault(str(item.get("fork") or "分支"), []).append(item)
    if event.get("forecast_pending"):
        return "三种读法已经列好，预测概率还没写"
    if not groups:
        return "没有分支"
    fork, items = next(iter(groups.items()))
    bits = []
    for item in items[:4]:
        try:
            percent = int(round(float(item.get("confidence") or 0) * 100))
        except (TypeError, ValueError):
            percent = 0
        bits.append(f"{item.get('label') or '未命名'} {percent}%")
    return f"{fork}：" + "、".join(bits)


def _names_symbol(event: dict, symbol: str) -> bool:
    if symbol in (event.get("tickers") or []):
        return True
    for item in event.get("scenarios") or []:
        if symbol in (item.get("tickers") or []):
            return True
        stance = item.get("stance") or {}
        if isinstance(stance, dict) and symbol in stance:
            return True
        for side in ("bullish", "bearish"):
            for named in item.get(side) or []:
                if str(named.get("name") or "").upper() == symbol:
                    return True
    return False


def _effect(event: dict) -> str:
    text = _fork_text(event)
    day = str(event.get("date") or "")
    if event.get("event_type") == "earnings" and len(day) == 10 and event.get("results") != "filed":
        if day < date.today().isoformat():
            text = "业绩日已过，仍是公布前的预测，实际数字还没写进笔记。" + text
        elif day == date.today().isoformat():
            text = "今天公布。数字出来之前，下面仍是公布前的预测。" + text
    if event.get("results") == "filed":
        branch = event.get("results_branch") or "还没对上分支"
        note = event.get("results_note") or ""
        text = f"已有公布结果，对上 {branch}。{note} {text}"
    return text[:400]


def _impact(symbol: str, events: list[dict]) -> str:
    bits = []
    for event in events:
        if not _names_symbol(event, symbol):
            continue
        bits.append(f"{event.get('title') or '事件'}：{_fork_text(event)}")
    if not bits:
        return "这些材料没有把这只写成要改方向的名字。"
    return "；".join(bits)[:240]


def _waiting(vault: Path) -> list[dict]:
    path = vault / "System" / "earnings-schedule.yaml"
    if not path.is_file():
        return []
    try:
        import yaml
        loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return []
    rows = []
    for item in (loaded.get("items") or []) if isinstance(loaded, dict) else []:
        if not isinstance(item, dict) or not item.get("symbol") or not item.get("date"):
            continue
        rows.append({
            "title": f"{item['symbol']} 财报",
            "when": f"{item['date']} · 未进窗口",
            "effect": "还没进入 21 天分析窗口，所以还没有三支预测。",
        })
    return rows


def _diff(stored: dict, holdings: list[dict], ahead: list[dict]) -> list[str]:
    if stored.get("headline") and "changes" not in stored:
        return ["简报改为按情景树汇总，未落地的事件保持持有。"]
    old_holdings = {row.get("symbol"): row.get("stance") for row in (stored.get("holdings") or []) if isinstance(row, dict)}
    old_titles = {item.get("title") for item in (stored.get("ahead") or []) if isinstance(item, dict)}
    notes = []
    symbols = {row["symbol"] for row in holdings}
    for row in holdings:
        previous = old_holdings.get(row["symbol"])
        if previous is None and old_holdings:
            notes.append(f"{row['symbol']} 新进入持仓")
        elif previous and previous != row["stance"]:
            notes.append(f"{row['symbol']} 由{previous}改为{row['stance']}")
    for symbol in old_holdings:
        if symbol not in symbols:
            notes.append(f"{symbol} 离开持仓")
    new_titles = {item["title"] for item in ahead}
    for item in ahead:
        if old_titles and item["title"] not in old_titles:
            notes.append(f"新增 {item['title']}")
    for title in old_titles:
        if title not in new_titles:
            notes.append(f"不再列入 {title}")
    return [note for note in notes if note][:12]


def _compose(vault: Path, stored: dict) -> tuple[list[dict], list[dict], list[str]]:
    events = material_events(vault)
    holdings = []
    for row in _holdings(vault):
        holdings.append({
            "symbol": row["symbol"],
            "name": row.get("name") or row["symbol"],
            "stance": "持有",
            "impact": _impact(row["symbol"], events),
        })
    holdings.sort(key=lambda row: row["symbol"])
    ahead = []
    for event in events:
        title = str(event.get("title") or "").strip()
        if not title:
            continue
        ahead.append({"title": title[:120], "when": _when(event)[:160], "effect": _effect(event)})
    ahead.extend(_waiting(vault))
    return holdings, ahead, _diff(stored, holdings, ahead)


def _headline_prompt(holdings: list[dict], ahead: list[dict]) -> str:
    lines = [
        "[综合简报]",
        "仓位已经按情景树定为持有，因为这些事件还没落到某一支。不要改仓位，不要新增事件。",
        "只返回一个 JSON 对象：{\"headline\":\"一句结论\"}",
        "模板示例不要写进去。材料里没有的，不要编。",
        "持仓：",
    ]
    for row in holdings:
        lines.append(f"- {row['symbol']} 持有。{row['impact']}")
    lines.append("事件：")
    if not ahead:
        lines.append("（没有）")
    for item in ahead[:12]:
        lines.append(f"- {item['when']} {item['title']}。{item['effect']}")
    return "\n".join(lines)


def _prompt(vault: Path) -> str:
    blocks = ["[综合简报]", "根据下面的持仓和事件，写一份给研究者看的简报。只使用这些材料。"]
    blocks.append("持仓：")
    for row in _holdings(vault):
        chain = _chain_line(vault, row["symbol"])
        blocks.append(
            f"- {row['symbol']} {row.get('name') or ''}\n  一句话：{row.get('line') or row.get('notes') or '（无）'}\n  产业链：{chain or '（无）'}"
        )
    blocks.append("会碰到这些持仓的事件：")
    events = material_events(vault)
    if not events:
        blocks.append("（没有开着的重大或临近事件）")
    for event in events[:8]:
        kind = "模板示例，不是事实" if event.get("hypothetical") else "材料"
        branches = []
        for item in (event.get("scenarios") or [])[:4]:
            branches.append(f"{item.get('label')} 把握 {item.get('confidence')}")
        blocks.append(
            f"- [{kind}] {_when(event)} {event.get('title')} "
            f"严重度 {event.get('severity') or '未标'} 影响面 {event.get('scope')}\n"
            f"  摘要：{(event.get('summary') or '（无）')[:500]}\n"
            f"  分支：{'；'.join(branches) or '（无）'}"
        )
    inbox = _inbox_sig(vault)
    if inbox:
        names = "、".join(item.split(":", 1)[0] for item in inbox[-3:])
        blocks.append(f"收件箱里新收下、尚未写成事件的材料：{names}")
    blocks.append(
        "只返回一个 JSON 对象，不要加说明：\n"
        '{"headline":"一句结论","holdings":[{"symbol":"TSM","stance":"持有","impact":"一句：为什么是这个仓位"}],'
        '"ahead":[{"title":"事件","when":"何时","effect":"会怎样打到哪些持仓"}]}\n'
        "stance 只能是「加仓」「减仓」「持有」三者之一。每只持仓都要有，这就是下一步操作。\n"
        "impact 只写一句原因，对着事件说。不要写复核笔记、交给编辑、写入页面、整理收件箱。\n"
        "不写目标价、股数或成交指令。分支把握不是市场价格。模板示例不要当成事实，也不要据此改仓位。材料里没有的，不要编。"
    )
    return "\n".join(blocks)


def _parse(raw: str) -> dict:
    text = raw.strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("简报不是 JSON")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("简报不是 JSON")
    return data


def _stance(value: str) -> str:
    raw = str(value or "").strip()
    for label in ("加仓", "减仓", "持有"):
        if raw.startswith(label):
            return label
    return {
        "add": "加仓",
        "buy": "加仓",
        "trim": "减仓",
        "sell": "减仓",
        "hold": "持有",
    }.get(raw.casefold(), "持有")


def _clean(vault: Path, parsed: dict) -> dict:
    allowed = {row["symbol"] for row in _holdings(vault)}
    names = {row["symbol"]: row.get("name") or row["symbol"] for row in _holdings(vault)}
    holdings = []
    seen = set()
    for item in parsed.get("holdings") or []:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol") or "").upper()
        if symbol not in allowed or symbol in seen:
            continue
        seen.add(symbol)
        holdings.append({
            "symbol": symbol,
            "name": names[symbol],
            "stance": _stance(item.get("stance") or item.get("next") or ""),
            "impact": str(item.get("impact") or "").strip()[:240],
        })
    for symbol in allowed:
        if symbol not in seen:
            holdings.append({"symbol": symbol, "name": names[symbol], "stance": "持有", "impact": ""})
    holdings.sort(key=lambda row: ({"减仓": 0, "加仓": 1, "持有": 2}[row["stance"]], row["symbol"]))
    ahead = []
    for item in parsed.get("ahead") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        ahead.append({
            "title": title[:120],
            "when": str(item.get("when") or "").strip()[:160],
            "effect": str(item.get("effect") or "").strip()[:400],
        })
        if len(ahead) >= 6:
            break
    return {
        "headline": str(parsed.get("headline") or "").strip()[:200],
        "holdings": holdings,
        "ahead": ahead,
    }


_BOOK_THEMES = (
    ("估值", re.compile(r"估值|折现|倍数|长久期")),
    ("出口许可", re.compile(r"出口|管制|许可|口径|对华|突然收紧")),
    ("资本开支", re.compile(r"资本开支|光纤|缓建|投片")),
    ("订单与指引", re.compile(r"指引|订单|代工|ASIC")),
    ("交易结构", re.compile(r"合并|报价")),
)


def _theme_of(note: str) -> str:
    for name, pattern in _BOOK_THEMES:
        if pattern.search(note):
            return name
    return "其他"


def _open_research(vault: Path) -> list[dict]:
    chosen = []
    for event in read_events(vault):
        if event.get("hypothetical") or event.get("status") == "closed":
            continue
        if event.get("impact_phase") in {"faded", "priced_in"}:
            continue
        chosen.append(event)
    return chosen


def _side_notes(vault: Path, symbol: str, key: str) -> list[str]:
    notes = []
    seen = set()
    for event in _open_research(vault):
        for branch in event.get("scenarios") or []:
            for side in branch.get(key) or []:
                if str(side.get("kind") or "stock") != "stock":
                    continue
                if str(side.get("name") or "").upper() != symbol:
                    continue
                text = str(side.get("note") or "").strip()
                if not text or text in seen:
                    continue
                seen.add(text)
                notes.append(text)
    return notes


_GROUP_ORDER = ("半导体", "网络与光连接", "航天", "消费电子", "云与软件", "其他")
_READ_ORDER = ("NVDA", "AVGO", "TSM", "ANET", "GLW", "SPCX", "AAPL")
_STACK_GROUPS = {"半导体", "网络与光连接"}
_GROWTH = {
    "NVDA": "加速器",
    "AVGO": "定制芯片",
    "TSM": "先进制程",
    "ANET": "集群网络",
    "GLW": "数据中心光纤",
    "SPCX": "星链",
}
_MOAT = {
    "NVDA": "CUDA 生态",
    "AVGO": "定制 ASIC 与交换芯片",
    "TSM": "先进制程与先进封装",
    "ANET": "集群以太网",
    "GLW": "数据中心光纤",
    "SPCX": "发射与星链",
    "AAPL": "消费电子与自研芯片",
}


def _book_group(sector: str) -> str:
    text = str(sector or "").lower()
    if "semiconductor" in text:
        return "半导体"
    if "network" in text or "optical" in text:
        return "网络与光连接"
    if "aero" in text:
        return "航天"
    if "consumer" in text:
        return "消费电子"
    if "cloud" in text or "software" in text or "internet" in text:
        return "云与软件"
    return "其他"


def _role_line(line: str) -> str:
    text = str(line or "").strip()
    for prefix in ("苹果。", "博通。", "康宁。", "SpaceX。", "Arista。"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    if text.startswith("这是持仓。"):
        text = text[len("这是持仓。"):]
    if text.startswith("这只持仓看"):
        text = "看" + text[len("这只持仓看"):]
    sentence = re.split(r"[。；]", text, maxsplit=1)[0].strip()
    return sentence[:34] + "…" if len(sentence) > 34 else sentence


def _profiled(vault: Path, holdings: list[dict]) -> list[dict]:
    book = {str(row.get("ticker") or "").upper(): row for row in read_companies(vault)}
    rows = []
    for item in holdings:
        symbol = str(item.get("symbol") or "").upper()
        if not symbol:
            continue
        extra = book.get(symbol) or {}
        rows.append({
            "symbol": symbol,
            "stance": item.get("stance") or "持有",
            "sector": extra.get("sector") or "",
            "group": _book_group(str(extra.get("sector") or "")),
            "role": _role_line(str(extra.get("line") or "")),
            "good": _side_notes(vault, symbol, "bullish"),
            "bad": _side_notes(vault, symbol, "bearish"),
        })
    rank = {"减仓": 0, "加仓": 1, "持有": 2}
    rows.sort(key=lambda row: (rank.get(row["stance"], 9), _GROUP_ORDER.index(row["group"]) if row["group"] in _GROUP_ORDER else 9, row["symbol"]))
    return rows


def _book_lines(vault: Path, holdings: list[dict]) -> list[str]:
    rows = _profiled(vault, holdings)
    lines = ["## 建议", ""]
    if not rows:
        lines.append("还没有持仓。")
        return lines
    held = sum(1 for row in rows if row["stance"] == "持有")
    if held == len(rows):
        lines.append("维持持有")
        lines.append("")
        lines.append(f"{len(rows)} 只都还没落到要改仓的一支。分支落地之前，不加不减。")
    else:
        trimmed = [row["symbol"] for row in rows if row["stance"] == "减仓"]
        added = [row["symbol"] for row in rows if row["stance"] == "加仓"]
        lines.append("先减仓" if trimmed else "有可以加的")
        lines.append("")
        bits = []
        if trimmed:
            bits.append("减仓 " + "、".join(trimmed))
        if added:
            bits.append("加仓 " + "、".join(added))
        rest = [row["symbol"] for row in rows if row["stance"] == "持有"]
        if rest:
            bits.append("持有 " + "、".join(rest))
        lines.append("。".join(bits) + "。")
    lines.append("")
    for row in rows:
        lines.append(f"- {row['stance']} {row['symbol']} · {row['group']}。{row['role']}")
    stack = [row["symbol"] for row in rows if row["group"] in _STACK_GROUPS]
    held = {row["symbol"] for row in rows}
    growth = [_GROWTH[symbol] for symbol in _READ_ORDER if symbol in held and symbol in _GROWTH]
    moat = [_MOAT[symbol] for symbol in _READ_ORDER if symbol in held and symbol in _MOAT]
    quiet = [row["symbol"] for row in rows if not row["good"] and not row["bad"]]
    lines.extend(["", "## 综合测评", "", "### 集中度", ""])
    title = "集中在数据中心建设" if len(stack) / len(rows) >= 0.6 else "行业还分开"
    lines.append(title)
    lines.append("")
    lines.append(f"{len(rows)} 只里有 {len(stack)} 只落在半导体、网络和光纤：{'、'.join(stack) or '没有'}。它们吃的是同一轮数据中心建设。")
    if any(row["symbol"] == "SPCX" for row in rows):
        lines.append("SPCX 记在航天，发射和星链不跟芯片周期走；笔记里的算力一段仍会从需求侧碰到这条建设。")
    if any(row["symbol"] == "AAPL" for row in rows):
        lines.append("AAPL 在消费电子，是这条建设外面的一只。")
    lines.extend(["", "### 增长", "", "优势是增长还在往前", ""])
    growth_line = "、".join(growth) + "，笔记写的是需求还在加。优势在增长还没走完。" if growth else "现有持仓的笔记里还没有写成这条建设。"
    if any(row["symbol"] == "AAPL" for row in rows):
        growth_line += "AAPL 看的是消费电子出货，不把这条增速算到它头上。"
    lines.append(growth_line)
    lines.extend(["", "### 风险", "", "劣势是风险绑在一起", ""])
    risk = "同一条建设被估值、资本开支和出口许可一起牵动。一条收紧，这条上的名字会在同一支里同时承压。"
    if any(row["symbol"] == "SPCX" for row in rows):
        risk += " SPCX 的合并条款另计，还没落地。"
    if quiet:
        risk += " " + "、".join(quiet) + " 没有被写进这些分支。"
    lines.append(risk)
    lines.extend(["", "### 护城河", ""])
    lines.append("护城河较深" if moat and len(moat) == len(rows) else "护城河看位置")
    lines.append("")
    lines.append(("、".join(moat) + "。这些位置都写在公司笔记里，难被另一只随手换掉。深浅就按这些位置来读。") if moat else "公司笔记里还没有写下这些位置。")
    lines.extend(["", "### 共同暴露", ""])
    symbols = {row["symbol"] for row in rows}
    good = _theme_symbols(vault, symbols, "bullish")
    bad = _theme_symbols(vault, symbols, "bearish")
    order = [name for name, _pattern in _BOOK_THEMES] + ["其他"]
    themes = sorted(set(good) | set(bad), key=lambda name: order.index(name) if name in order else len(order))
    if not themes:
        lines.append("现有情景还没有写成要一起动的持仓。")
    for theme in themes:
        up = good.get(theme) or []
        down = bad.get(theme) or []
        names = up + [symbol for symbol in down if symbol not in up]
        side = "两侧都写着" if up and down else "只写着利好" if up else "只写着利空"
        lines.append(f"- {theme}：{'、'.join(names)}。{side}")
    return lines


def _theme_symbols(vault: Path, symbols: set[str], key: str) -> dict[str, list[str]]:
    buckets: dict[str, list[str]] = {}
    for event in _open_research(vault):
        for branch in event.get("scenarios") or []:
            for side in branch.get(key) or []:
                name = str(side.get("name") or "").upper()
                note = str(side.get("note") or "").strip()
                if name not in symbols or not note:
                    continue
                theme = _theme_of(note)
                bucket = buckets.setdefault(theme, [])
                if name not in bucket:
                    bucket.append(name)
    return buckets


def _write_markdown(vault: Path, brief: dict) -> None:
    lines = [
        "---",
        "type: brief",
        f"updated: {brief.get('updated') or ''}",
        "tags:",
        "  - holdings",
        "---",
        "",
        "# 综合简报",
        "",
    ]
    lines.extend(_book_lines(vault, brief.get("holdings") or []))
    lines.extend(["", "## 上次结论", "", brief.get("headline") or "", "", "## 相对上次", ""])
    if not brief.get("changes"):
        lines.append("（没有列出的变动）")
        lines.append("")
    for note in brief.get("changes") or []:
        lines.append(f"- {note}")
    lines.append("")
    path = vault / "Holdings" / "brief.md"
    path.write_text("\n".join(lines), encoding="utf-8")


def refresh(vault: Path, force: bool = False) -> dict:
    global _running
    with _lock:
        if _running:
            current = snapshot(vault)
            current["refreshing"] = True
            return current
        fp = fingerprint(vault)
        stored = _align(vault, _load(vault), fp)
        changed = stored.get("fingerprint") != fp or not stored.get("headline")
        daily = _daily_due(stored)
        if not force and _cooling(stored):
            return snapshot(vault)
        if not force and not changed and not daily:
            return snapshot(vault)
        reason = "手动重写" if force else ("事件变动" if changed else "固定日更")
        _running = True
    try:
        holdings, ahead, changes = _compose(vault, stored)
        headline = "这些事件还没落到某一支，持仓保持持有。"
        if ahead or holdings:
            try:
                import server

                raw = server.ask_desk(vault, _headline_prompt(holdings, ahead))
                parsed = _parse(raw)
                text = str(parsed.get("headline") or "").strip()
                if text:
                    headline = text[:200]
            except Exception as exc:
                _note("warn", f"综合简报的一句结论没有写成，仓位仍按情景树 · {str(exc)[:120]}")
        now = _now()
        brief = {
            "headline": headline,
            "holdings": holdings,
            "ahead": ahead,
            "changes": changes,
            "updated": now.isoformat(timespec="minutes"),
            "fingerprint": fp,
            "watch": WATCH,
            "reason": reason,
            "error": "",
        }
        if now.hour >= DAILY_HOUR:
            brief["daily_on"] = now.date().isoformat()
        else:
            brief["daily_on"] = str(stored.get("daily_on") or "")
        _save(vault, brief)
        _write_markdown(vault, brief)
        _note("info", f"综合简报已更新 · {reason}")
        return snapshot(vault)
    except Exception as exc:
        stored = _load(vault)
        stored["error"] = str(exc)[:180]
        stored["retry_after"] = (_now() + timedelta(minutes=RETRY_MINUTES)).isoformat(timespec="minutes")
        _save(vault, stored)
        _note("warn", f"综合简报没有写成 · {stored['error']}")
        if force:
            raise
        return snapshot(vault)
    finally:
        with _lock:
            _running = False


def _loop(vault: Path) -> None:
    if _stop.wait(30):
        return
    while not _stop.is_set():
        try:
            import lifecycle

            lifecycle.sweep(vault)
        except Exception as exc:
            _note("warn", f"事件生命周期没有跑成 · {exc}")
        try:
            import rereason
            followed = rereason.sync(vault)
            if followed:
                _note("info", f"事件有进展，已重推 {followed} 条")
        except Exception as exc:
            _note("warn", f"事件进展没有写进推理 · {exc}")
        try:
            refresh(vault)
        except Exception as exc:
            _note("warn", f"综合简报没有写成 · {exc}")
        if _stop.wait(CHECK_SECONDS):
            return


def start(vault: Path) -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _align(vault, _load(vault), fingerprint(vault))
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(vault,), name="briefing", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
