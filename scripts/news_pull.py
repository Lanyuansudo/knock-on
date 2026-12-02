"""程序拉取新闻订阅，用观察和持仓的关键词筛选，再请抓取角色决定是否收进收件箱。

默认每 60 分钟一轮。模型只在两处被调用：名单变化时更新关键词，以及筛中的少数材料要不要收下。
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import threading
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
from xml.etree import ElementTree

import agents
import analyze_event as ae
import sources

INTERVAL_MINUTES = 60
JUDGE_CAP = 8
ANALYZE_CAP = 3
PER_SOURCE = 20
MAX_AGE = timedelta(days=3)
BOOK_AGE = timedelta(days=14)
EARNINGS_AHEAD = 21
EARNINGS_WATCH = 63
KEYWORD_STALE = timedelta(days=7)
SEEN_CAP = 600
UA = "Knock-on research fetch (local desk)"
CALENDAR_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
SEC_UA = "Knock-on research local@knock-on.invalid"

# 这些来源有稳定订阅。首页仍以 sources.yaml 的 home 为准，状态灯不改。
RSS = {
    "bbc": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "fed": "https://www.federalreserve.gov/feeds/press_monetary.xml",
    "bis": "https://www.federalregister.gov/api/v1/documents.rss?conditions%5Bagencies%5D%5B%5D=industry-and-security-bureau&order=newest&per_page=20",
    "ofac": "https://www.federalregister.gov/api/v1/documents.rss?conditions%5Bagencies%5D%5B%5D=foreign-assets-control-office&order=newest&per_page=20",
    "npr-elections": "https://feeds.npr.org/1014/rss.xml",
    "govinfo": "https://www.govinfo.gov/rss/bills.xml",
}
EDGAR_FORMS = {"8-K", "8-K/A", "10-K", "10-K/A", "10-Q", "10-Q/A", "6-K", "6-K/A", "20-F", "20-F/A", "40-F", "S-1", "425"}
BOOK_WORDS = ("FOMC", "Federal Reserve", "美联储", "议息")
THEME_WORDS = {
    "export-control": ("export control", "entity list", "BIS", "出口管制", "先进计算"),
    "sanctions": ("OFAC", "sanctions", "制裁"),
    "election": ("election", "midterm", "选举"),
}
DROP_NAME = {
    "inc", "corp", "corporation", "company", "co", "ltd", "limited", "group", "class", "the", "and",
    "holding", "holdings", "incorporated", "plc", "llc", "nv", "sa", "ag",
}


class Outage(RuntimeError):
    """连续出站失败。这一轮不再继续拉。"""


_outage_streak = 0


def _reset_outage() -> None:
    global _outage_streak
    _outage_streak = 0


def _guard_outage() -> None:
    if _outage_streak >= 3:
        raise Outage("出站连续失败，这一轮停止再拉")


def _count_outage(exc: BaseException) -> None:
    global _outage_streak
    text = str(exc).casefold()
    if any(part in text for part in ("unreachable", "timed out", "timeout", "errno", "temporary failure", "connection reset", "eof occurred")):
        _outage_streak += 1
DENY = {
    "news", "update", "market", "markets", "stock", "stocks", "company", "shares", "share",
    "said", "says", "report", "world", "china", "chinese", "america", "american", "the",
    "and", "for", "with", "new", "ai", "us", "usa", "price", "prices", "trading",
    "investor", "investors", "today", "week",
}

_stop = threading.Event()
_thread: threading.Thread | None = None


def _log_dir() -> Path:
    raw = os.environ.get("KNOCK_LOG_DIR", "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parent.parent / "logs"


def _note(level: str, message: str) -> None:
    print(message)
    try:
        import server
    except ImportError:
        return
    log = getattr(server, "RUNLOG", None)
    if log is not None:
        log.add(level, message)


def interval_seconds() -> int:
    raw = os.environ.get("KNOCK_FETCH_MINUTES", "").strip()
    minutes = INTERVAL_MINUTES
    if raw:
        try:
            minutes = int(raw)
        except ValueError:
            minutes = INTERVAL_MINUTES
    return min(180, max(30, minutes)) * 60


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(node: ElementTree.Element, name: str) -> str:
    for child in list(node):
        if _local(child.tag) == name and child.text:
            return child.text.strip()
    return ""


def _plain(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _when(value: str) -> date | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        return parsedate_to_datetime(text).date()
    except (TypeError, ValueError, IndexError):
        pass
    matched = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if matched:
        try:
            return date.fromisoformat(matched.group(1))
        except ValueError:
            return None
    return None


def _get(url: str, sec: bool = False, limit: int = 1_500_000) -> bytes:
    global _outage_streak
    _guard_outage()
    request = urllib.request.Request(url, headers={"User-Agent": SEC_UA if sec else UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            body = response.read(limit)
    except Outage:
        raise
    except Exception as exc:
        _count_outage(exc)
        raise
    _outage_streak = 0
    return body


def _lead_name(symbol: str, name: str, aliases: list[str]) -> str:
    """公司新闻用的检索名。不用 Holding、Inc. 这种法律后缀。"""
    latin = []
    for alias in aliases:
        text = str(alias).strip()
        if len(text) < 3 or not text.isascii() or text.upper() == symbol or text.casefold() in DROP_NAME:
            continue
        latin.append(text)
    latin.sort(key=len, reverse=True)
    if latin:
        return latin[0]
    for word in _name_words(name):
        if " " in word or word.casefold() in DROP_NAME or word.upper() == symbol or not word.isascii():
            continue
        return word
    return symbol


def _fresh(when: date | None, today: date, window: timedelta = MAX_AGE) -> bool:
    if when is None:
        return False
    return today - window <= when <= today + timedelta(days=1)


def _rss_items(source_id: str, url: str, today: date, window: timedelta = MAX_AGE) -> list[dict]:
    root = ElementTree.fromstring(_get(url).lstrip(b"\xef\xbb\xbf \t\r\n"))
    items = []
    for node in root.iter():
        if _local(node.tag) != "item":
            continue
        title = _plain(_child_text(node, "title"))
        link = _child_text(node, "link") or _child_text(node, "guid")
        summary = _plain(_child_text(node, "description"))[:700]
        when = _when(_child_text(node, "pubDate") or _child_text(node, "date"))
        if not title or not link or not _fresh(when, today, window):
            continue
        items.append({"source": source_id, "title": title, "url": link, "summary": summary, "when": when})
        if len(items) >= PER_SOURCE:
            break
    return items


def _ticker_map() -> dict[str, int]:
    path = _log_dir() / "sec-tickers.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and datetime.now().timestamp() - path.stat().st_mtime < 7 * 86400:
        try:
            return {key: int(value) for key, value in json.loads(path.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError):
            pass
    raw = json.loads(_get("https://www.sec.gov/files/company_tickers.json", sec=True).decode("utf-8"))
    mapped = {}
    for row in raw.values():
        if isinstance(row, dict) and row.get("ticker") and row.get("cik_str"):
            mapped[str(row["ticker"]).upper()] = int(row["cik_str"])
    path.write_text(json.dumps(mapped), encoding="utf-8")
    os.chmod(path, 0o600)
    return mapped


def _edgar_items(symbols: list[str], today: date) -> list[dict]:
    wanted = [symbol for symbol in symbols if re.fullmatch(r"[A-Z]{1,5}", symbol)]
    if not wanted:
        return []
    try:
        mapping = _ticker_map()
    except Exception as exc:
        _note("warn", f"证券申报代码表没有取到 · {exc}")
        return []
    items = []
    for symbol in wanted:
        cik = mapping.get(symbol)
        if not cik:
            continue
        try:
            payload = json.loads(_get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", sec=True).decode("utf-8"))
        except Exception as exc:
            _note("warn", f"{symbol} 的申报没有取到 · {exc}")
            continue
        recent = ((payload.get("filings") or {}).get("recent") or {})
        forms = recent.get("form") or []
        dates = recent.get("filingDate") or []
        accessions = recent.get("accessionNumber") or []
        docs = recent.get("primaryDocument") or []
        descriptions = recent.get("primaryDocDescription") or []
        kept = 0
        for index, form in enumerate(forms):
            if kept >= 4:
                break
            if str(form) not in EDGAR_FORMS or index >= len(accessions) or index >= len(docs):
                continue
            when = _when(dates[index] if index < len(dates) else "")
            if not _fresh(when, today):
                continue
            accession = str(accessions[index]).replace("-", "")
            document = str(docs[index])
            url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
            blurb = str(descriptions[index] if index < len(descriptions) else "").strip()
            name = str(payload.get("name") or symbol)
            title = f"{symbol} {form}" if not blurb or blurb == form else f"{symbol} {form} {blurb}"
            items.append({
                "source": "edgar",
                "title": title,
                "url": url,
                "summary": f"{name} filed {form}. {blurb}".strip(),
                "when": when,
            })
            kept += 1
    return items


def _book_queries(vault: Path) -> list[tuple[str, str, str]]:
    raw = ae.load_watchlist(vault)
    aliases: dict[str, list[str]] = {}
    for key, value in (raw.get("aliases") or {}).items():
        aliases.setdefault(str(value).upper(), []).append(str(key))
    rows = sorted(_book_rows(vault), key=lambda row: not row["holding"])
    queries = []
    for row in rows:
        names = aliases.get(row["symbol"], [])
        bits = [row["symbol"], _lead_name(row["symbol"], row["name"], names)]
        for alias in names:
            if any("\u4e00" <= char <= "\u9fff" for char in alias) and alias.casefold() not in {bit.casefold() for bit in bits}:
                bits.append(alias)
                break
        kept = []
        for bit in bits:
            if bit and bit.casefold() not in {item.casefold() for item in kept}:
                kept.append(bit)
        queries.append((row["symbol"], " OR ".join(kept[:4]), _lead_name(row["symbol"], row["name"], names)))
    return queries


def _oversight_score(title: str) -> int:
    text = title.casefold()
    score = 0
    for word in ("testify", "testifies", "testified", "testimony", "hearing", "congress", "senate", "subpoena", "export control"):
        if word in text:
            score += 2
    for word in ("what if", "what happens", "could be worth", "should you buy", "motley fool", "scandal"):
        if word in text:
            score -= 3
    if "hearing loss" in text or "amber alert" in text:
        score -= 5
    return score


def _title_names_book(item: dict, vault: Path) -> bool:
    title = item["title"].casefold()
    symbol = str(item.get("symbol") or "")
    if symbol and symbol.casefold() in title:
        return True
    raw = ae.load_watchlist(vault)
    for key, value in (raw.get("aliases") or {}).items():
        if str(value).upper() == symbol and str(key).casefold() in title:
            return True
    return False


def _development(title: str) -> int:
    text = title.casefold()
    score = 0
    for word in ("appoint", "director", "committee", "reports", "talks", "bloomberg", "financial times"):
        if word in text:
            score += 2
    for word in ("what if", "what happens", "could be worth", "should you buy", "motley fool", "undervalued", "polymarket"):
        if word in text:
            score -= 3
    return score


def _news_url(query: str) -> str:
    return (
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote(query)
        + "&hl=en-US&gl=US&ceid=US:en"
    )


def _book_news(vault: Path, today: date) -> list[dict]:
    found: list[dict] = []
    seen: set[str] = set()

    def take(query: str, limit: int, hot: bool, symbol: str, holding: bool, kind: str) -> None:
        try:
            batch = _rss_items("book-news", _news_url(query), today, BOOK_AGE)
        except Outage:
            raise
        except Exception as exc:
            _note("warn", f"{query} 的公司新闻没有拉到 · {exc}")
            return
        if hot:
            rank = _oversight_score if kind == "oversight" else _development
            batch.sort(key=lambda item: (rank(item["title"]), item["when"] or date.min), reverse=True)
        kept = 0
        for item in batch:
            if item["url"] in seen:
                continue
            seen.add(item["url"])
            item["hot"] = hot
            item["kind"] = kind
            item["symbol"] = symbol
            item["holding"] = holding
            found.append(item)
            kept += 1
            if kept >= limit:
                break

    for symbol, query, name in _book_queries(vault):
        holding = symbol in {row["symbol"] for row in _book_rows(vault) if row["holding"]}
        try:
            take(
                f"{name} (Congress OR hearing OR testify OR testimony OR \"export control\")",
                2, True, symbol, holding, "oversight",
            )
            take(f"{name} (merger OR acquisition OR takeover OR \"merger talks\")", 4 if holding else 2, True, symbol, holding, "deal")
            take(query, 2 if holding else 1, False, symbol, holding, "general")
        except Outage:
            _note("warn", "出站中断，剩下的公司新闻这一轮不拉")
            break
    found.sort(key=lambda item: (bool(item.get("hot")), item["when"] or date.min), reverse=True)
    return found


def _book_rows(vault: Path) -> list[dict]:
    raw = ae.load_watchlist(vault)
    rows = []
    for item in raw.get("tickers") or []:
        if isinstance(item, str):
            rows.append({"symbol": item.upper(), "name": "", "holding": False, "themes": []})
            continue
        if not isinstance(item, dict) or not item.get("symbol"):
            continue
        holding = bool(item.get("holding"))
        if item.get("watch") is False and not holding:
            continue
        rows.append({
            "symbol": str(item["symbol"]).upper(),
            "name": str(item.get("name") or "").strip(),
            "holding": holding,
            "themes": [str(theme) for theme in (item.get("themes") or [])],
        })
    return rows


def _fingerprint(vault: Path) -> str:
    raw = ae.load_watchlist(vault)
    lines = []
    for row in _book_rows(vault):
        lines.append("|".join([row["symbol"], str(row["holding"]), row["name"], ",".join(row["themes"])]))
    aliases = raw.get("aliases") or {}
    lines.append("#" + ",".join(f"{key}={aliases[key]}" for key in sorted(aliases, key=str)))
    _, nodes = sources.load_book(vault)
    for node in nodes:
        lines.append("~" + str(node.get("ticker") or node.get("name") or ""))
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:16]


def _name_words(name: str) -> list[str]:
    words = []
    for part in re.split(r"[\s,/]+", name):
        token = part.strip(" .")
        if len(token) < 3 or token.casefold() in DROP_NAME:
            continue
        words.append(token)
    if name and len(name) >= 3:
        words.append(name)
    return words


def mechanical_keywords(vault: Path) -> list[str]:
    raw = ae.load_watchlist(vault)
    rows = _book_rows(vault)
    found: list[str] = []

    def add(value: str) -> None:
        text = value.strip()
        if len(text) < 3 or text.casefold() in DENY:
            return
        if text.casefold() not in {item.casefold() for item in found}:
            found.append(text)

    for row in rows:
        add(row["symbol"])
        for word in _name_words(row["name"]):
            add(word)
        for theme in row["themes"]:
            for word in THEME_WORDS.get(theme, ()):
                add(word)
    if rows:
        for word in BOOK_WORDS:
            add(word)
    for alias in (raw.get("aliases") or {}):
        add(str(alias))
    _, nodes = sources.load_book(vault)
    for node in nodes:
        add(str(node.get("ticker") or ""))
        add(str(node.get("name") or ""))
    return found[:80]


def _keywords_path(vault: Path) -> Path:
    return vault / "System" / "keywords.yaml"


def _load_added(vault: Path, fingerprint: str) -> tuple[list[str], datetime | None, bool]:
    path = _keywords_path(vault)
    if not path.is_file():
        return [], None, False
    text = path.read_text(encoding="utf-8")
    book = ""
    updated = None
    added: list[str] = []
    in_added = False
    for line in text.splitlines():
        if line.startswith("book:"):
            book = line.split(":", 1)[1].strip()
        elif line.startswith("updated:"):
            try:
                updated = datetime.fromisoformat(line.split(":", 1)[1].strip())
            except ValueError:
                updated = None
        elif line.startswith("added_by_model:"):
            in_added = True
        elif in_added and line.startswith("  - "):
            added.append(line[4:].strip().strip('"'))
        elif in_added and line and not line.startswith(" "):
            in_added = False
    current = book == fingerprint
    if not current:
        return [], updated, False
    junk = {"phrase", "keyword", "keywords", "短语"}
    added = [item for item in added if item.casefold() not in junk]
    return added, updated, True


def _write_added(vault: Path, fingerprint: str, added: list[str]) -> None:
    path = _keywords_path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 程序重写。观察页或持仓页一变，下一轮会重新生成。不必手改。",
        f"updated: {datetime.now().astimezone().isoformat(timespec='seconds')}",
        f"book: {fingerprint}",
        "added_by_model:",
    ]
    if added:
        lines.extend(f"  - {ae._yaml_scalar(item)}" for item in added)
    else:
        lines.append("  []")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _keyword_messages(rows: list[dict], aliases: dict, nodes: list[dict]) -> list[dict[str, str]]:
    lines = []
    for row in rows:
        flag = "持仓" if row["holding"] else "观察"
        themes = "、".join(row["themes"]) or "无"
        lines.append(f"- {row['symbol']} {row['name']} {flag} 主题:{themes}")
    alias_line = "、".join(f"{key}→{value}" for key, value in aliases.items()) or "无"
    node_line = "、".join(str(node.get("ticker") or node.get("name") or "") for node in nodes[:24]) or "无"
    system = (
        "你只为个人研究笔记补充新闻标题里会出现的关键词。"
        "不要分析事件，不要给买卖指令。输出必须是合法 JSON。"
    )
    user = (
        "名单：\n" + "\n".join(lines) + "\n"
        f"别名：{alias_line}\n产业链节点（仅持仓）：{node_line}\n\n"
        "返回一个 JSON 对象：{\"keywords\":[\"短语\"]}。\n"
        "最多 16 个。中英都可以。要能出现在标题里，例如产品名、法案名、具体管制说法。\n"
        "不要重复代码和公司全名。不要用单独的 China、market、stock、AI、news 这种过宽的词。"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _parse_json(raw: str) -> dict:
    text = raw.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)
    else:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            text = text[start:end + 1]
    text = re.sub(r",\s*([}\]])", r"\1", text)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("模型 JSON 根节点不是对象。")
    return data


def _accept_keyword(value: str, existing: list[str]) -> str:
    text = re.sub(r"\s+", " ", str(value)).strip(" .,:;\"'")
    if not (3 <= len(text) <= 40) or any(char in text for char in "\n\r|#"):
        return ""
    if text.casefold() in DENY or text.casefold() in {"phrase", "keyword", "keywords", "短语"}:
        return ""
    if text.casefold() in {item.casefold() for item in existing}:
        return ""
    return text


def refresh_keywords(vault: Path, cfg: dict, fingerprint: str, dry: bool) -> list[str]:
    mechanical = mechanical_keywords(vault)
    added, updated, current = _load_added(vault, fingerprint)
    stale = (not current) or updated is None or datetime.now().astimezone() - updated.astimezone() >= KEYWORD_STALE
    if not stale:
        return _merge(mechanical, added)
    if dry:
        return mechanical
    raw_book = ae.load_watchlist(vault)
    _, nodes = sources.load_book(vault)
    try:
        raw, _model = agents.complete(
            cfg, "fetcher",
            _keyword_messages(_book_rows(vault), raw_book.get("aliases") or {}, nodes),
            max_tokens=400,
        )
        parsed = _parse_json(raw)
    except Exception as exc:
        _note("warn", f"关键词没有更新，这一轮只用名单里的词 · {exc}")
        return _merge(mechanical, added)
    fresh: list[str] = []
    for item in parsed.get("keywords") or []:
        text = _accept_keyword(item, mechanical + fresh)
        if text:
            fresh.append(text)
        if len(fresh) >= 16:
            break
    _write_added(vault, fingerprint, fresh)
    return _merge(mechanical, fresh)


def _merge(mechanical: list[str], added: list[str]) -> list[str]:
    found = list(mechanical)
    for item in added:
        if item.casefold() not in {word.casefold() for word in found}:
            found.append(item)
    return found


def _matches(text: str, keywords: list[str]) -> bool:
    for word in keywords:
        if re.search(r"[\u4e00-\u9fff]", word):
            if word.casefold() in text.casefold():
                return True
            continue
        if len(word) <= 4:
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])", text, re.I):
                return True
        elif word.casefold() in text.casefold():
            return True
    return False


def _seen_path() -> Path:
    return _log_dir() / "fetch-seen.json"


def _state_path() -> Path:
    return _log_dir() / "fetch-state.json"


def _load_seen() -> list[str]:
    path = _seen_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    urls = data.get("urls") if isinstance(data, dict) else None
    return [str(item) for item in urls or []]


def _save_seen(urls: list[str]) -> None:
    path = _seen_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"urls": urls[-SEEN_CAP:]}), encoding="utf-8")
    os.chmod(path, 0o600)


def _load_state() -> dict:
    path = _state_path()
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _save_state(payload: dict) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    os.chmod(path, 0o600)


def _calendar_cache_path() -> Path:
    return _log_dir() / "earnings-calendar.json"


def _load_calendar_cache() -> dict:
    path = _calendar_cache_path()
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _save_calendar_cache(cache: dict) -> None:
    path = _calendar_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache), encoding="utf-8")
    os.chmod(path, 0o600)


def _calendar_rows(day: date, cache: dict) -> list[dict]:
    key = day.isoformat()
    cached = cache.get(key)
    now = datetime.now().timestamp()
    if isinstance(cached, dict) and now - float(cached.get("at") or 0) < 12 * 3600:
        rows = cached.get("rows")
        return rows if isinstance(rows, list) else []
    global _outage_streak
    _guard_outage()
    url = f"https://api.nasdaq.com/api/calendar/earnings?date={key}"
    request = urllib.request.Request(url, headers={"User-Agent": CALENDAR_UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            raw = response.read(500_000)
    except Outage:
        raise
    except Exception as exc:
        _count_outage(exc)
        raise
    _outage_streak = 0
    payload = json.loads(raw.decode("utf-8"))
    rows = ((payload.get("data") or {}).get("rows") or [])
    if not isinstance(rows, list):
        rows = []
    cache[key] = {"at": now, "rows": rows}
    return rows


def _known_earnings(vault: Path) -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    root = vault / "Events"
    if not root.is_dir():
        return keys
    try:
        import yaml
    except ImportError:
        return keys
    for path in root.rglob("*.md"):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if not text.startswith("---"):
            continue
        parts = text.split("---", 2)
        if len(parts) < 3:
            continue
        try:
            meta = yaml.safe_load(parts[1]) or {}
        except Exception:
            continue
        if not isinstance(meta, dict) or str(meta.get("event_type") or "") != "earnings":
            continue
        day = str(meta.get("date") or "")[:10]
        tickers = [str(item).upper() for item in (meta.get("tickers") or []) if str(item).strip()]
        subject = str(meta.get("subject") or (tickers[0] if tickers else "")).upper()
        if subject and len(day) == 10:
            keys.add((subject, day))
    return keys


def _session_label(value: str) -> str:
    text = value.casefold()
    if "after" in text:
        return "盘后"
    if "pre" in text:
        return "盘前"
    return "时段未标明"


def _write_schedule(vault: Path, rows: list[dict]) -> None:
    """21 天窗口外的财报只记名单。内容没变就不改文件，避免触发简报重写。"""
    lines = [
        "# 程序重写。21 天内的财报会写成事件。更远的只记在这里，走进窗口后再分析。",
        "items:",
    ]
    if not rows:
        lines.append("  []")
    for row in rows:
        lines.append(f"  - symbol: {row['symbol']}")
        lines.append(f"    date: {row['date']}")
        lines.append(f"    session: {row['session']}")
        lines.append("    status: 未进窗口")
    text = "\n".join(lines) + "\n"
    path = vault / "System" / "earnings-schedule.yaml"
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return
    path.write_text(text, encoding="utf-8")


def _earnings_calendar(vault: Path, today: date) -> list[dict]:
    """未来三周内，名单上已排期、尚未公布的财报。更远的只记入窗口名单。只读日历，不调用模型。"""
    book = {row["symbol"]: row for row in _book_rows(vault)}
    if not book:
        return []
    known = _known_earnings(vault)
    cache = _load_calendar_cache()
    found: list[dict] = []
    later: list[dict] = []
    seen: set[tuple[str, str]] = set()
    complete = True
    denied = 0
    for offset in range(EARNINGS_WATCH + 1):
        day = today + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        try:
            rows = _calendar_rows(day, cache)
            denied = 0
        except Outage as exc:
            _note("warn", f"财报日历出站中断 · {exc}")
            complete = False
            break
        except Exception as exc:
            if "403" in str(exc) or "429" in str(exc):
                denied += 1
                if denied >= 3:
                    _note("warn", "财报日历拒绝继续访问，更远的日期这一轮不记")
                    complete = False
                    break
                continue
            _note("warn", f"{day.isoformat()} 的财报日历没有拉到 · {exc}")
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            symbol = str(row.get("symbol") or "").upper()
            key = (symbol, day.isoformat())
            if symbol not in book or key in known or key in seen:
                continue
            seen.add(key)
            name = str(row.get("name") or book[symbol]["name"] or symbol).strip()
            session = _session_label(str(row.get("time") or ""))
            quarter = str(row.get("fiscalQuarterEnding") or "").strip()
            forecast = str(row.get("epsForecast") or "").strip()
            estimates = str(row.get("noOfEsts") or "").strip()
            last_eps = str(row.get("lastYearEPS") or "").strip()
            last_day = str(row.get("lastYearRptDt") or "").strip()
            bits = [f"{name}（{symbol}）排在 {day.isoformat()} {session}公布财报。"]
            if quarter:
                bits.append(f"日历上的财季标签是 {quarter}。")
            if forecast:
                who = f"，{estimates} 家估计" if estimates else ""
                bits.append(f"日历上的一致预期每股收益是 {forecast}{who}。这不是公司自己的指引。")
            if last_eps or last_day:
                bits.append(f"上年同季日历记录 {last_eps}，上年公布日 {last_day}。")
            bits.append("业绩和下一季指引还没公布。第一问是这份业绩和指引把需求读成哪一种。不要把日历预期写成已经公布的数字。")
            if (day - today).days > EARNINGS_AHEAD:
                later.append({"symbol": symbol, "date": day.isoformat(), "session": session})
                continue
            found.append({
                "source": "book-news",
                "title": f"{symbol} 将于 {day.isoformat()} 公布财报",
                "url": f"https://api.nasdaq.com/api/calendar/earnings?date={day.isoformat()}#{symbol}",
                "summary": "".join(bits),
                "when": day,
                "kind": "earnings",
                "symbol": symbol,
                "holding": book[symbol]["holding"],
                "hot": True,
                "session": session,
                "quarter": quarter,
                "forecast": forecast,
                "estimates": estimates,
                "last_eps": last_eps,
                "last_day": last_day,
            })
    _save_calendar_cache(cache)
    if complete:
        later.sort(key=lambda item: (item["date"], item["symbol"]))
        _write_schedule(vault, later)
    return found


def _noise(title: str) -> bool:
    """低相关标题直接丢掉。换一篇报道也不会再收。"""
    text = f" {title.casefold()} "
    if any(part in text for part in (
        "tax hearing", "tax abatement", "school district", "college station", "csisd", " isd",
        "civic election", "increases position", "raises stake", "boosts stake", "increased its stake",
        "talent pipeline", "end-user computing", "euc division", "vmware",
        "hearing loss", "amber alert", "crypto briefing", "apple bowl",
    )):
        return True
    return "nationali" in text and any(part in text for part in ("could", "what if", "2028", "would"))


def _cn_name(vault: Path, symbol: str) -> str:
    raw = ae.load_watchlist(vault)
    for key, value in (raw.get("aliases") or {}).items():
        if str(value).upper() != symbol:
            continue
        if any("\u4e00" <= char <= "\u9fff" for char in str(key)):
            return str(key)
    return ""


def _named_symbols(vault: Path, text: str) -> list[str]:
    """标题里点到的持仓或观察，用来把跟帖归回已有笔记。"""
    folded = text.casefold()
    found: list[str] = []
    raw = ae.load_watchlist(vault)
    for key, value in (raw.get("aliases") or {}).items():
        token = str(key).casefold()
        symbol = str(value).upper()
        if len(token) < 4 or symbol in found:
            continue
        if token in folded:
            found.append(symbol)
    return found


def _roundup(title: str) -> bool:
    """一周前瞻、复盘清单不是一条新事件。"""
    text = title.casefold()
    return any(part in text for part in (
        "week ahead", "week in review", "things to watch", "stocks to watch",
        "本周前瞻", "一周前瞻", "本周展望",
    ))


def _price_recap(title: str) -> bool:
    """股价对一笔已经在讲的交易作出反应，不是新的宣布。"""
    text = title.casefold()
    return any(part in text for part in (
        "stock slides", "stock falls", "stock sinks", "stock rises", "stock jumps",
        "shares fall", "shares slide", "shares drop", "shares sink", "shares rise", "shares jump",
        "deal looms", "股价下滑", "股价下跌", "股价下挫", "股价上涨", "股价大涨",
    ))


def _market_wrap(title: str) -> bool:
    text = title.casefold().strip()
    return any(part in text for part in (
        "dow jones futures", "stock market today", "index jumps", "index surges",
        "semiconductor index", "futures:",
    ))


def _commentary(title: str) -> bool:
    text = title.casefold()
    return any(part in text for part in ("unlikely", "what it means", "here's why", "opinion"))


def _hearing_followup(title: str) -> bool:
    text = title.casefold()
    return any(word in text for word in ("testify", "testimony", "听证", "作证", "export control", "出口管制"))


def _open_catalyst(vault: Path, item: dict) -> Path | None:
    """同一代码、同一类、还开着的听证、财报或合并，不再开第二条。"""
    kind = str(item.get("kind") or "")
    symbol = str(item.get("symbol") or "").upper()
    wanted = {"earnings": "earnings", "oversight": "policy", "deal": "mna"}.get(kind)
    if not wanted or not symbol:
        return None
    symbols = [symbol]
    blob = f"{item.get('title') or ''} {item.get('summary') or ''}"
    for named in _named_symbols(vault, blob):
        if named not in symbols:
            symbols.append(named)
    root = vault / "Events"
    if not root.is_dir():
        return None
    try:
        import yaml
    except ImportError:
        return None
    incoming = str(item.get("title") or "").casefold()
    for path in root.rglob("*.md"):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if not text.startswith("---"):
            continue
        parts = text.split("---", 2)
        if len(parts) < 3:
            continue
        try:
            meta = yaml.safe_load(parts[1]) or {}
        except Exception:
            continue
        if not isinstance(meta, dict):
            continue
        if str(meta.get("status") or "") == "closed":
            continue
        if str(meta.get("impact_phase") or "") in {"faded", "priced_in"}:
            continue
        if str(meta.get("event_type") or "") != wanted:
            continue
        tickers = [str(token).upper() for token in (meta.get("tickers") or []) if str(token).strip()]
        subject = str(meta.get("subject") or (tickers[0] if tickers else "")).upper()
        if wanted == "earnings":
            if subject == symbol:
                return path
            continue
        if subject not in symbols and not any(token in tickers for token in symbols):
            continue
        if wanted == "policy":
            existing = str(meta.get("title") or "").casefold()
            hearing = any(word in existing for word in ("听证", "作证", "hearing", "testif", "testimony"))
            new_hearing = any(word in incoming for word in ("听证", "作证", "hearing", "testif", "testimony", "congress", "export control", "出口管制"))
            if hearing and new_hearing:
                return path
            continue
        return path
    return None


def _earnings_forecast(vault: Path, symbol: str, display: str, when: date) -> dict[str, float] | None:
    """新财报的三支概率只问研究助手。问不到就先空着，不写一套固定数字。"""
    prompt = (
        "[预测修订]\n"
        f"{display}（{symbol}）将在 {when.isoformat()} 公布财报。数字还没出来。\n"
        "只给这一问的三支预测概率，加总必须是 1。不要编造营收、利润或指引。\n"
        "A 指引上修。B 本季贴近日历预期，指引维持。C 指引下修，或项目推迟。\n"
        "只返回一个 JSON 对象："
        '{"confidences":{"A":0.4,"B":0.35,"C":0.25},"note":"一句"}\n'
        "没有把握就返回空的 confidences。note 不要用双引号。"
    )
    try:
        import server
        parsed = _parse_json(server.ask_desk(vault, prompt))
    except Exception as exc:
        _note("warn", f"{symbol} 的预测没有写成 · {str(exc)[:80]}")
        return None
    proposed = parsed.get("confidences") if isinstance(parsed, dict) else None
    if not isinstance(proposed, dict):
        return None
    meta = {
        "scenarios": [
            {"id": "A", "fork": "这份业绩和下一季指引把需求读成哪一种"},
            {"id": "B", "fork": "这份业绩和下一季指引把需求读成哪一种"},
            {"id": "C", "fork": "这份业绩和下一季指引把需求读成哪一种"},
        ]
    }
    accepted = _accepted_confidences(meta, proposed)
    if set(accepted) != {"A", "B", "C"}:
        return None
    return accepted


def _write_scheduled_earnings(vault: Path, item: dict) -> bool:
    """排定的财报直接写成事件。不调用模型。"""
    symbol = str(item.get("symbol") or "").upper()
    when = item.get("when")
    if not symbol or not isinstance(when, date):
        return False
    if (symbol, when.isoformat()) in _known_earnings(vault):
        return True
    book = {row["symbol"]: row for row in _book_rows(vault)}
    display = _cn_name(vault, symbol) or book.get(symbol, {}).get("name") or symbol
    held = bool(item.get("holding"))
    sector = ""
    company = vault / "Companies" / f"{symbol}.md"
    if company.is_file():
        try:
            import yaml
            head = company.read_text(encoding="utf-8").split("---", 2)
            meta = yaml.safe_load(head[1]) if len(head) >= 3 else {}
            sector = str((meta or {}).get("sector") or "").strip()
        except Exception:
            sector = ""
    title = f"{display} {when.month} 月 {when.day} 日公布财报"
    session = str(item.get("session") or "时段未标明")
    quarter = str(item.get("quarter") or "").strip()
    calendar_eps = str(item.get("forecast") or "").strip()
    estimates = str(item.get("estimates") or "").strip()
    last_eps = str(item.get("last_eps") or "").strip()
    last_day = str(item.get("last_day") or "").strip()
    review = (when + timedelta(days=1)).isoformat()
    until = (when + timedelta(days=21)).isoformat()
    url = str(item.get("url") or "").split("#", 1)[0]
    folder = vault / "Events" / f"{when.year}" / f"{when.month:02d}"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{when.isoformat()}-{symbol.lower()}-earnings.md"
    if path.exists():
        return True
    picked = _earnings_forecast(vault, symbol, display, when)
    pending_forecast = picked is None
    conf = picked or {"A": 0, "B": 0, "C": 0}
    facts = [f"纳斯达克财报日历把 {symbol} 列在 {when.isoformat()} {session}。"]
    if quarter:
        facts.append(f"日历上的财季标签是 {quarter}。")
    if calendar_eps:
        who = f"，{estimates} 家估计" if estimates else ""
        facts.append(f"日历上的一致预期每股收益是 {calendar_eps}{who}。这不是公司给出的指引。")
    if last_eps or last_day:
        facts.append(f"上年同季日历记录 {last_eps}，上年公布日 {last_day}。")
    role = "持仓" if held else "观察名单"
    if held:
        knock_a = f"下一季指引上修。这是 {symbol} 自己的订单，这一支加仓。"
        knock_b = "数字过线，没有新订单。仓位先不动。"
        knock_c = f"下一季指引下修，或项目推迟。{symbol} 先减。"
        stance_a = f"\n      {symbol}: 加仓"
        stance_b = f"\n      {symbol}: 持有"
        stance_c = f"\n      {symbol}: 减仓"
    else:
        knock_a = f"{display}的指引上修。它不是持仓，这一支不改其他持仓。"
        knock_b = f"数字贴近日历预期。{display}不是持仓，其他持仓不因这一支改方向。"
        knock_c = f"{display}的指引下修。不因此给竞争对手加仓。"
        stance_a = stance_b = stance_c = ""
    lines = [
        "---",
        "type: event",
        f"title: {title}",
        f"date: {when.isoformat()}",
        "pending: false",
        "allDay: true",
        f"subject: {symbol}",
        "tickers:",
        f"- {symbol}",
        "event_type: earnings",
        "status: open",
        f"severity: {'high' if held else 'medium'}",
        "impact_direction: mixed",
        "horizon: short",
        "scope: company",
        "industries:" if sector else "industries: []",
        *([f"- \"{sector}\""] if sector else []),
        f"review_on: {review}",
        f"valid_until: {until}",
        f"valid_basis: 公布日是 {when.isoformat()}。数字出来的次日复核，三周内看指引还改不改仓位。",
        "validity_judgment: pending",
        'judged_by: ""',
        'review_notes: ""',
        "second_order: false",
        "related_companies: []",
        "chains: []",
        "chain_nodes: []",
        "chain_hits: []",
        "scenarios:",
        "  - id: A",
        "    fork: 这份业绩和下一季指引把需求读成哪一种",
        "    parent: \"\"",
        "    label: 指引上修",
        f"    confidence: {conf['A']:.2f}",
        f"    knock_on: {knock_a}",
        "    tickers:",
        f"      - {symbol}",
        f"    stance:{stance_a if stance_a else ' {}'}",
        "    bullish:",
        f"      - name: {symbol}",
        "        kind: stock",
        "        note: 下一季指引上修",
        "    bearish: []",
        "  - id: B",
        "    fork: 这份业绩和下一季指引把需求读成哪一种",
        "    parent: \"\"",
        "    label: 本季贴近日历预期，指引维持",
        f"    confidence: {conf['B']:.2f}",
        f"    knock_on: {knock_b}",
        "    tickers:",
        f"      - {symbol}",
        f"    stance:{stance_b if stance_b else ' {}'}",
        "    bullish: []",
        "    bearish: []",
        "  - id: C",
        "    fork: 这份业绩和下一季指引把需求读成哪一种",
        "    parent: \"\"",
        "    label: 指引下修，或项目推迟",
        f"    confidence: {conf['C']:.2f}",
        f"    knock_on: {knock_c}",
        "    tickers:",
        f"      - {symbol}",
        f"    stance:{stance_c if stance_c else ' {}'}",
        "    bullish: []",
        "    bearish:",
        f"      - name: {symbol}",
        "        kind: stock",
        "        note: 下一季指引下修，或项目推迟",
        "source: book-news",
        "source_name: 纳斯达克财报日历",
        "source_tier: wire",
        "also_reported_by: []",
        f"source_url: \"{url}\"",
        "confidence: medium",
        f"forecast_pending: {'true' if pending_forecast else 'false'}",
        f"analyzed: {date.today().isoformat()}",
        "model: grok" if not pending_forecast else "model: pending",
        "tags:",
        "- event",
        "---",
        "",
        f"# {title}",
        "",
        "## 摘要",
        "",
        (
            f"{display}排在 {when.isoformat()} {session}公布财报。数字还没出来。三种读法已经列好，预测概率还没写。{display}在{role}。"
            if pending_forecast
            else f"{display}排在 {when.isoformat()} {session}公布财报。数字还没出来。概率是研究预判，不是市场价格。{display}在{role}。"
        ),
        "",
        "## 事实",
        "",
        "### 已核验",
        "",
        *[f"- {fact}" for fact in facts],
        "",
        "### 待核验",
        "",
        "- 实际营收、利润和下一季指引。",
        "- 日历上的一致预期不是公司指引。",
        "",
        "## 传导链",
        "",
        f"1. 一阶：业绩和下一季指引改的是{display}自己的需求。",
        "2. 对手有没有因此改份额，要等双方披露，这一页不自动改其他持仓。",
        "",
        "## 监测点",
        "",
        "- 下一季指引相对日历上的预期是上修、维持还是下修。",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return True


def _collect(vault: Path, today: date) -> tuple[list[dict], list[str]]:
    registry = sources.load_sources(vault)
    active = sources.active_sources(vault, registry)
    items: list[dict] = []
    skipped: list[str] = []
    for source in active:
        source_id = str(source.get("id") or "")
        try:
            if source_id == "book-news":
                items.extend(_book_news(vault, today))
                items.extend(_earnings_calendar(vault, today))
            elif source_id == "edgar":
                covered = [str(item).upper() for item in (source.get("_covered") or [])]
                items.extend(_edgar_items(covered, today))
            elif source.get("feed") is False:
                skipped.append(str(source.get("name") or source_id))
            elif source_id in RSS:
                items.extend(_rss_items(source_id, RSS[source_id], today))
            else:
                skipped.append(str(source.get("name") or source_id))
        except Outage as exc:
            _note("warn", f"出站中断 · {exc}")
            break
        except Exception as exc:
            _note("warn", f"{source.get('name') or source_id} 没有拉到 · {exc}")
    return items, skipped


def _roster(vault: Path) -> str:
    raw = ae.load_watchlist(vault)
    aliases: dict[str, list[str]] = {}
    for key, value in (raw.get("aliases") or {}).items():
        aliases.setdefault(str(value).upper(), []).append(str(key))
    lines = []
    for row in _book_rows(vault):
        names = "、".join(aliases.get(row["symbol"], [])[:4])
        role = "持仓" if row["holding"] else "观察"
        lines.append(f"- {row['symbol']} {row['name']} {names} {role}".strip())
    return "\n".join(lines)


def _judge_messages(item: dict, symbols: list[str], roster: str) -> list[dict[str, str]]:
    system = (
        "你负责决定一条材料进不进个人研究笔记的收件箱。"
        "不要写事件分析，不要判断有效期，不要给买卖指令。只返回一个 JSON 对象，不要加说明。"
    )
    user = (
        f"观察与持仓代码：{', '.join(symbols) or '（空）'}\n"
        f"公司名和代码的对应：\n{roster or '（空）'}\n"
        f"来源：{item['source']}\n报道日：{item.get('when') or '没有'}\n标题：{item['title']}\n摘要：{item['summary'][:500]}\n链接：{item['url']}\n\n"
        '{"keep":false,"title":"简短中文标题","reason":"一句","tickers":["NVDA"]}\n'
        "keep 为 true 包括两件事：已经发生、会改变这些代码的研究判断；以及还在商讨、据报道、尚未宣布，但若发生就会改变持仓或观察判断。"
        "合并、收购、分拆、重大合同、监管调查属于后者，不要因为还没落地就丢掉。"
        "标题是在报道持仓公司正在进行的合并、收购或商讨时，keep 为 true。"
        "国会听证、作证、出口管制问询和监管调查也一样。对象是持仓或观察公司时，即使还没召开，keep 为 true。这关乎行业信心，不要当成无关政治新闻丢掉。"
        "已经排定的财报日也一样。对象是持仓或观察公司、数字还没公布时，keep 为 true。这是提前预判，不是例行旧闻。"
        "基金增减持、学区或地方税、招聘和人才管道、国有化臆测、VMware 或终端用户计算部门的交易，keep 为 false。"
        "同一代码已经有一条还开着的听证、财报或合并时，keep 仍可为 true，系统会补进旧笔记，不要当成全新事件来写。"
        "标题里对不上名单上的公司、代码或别名时，keep 为 false。地方税听证、别国政党或选举为 false。"
        "投资建议、如果买入会怎样、以及只复述涨跌的标题为 false。无关国际新闻和例行申报也为 false。"
        "标题只是在复述一笔已经宣布的交易之后股价涨跌，例如 stock slides、shares fall、deal looms，keep 为 false。这不是新的宣布。"
        "tickers 只能填上面的代码，市场级材料可以留空。reason 里不要用双引号。"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _yaml_value(value: str) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if re.fullmatch(r"[A-Za-z0-9_\-]+", text):
        return text
    return json.dumps(text, ensure_ascii=False)


def _set_meta(text: str, key: str, value: str) -> str:
    if not text.startswith("---"):
        return text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return text
    block = parts[1]
    line = f"{key}: {_yaml_value(value)}"
    pattern = rf"(?m)^{re.escape(key)}:.*$"
    if re.search(pattern, block):
        block = re.sub(pattern, line, block, count=1)
    else:
        if not block.endswith("\n"):
            block += "\n"
        block += line + "\n"
    return "---" + block + "---" + parts[2]


def _scenario_groups(meta: dict) -> dict[tuple[str, str], list[str]]:
    groups: dict[tuple[str, str], list[str]] = {}
    for item in meta.get("scenarios") or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        key = (str(item.get("parent") or ""), str(item.get("fork") or ""))
        groups.setdefault(key, []).append(str(item["id"]))
    return groups


def _accepted_confidences(meta: dict, proposed: dict) -> dict[str, float]:
    accepted: dict[str, float] = {}
    for ids in _scenario_groups(meta).values():
        if not any(item_id in proposed for item_id in ids):
            continue
        if not all(item_id in proposed for item_id in ids):
            return {}
        try:
            values = [float(proposed[item_id]) for item_id in ids]
        except (TypeError, ValueError):
            return {}
        if any(value < 0 or value > 1 for value in values) or abs(sum(values) - 1) > 0.02:
            return {}
        for item_id, value in zip(ids, values):
            accepted[item_id] = round(value, 2)
    return accepted


def _patch_confidences(text: str, updates: dict[str, float]) -> str:
    if not updates or not text.startswith("---"):
        return text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return text
    lines = parts[1].splitlines()
    current = ""
    for index, line in enumerate(lines):
        matched = re.match(r"^(\s*)-\s+id:\s*(\S+)\s*$", line)
        if matched:
            current = matched.group(2)
            continue
        if current not in updates:
            continue
        indent = re.match(r"^(\s*)confidence:\s*", line)
        if indent:
            lines[index] = f"{indent.group(1)}confidence: {updates[current]:.2f}"
            current = ""
    body = parts[1] if parts[1].endswith("\n") else parts[1] + "\n"
    if lines:
        body = "\n".join(lines) + "\n"
    return "---" + body + "---" + parts[2]


def _looks_like_results(title: str) -> bool:
    text = f" {title.casefold()} "
    if any(part in text for part in ("will report", "to report", "to announce", "scheduled to", "reports from", "即将", "将于", "公布财报日", "财报前")):
        return False
    return any(part in text for part in ("reports earnings", "reports results", "reported earnings", "reported results", "posts earnings", "posts results", "beats estimates", "misses estimates", "earnings results", "公布业绩", "业绩公布"))


def _results_target(vault: Path, item: dict) -> Path | None:
    if not _looks_like_results(str(item.get("title") or "")):
        return None
    symbol = str(item.get("symbol") or "").upper()
    if not symbol:
        return None
    root = vault / "Events"
    if not root.is_dir():
        return None
    try:
        import yaml
    except ImportError:
        return None
    for path in root.rglob("*.md"):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if not text.startswith("---"):
            continue
        parts = text.split("---", 2)
        if len(parts) < 3:
            continue
        try:
            meta = yaml.safe_load(parts[1]) or {}
        except Exception:
            continue
        if not isinstance(meta, dict) or str(meta.get("event_type") or "") != "earnings":
            continue
        if str(meta.get("status") or "") == "closed":
            continue
        if str(meta.get("impact_phase") or "") in {"faded", "priced_in"}:
            continue
        tickers = [str(token).upper() for token in (meta.get("tickers") or []) if str(token).strip()]
        subject = str(meta.get("subject") or (tickers[0] if tickers else "")).upper()
        if subject == symbol:
            return path
    return None


def _front_meta(text: str) -> dict:
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    try:
        import yaml
        meta = yaml.safe_load(parts[1]) or {}
    except Exception:
        return {}
    return meta if isinstance(meta, dict) else {}


def _revise_open(vault: Path, path: Path, item: dict, cfg: dict) -> bool:
    """把新材料补进已开着的笔记。同一天只请模型改一次预测。失败则留到下一轮。"""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    try:
        from read_vault import is_hypothetical
        if is_hypothetical(text):
            return True
    except Exception:
        if "模板示例" in text or "假想" in text:
            return True
    url = str(item.get("url") or "")
    if url and url in text:
        return True
    meta = _front_meta(text)
    today = date.today().isoformat()
    results = str(meta.get("event_type") or "") == "earnings" and _looks_like_results(str(item.get("title") or ""))
    title = str(item.get("title") or "").strip()
    summary = str(item.get("summary") or "").strip()[:500]
    text = _set_meta(text, "revised_on", today)
    if results:
        text = _set_meta(text, "results", "filed")
        block = [
            "",
            "## 公布结果",
            "",
            f"{today} {title}",
            "",
            summary or "（报道没有摘要）",
            "",
            f"来源：{url}" if url else "",
            "三支预测仍留在上面。对上哪一支，由这一轮推理来写。",
            "",
        ]
    else:
        block = [
            "",
            f"## 后续 {today}",
            "",
            title,
            "",
            summary or "（没有摘要）",
            "",
            f"来源：{url}" if url else "",
            "新材料已记下，预测按这篇再判。",
            "",
        ]
    text = text.rstrip() + "\n" + "\n".join(line for line in block if line is not None) + "\n"
    path.write_text(text, encoding="utf-8")
    try:
        import rereason
        rereason.rereason(vault, path.relative_to(vault).as_posix())
    except Exception as exc:
        _note("warn", f"进展已记下，推理还没跟上 · {str(exc)[:80]}")
        return False
    _note("info", f"补进旧笔记 · {meta.get('title') or path.name}")
    return True


def _adopt(vault: Path, cfg: dict, registry: dict, item: dict, decision: dict, symbols: list[str], model: str, dry: bool) -> str:
    title = str(item.get("title") or "")
    if _commentary(title) or _roundup(title):
        return "drop"
    if _price_recap(title):
        probe = item
        if str(item.get("kind") or "") == "general" and _hearing_followup(title):
            probe = dict(item)
            probe["kind"] = "oversight"
        existing = _open_catalyst(vault, probe)
        if existing is None or dry:
            return "drop" if existing is None else "merged"
        spec = next((row for row in sources.active_sources(vault, registry) if row.get("id") == item["source"]), None)
        if spec is not None:
            sources.attach(existing, {
                "source": spec.get("id"),
                "source_name": spec.get("name") or spec.get("id"),
                "tier": spec.get("tier") or "",
                "url": item["url"],
            }, "corroborate")
        return "merged"
    probe = item
    if str(item.get("kind") or "") == "general" and _hearing_followup(title):
        probe = dict(item)
        probe["kind"] = "oversight"
    existing = _open_catalyst(vault, probe) or _results_target(vault, item)
    if existing is not None and _market_wrap(title):
        if dry:
            return "merged"
        spec = next((row for row in sources.active_sources(vault, registry) if row.get("id") == item["source"]), None)
        if spec is not None:
            sources.attach(existing, {
                "source": spec.get("id"),
                "source_name": spec.get("name") or spec.get("id"),
                "tier": spec.get("tier") or "",
                "url": item["url"],
            }, "corroborate")
        return "merged"
    if existing is not None:
        if dry:
            return "merged"
        if _revise_open(vault, existing, item, cfg):
            return "merged"
        return "later"
    import fetch_events

    watchlist = ae.load_watchlist(vault)
    allowed = set(symbols)
    tickers = []
    for token in decision.get("tickers") or []:
        mapped = ae.normalize_ticker(str(token), watchlist)
        if mapped in allowed and mapped not in tickers:
            tickers.append(mapped)
    title = str(decision.get("title") or item["title"]).strip()[:80]
    reason = str(decision.get("reason") or "").strip()
    spec = next((row for row in sources.active_sources(vault, registry) if row.get("id") == item["source"]), None)
    if spec is None:
        return "skip"
    today = date.today()
    action, existing = sources.relate(vault, {
        "title": title,
        "tickers": tickers,
        "source": spec.get("id"),
        "source_name": spec.get("name") or spec.get("id"),
        "tier": spec.get("tier"),
        "lane": spec.get("lane"),
        "url": item["url"],
        "when": item["when"] or today,
    }, registry)
    if action in {"drop", "corroborate", "upgrade"} and existing is not None:
        if action != "drop" and not dry:
            sources.attach(existing, {
                "source": spec.get("id"),
                "source_name": spec.get("name") or spec.get("id"),
                "tier": spec.get("tier") or "",
                "url": item["url"],
            }, action)
        return "merged"
    if dry:
        return "keep"
    reported = item.get("when")
    reported_line = f"报道日：{reported.isoformat()}\n\n" if isinstance(reported, date) else ""
    body = reported_line + (item["summary"] or item["title"]) + "\n\n" + item["url"]
    markdown = fetch_events.render_inbox(title, reason, tickers, body, model, today.isoformat(), spec, item["url"])
    path = fetch_events.inbox_path(vault, title, today.isoformat())
    path.write_text(markdown, encoding="utf-8")
    item["inbox"] = str(path)
    return "keep"


def _analyze_kept(item: dict) -> bool:
    path = str(item.get("inbox") or "")
    if not path:
        return False
    try:
        args = ["--file", path, "--no-judge"]
        reported = item.get("when")
        if isinstance(reported, date):
            args.extend(["--date", reported.isoformat()])
        ae.main(args)
    except SystemExit as exc:
        _note("warn", f"收下了但没有写成事件 · {exc}")
        return False
    except Exception as exc:
        _note("warn", f"收下了但没有写成事件 · {str(exc)[:120]}")
        return False
    return True


def _pick_pending(matched: list[dict]) -> list[dict]:
    """听证和作证先占席位，持仓的合并再占一个，避免被闲聊挤掉。"""
    chosen: list[dict] = []

    def add(item: dict) -> None:
        if item not in chosen and len(chosen) < JUDGE_CAP:
            chosen.append(item)

    earnings = [item for item in matched if item.get("kind") == "earnings"]
    earnings.sort(key=lambda item: (not item.get("holding"), str(item.get("when") or "")))
    seen_earn: set[str] = set()
    for item in earnings:
        symbol = str(item.get("symbol") or "")
        if symbol in seen_earn:
            continue
        seen_earn.add(symbol)
        add(item)
    oversight = [
        item for item in matched
        if item.get("kind") == "oversight" and _oversight_score(item["title"]) >= 2
    ]
    oversight.sort(key=lambda item: _oversight_score(item["title"]), reverse=True)
    seen_symbols: set[str] = set()
    for item in oversight:
        symbol = str(item.get("symbol") or "")
        if not symbol or symbol in seen_symbols:
            continue
        seen_symbols.add(symbol)
        add(item)
    holdings: list[str] = []
    for item in matched:
        symbol = str(item.get("symbol") or "")
        if item.get("holding") and item.get("kind") == "deal" and symbol and symbol not in holdings:
            holdings.append(symbol)
    for symbol in holdings:
        for item in matched:
            if item.get("symbol") == symbol and item.get("kind") == "deal":
                add(item)
                break
    for item in matched:
        add(item)
    return chosen


def run(vault: Path, dry: bool = False) -> None:
    lock_path = _log_dir() / "fetch.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _note("info", "新闻抓取已经在跑，这一轮跳过。")
            return
        _run_locked(vault, dry)


def _run_locked(vault: Path, dry: bool) -> None:
    cfg = agents.load_agents(vault)
    if not agents.writes_allowed(cfg, "fetcher", "00-Inbox"):
        _note("warn", "新闻抓取未获准写入收件箱，这一轮跳过。")
        return
    today = date.today()
    fingerprint = _fingerprint(vault)
    keywords = refresh_keywords(vault, cfg, fingerprint, dry)
    _reset_outage()
    items, skipped = _collect(vault, today)
    outage = "出站连续失败，这一轮没有拉完" if _outage_streak >= 3 else ""
    seen = _load_seen()
    seen_set = set(seen)
    fresh = [item for item in items if item["url"] not in seen_set]
    matched = [
        item for item in fresh
        if not _noise(item["title"]) and (
            item.get("kind") == "earnings" or _matches(f"{item['title']} {item['summary']}", keywords)
        )
    ]
    missed = [item["url"] for item in fresh if item not in matched]
    pending = _pick_pending(matched)
    for index, item in enumerate(pending, start=1):
        item["id"] = str(index)
    kept = 0
    if pending and not dry:
        if not (agents.key_is_set(cfg, "fetcher") or agents.key_is_set(cfg, "editor")):
            _note("warn", "新闻抓取没有密钥，筛中的材料先不收下。")
            pending = []
        else:
            registry = sources.load_sources(vault)
            symbols = ae.watch_symbols(ae.load_watchlist(vault))
            roster = _roster(vault)
            accepted_urls = []
            analyzed_symbols: set[str] = set()
            for item in pending:
                if _roundup(item["title"]):
                    accepted_urls.append(item["url"])
                    _note("info", f"跳过 · 一周清单 · {item['title'][:90]}")
                    continue
                if _price_recap(item["title"]) and not _hearing_followup(item["title"]):
                    accepted_urls.append(item["url"])
                    _note("info", f"跳过 · 股价复述 · {item['title'][:90]}")
                    continue
                deal = bool(item.get("holding") and item.get("kind") == "deal" and _development(item["title"]) >= 2)
                oversight = bool(
                    item.get("kind") == "oversight"
                    and _oversight_score(item["title"]) >= 2
                    and _title_names_book(item, vault)
                )
                earnings = bool(item.get("kind") == "earnings" and item.get("symbol"))
                forced = deal or oversight or earnings
                if forced:
                    if earnings:
                        reason = "持仓或观察公司已经排定财报日，业绩还没公布，先收下。"
                    elif oversight:
                        reason = "持仓或观察公司被安排听证、作证或出口管制问询，还没召开也先收下。"
                    else:
                        reason = "持仓公司正在被报道的合并、收购或商讨，还没落地，先收下。"
                    decision = {
                        "keep": True,
                        "title": item["title"][:80],
                        "reason": reason,
                        "tickers": [item.get("symbol")],
                    }
                    model = "rule"
                else:
                    try:
                        raw, model = agents.complete(cfg, "fetcher", _judge_messages(item, symbols, roster), max_tokens=1200)
                        decision = _parse_json(raw)
                    except Exception as exc:
                        _note("warn", f"{item['source']} 没有判断完，留到下一轮 · {str(exc)[:80]}")
                        continue
                keep = decision.get("keep")
                kept_now = keep is True or str(keep).strip().lower() in {"true", "yes", "1"}
                _note("info", f"{'收下' if kept_now else '跳过'} · {item['title'][:90]}")
                if not kept_now:
                    accepted_urls.append(item["url"])
                    continue
                if item.get("kind") == "earnings":
                    if _write_scheduled_earnings(vault, item):
                        kept += 1
                        accepted_urls.append(item["url"])
                    continue
                symbol = str(item.get("symbol") or "")
                if len(analyzed_symbols) >= ANALYZE_CAP or symbol in analyzed_symbols:
                    continue
                outcome = _adopt(vault, cfg, registry, item, decision, symbols, model, dry=False)
                if outcome == "keep":
                    analyzed_symbols.add(symbol)
                    if _analyze_kept(item):
                        kept += 1
                        accepted_urls.append(item["url"])
                elif outcome in {"merged", "drop", "skip"}:
                    accepted_urls.append(item["url"])
                elif outcome == "later":
                    continue
            seen.extend(accepted_urls)
    elif pending and dry:
        print(f"筛中 {len(matched)} 条，本轮将判断 {len(pending)} 条。")
        for item in pending:
            print(f"- {item['source']} {item['title'][:90]}")
    if not dry:
        if not outage:
            seen.extend(missed)
        _save_seen(seen)
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        previous = _load_state()
        payload = {
            "last_run": now,
            "book": fingerprint,
            "pulled": len(items),
            "kept": kept,
            "error": outage,
            "last_success": previous.get("last_success") or "",
            "last_success_pulled": previous.get("last_success_pulled") or 0,
        }
        if not outage:
            payload["last_success"] = now
            payload["last_success_pulled"] = len(items)
        _save_state(payload)
    skip_note = f"，{len(skipped)} 个来源没有订阅" if skipped else ""
    fail_note = f" · {outage}" if outage else ""
    _note("info", f"新闻一轮 · 拉到 {len(items)} · 筛中 {len(matched)} · 收下 {kept}{skip_note}{fail_note}")


def _due_in() -> float:
    path = _state_path()
    if not path.is_file():
        return 60.0
    try:
        last = datetime.fromisoformat(str(json.loads(path.read_text(encoding="utf-8")).get("last_run") or ""))
    except (OSError, ValueError):
        return 60.0
    return max(1.0, interval_seconds() - (datetime.now().astimezone() - last.astimezone()).total_seconds())


def _loop(vault: Path) -> None:
    while not _stop.is_set():
        if _stop.wait(_due_in()):
            return
        try:
            run(vault)
        except Exception as exc:
            _note("error", f"新闻一轮没有跑完 · {exc}")
            _save_state({"last_run": datetime.now().astimezone().isoformat(timespec="seconds"), "book": ""})


def start(vault: Path) -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(vault,), name="news-pull", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
