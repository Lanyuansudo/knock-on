"""读取 System/sources.yaml，并判断一条材料是新事件、重复，还是同一事件的另一来源。"""

from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


class SourceError(RuntimeError):
    pass


_STOP = {
    "the", "and", "for", "with", "from", "that", "this", "after", "before",
    "about", "reuters", "sec", "inc", "corp",
}


def vault_root() -> Path:
    raw = os.environ.get("EVENT_VAULT_PATH", "").strip()
    if raw:
        return Path(os.path.expanduser(raw)).resolve()
    for candidate in (Path("/Users/rango/EventVault"), Path.home() / "EventVault"):
        if candidate.is_dir():
            return candidate.resolve()
    return Path(os.path.expanduser("~/EventVault")).resolve()


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml  # type: ignore
    except ImportError as e:
        raise SourceError("需要 PyYAML 才能读取信息源名单。") from e
    loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(loaded, dict):
        raise SourceError(f"信息源名单不是一份映射：{path}")
    return loaded


def load_sources(vault: Path | None = None) -> dict[str, Any]:
    vault = vault or vault_root()
    candidates = [
        vault / "System" / "sources.yaml",
        Path(__file__).resolve().parent / "sources.example.yaml",
    ]
    for path in candidates:
        if path.is_file():
            data = _load_yaml(path)
            data["_source"] = str(path)
            data.setdefault("sources", [])
            return data
    raise SourceError("找不到 System/sources.yaml，也找不到 scripts/sources.example.yaml。")


def enabled_sources(registry: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for item in registry.get("sources") or []:
        if isinstance(item, dict) and item.get("enabled") is not False and item.get("id"):
            out.append(item)
    return out


def source_by_id(registry: dict[str, Any], source_id: str) -> dict[str, Any] | None:
    key = source_id.strip().lower()
    for item in enabled_sources(registry):
        if str(item.get("id")).lower() == key:
            return item
        if str(item.get("name") or "").strip().lower() == key:
            return item
    return None


def _labels(value: dict[str, Any]) -> set[str]:
    found = set()
    for key in ("ticker", "name", "symbol"):
        text = str(value.get(key) or "").strip()
        if text:
            found.add(text.lower())
    for alias in value.get("aliases") or []:
        text = str(alias).strip()
        if text:
            found.add(text.lower())
    return found


def _venue_symbols(registry: dict[str, Any], venue: str) -> set[str]:
    raw = (registry.get("venues") or {}).get(venue) or []
    return {str(item).strip().lower() for item in raw if str(item).strip()}


def load_book(vault: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """观察和持仓来自 watchlist.yaml。产业链节点只取 holding: true 的公司。"""
    import analyze_event as ae

    raw = ae.load_watchlist(vault)
    book: list[dict[str, Any]] = []
    for item in raw.get("tickers") or []:
        if isinstance(item, str):
            book.append({"symbol": item.upper(), "holding": False, "themes": []})
            continue
        if not isinstance(item, dict) or not item.get("symbol"):
            continue
        holding = bool(item.get("holding"))
        if item.get("watch") is False and not holding:
            continue
        themes = [str(theme) for theme in (item.get("themes") or []) if str(theme).strip()]
        book.append({"symbol": str(item["symbol"]).upper(), "holding": holding, "themes": themes})
    held = {row["symbol"] for row in book if row["holding"]}
    nodes: list[dict[str, Any]] = []
    if held:
        for chain in ae.load_chains(vault):
            if str(chain.get("ticker") or "").upper() not in held:
                continue
            for node in chain.get("nodes") or []:
                if isinstance(node, dict):
                    nodes.append(node)
    return book, nodes


def _matches(labels: set[str], symbols: set[str]) -> bool:
    return bool(labels & symbols)


def active_sources(vault: Path, registry: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """按当前观察列表和持仓，算出最少还要打开的来源。"""
    registry = registry or load_sources(vault)
    book, nodes = load_book(vault)
    chosen: list[dict[str, Any]] = []
    for source in registry.get("sources") or []:
        if not isinstance(source, dict) or source.get("enabled") is False or not source.get("id"):
            continue
        on, reason, covered = _source_needed(source, book, nodes, registry)
        if not on:
            continue
        item = dict(source)
        item["_reason"] = reason
        item["_covered"] = covered
        chosen.append(item)
    return chosen


def _source_needed(
    source: dict[str, Any],
    book: list[dict[str, Any]],
    nodes: list[dict[str, Any]],
    registry: dict[str, Any],
) -> tuple[bool, str, list[str]]:
    when = str(source.get("when") or "book")
    if when == "book":
        if not book:
            return False, "", []
        return True, "观察列表或持仓非空，全局事件要覆盖到", []
    if when == "venue":
        symbols = _venue_symbols(registry, str(source.get("venue") or ""))
        covered = [row["symbol"] for row in book if row["symbol"].lower() in symbols]
        for node in nodes:
            if not _matches(_labels(node), symbols):
                continue
            shown = str(node.get("ticker") or node.get("name") or "").strip()
            if shown and shown not in covered:
                covered.append(shown)
        if not covered:
            return False, "", []
        return True, "这些代码在这里披露：" + "、".join(covered), covered
    if when == "theme":
        theme = str(source.get("theme") or "")
        covered = [row["symbol"] for row in book if theme in row["themes"]]
        if not covered:
            return False, "", []
        return True, f"主题 {theme}：" + "、".join(covered), covered
    if when == "chain":
        symbols = _venue_symbols(registry, str(source.get("venue") or ""))
        covered = []
        for node in nodes:
            labels = _labels(node)
            if _matches(labels, symbols):
                name = str(node.get("ticker") or node.get("name") or "")
                if name and name not in covered:
                    covered.append(name)
        if not covered:
            return False, "", []
        return True, "持仓产业链：" + "、".join(covered), covered
    return False, "", []


def inactive_sources(vault: Path, registry: dict[str, Any] | None = None) -> list[tuple[dict[str, Any], str]]:
    registry = registry or load_sources(vault)
    book, nodes = load_book(vault)
    active_ids = {item["id"] for item in active_sources(vault, registry)}
    skipped = []
    for source in registry.get("sources") or []:
        if not isinstance(source, dict) or not source.get("id") or source["id"] in active_ids:
            continue
        if source.get("enabled") is False:
            skipped.append((source, "已在配置里关掉"))
            continue
        when = str(source.get("when") or "book")
        if not book:
            skipped.append((source, "观察列表和持仓都是空的"))
        elif when == "chain":
            skipped.append((source, "没有持仓，或持仓产业链没有落在这里的公司"))
        elif when == "theme":
            skipped.append((source, f"没有代码标主题 {source.get('theme') or ''}"))
        elif when == "venue":
            skipped.append((source, "当前代码都不在这个披露场所"))
        else:
            skipped.append((source, "当前书单用不到"))
    return skipped


def format_sources(registry: dict[str, Any], vault: Path | None = None) -> str:
    if vault is None:
        lines = [f"信息源目录：{registry.get('_source', '（未知）')}"]
        for item in enabled_sources(registry):
            lines.append(f"- {item.get('id')}  {item.get('name')}")
        return "\n".join(lines)
    lines = ["按当前观察列表和持仓，需要这些来源："]
    active = active_sources(vault, registry)
    if not active:
        lines.append("- （观察列表和持仓都是空的）")
    for item in active:
        scope = item.get("scope") or ""
        lines.append(f"- {item.get('id')}  {item.get('name')}  影响面 {scope}")
        lines.append(f"  {item.get('_reason')}")
    lines.append("先不打开：")
    skipped = inactive_sources(vault, registry)
    if not skipped:
        lines.append("- （无）")
    for source, reason in skipped:
        lines.append(f"- {source.get('id')}  {source.get('name')}  {reason}")
    return "\n".join(lines)


def _host(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def canonical_url(url: str) -> str:
    raw = url.strip()
    if not raw:
        return ""
    parsed = urlparse(raw if "://" in raw else "https://" + raw)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/") or "/"
    kept = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if key.lower().startswith("utm_") or key.lower() in {"fbclid", "ref", "source", "cmpid"}:
            continue
        kept.append((key, value))
    query = urlencode(kept)
    return urlunparse(("https", host, path, "", query, ""))


def resolve_source(
    registry: dict[str, Any],
    source_id: str = "",
    url: str = "",
    vault: Path | None = None,
) -> dict[str, Any]:
    """按 id 或链接域名找到名单中的来源。对不上就拒绝。"""
    source_id = source_id.strip()
    url = url.strip()
    chosen: dict[str, Any] | None = None
    if url:
        host = _host(url if "://" in url else "https://" + url)
        hits = []
        for item in enabled_sources(registry):
            domains = [str(d).lower().lstrip(".") for d in (item.get("domains") or [])]
            if any(host == domain or host.endswith("." + domain) for domain in domains):
                hits.append(item)
        if source_id:
            chosen = source_by_id(registry, source_id)
            if chosen is None:
                raise SourceError(f"名单里没有来源 {source_id}。")
            if chosen not in hits:
                raise SourceError(f"链接不属于 {source_id}。抓取只收名单里的域名。")
        elif len(hits) == 1:
            chosen = hits[0]
        elif not hits:
            raise SourceError("这个链接不在常备信息源里。\n" + format_sources(registry))
        else:
            names = "、".join(str(item.get("id")) for item in hits)
            raise SourceError(f"这个域名对应多个来源（{names}），请用 --source 指定。")
    elif source_id:
        chosen = source_by_id(registry, source_id)
        if chosen is None:
            raise SourceError(f"名单里没有来源 {source_id}。\n" + format_sources(registry))
    else:
        raise SourceError("抓取需要 --source 或 --url，而且来源必须在名单里。\n" + format_sources(registry))

    needles = [str(item).lower() for item in (chosen.get("path_contains") or [])]
    if needles and url:
        path = urlparse(url if "://" in url else "https://" + url).path.lower()
        if not any(needle in path for needle in needles):
            raise SourceError(f"{chosen.get('id')} 只收路径里含 {' 或 '.join(needles)} 的页面。")
    if vault is not None:
        allowed = {item["id"] for item in active_sources(vault, registry)}
        if chosen.get("id") not in allowed:
            raise SourceError(
                f"{chosen.get('id')} 不是当前观察列表和持仓需要的来源。\n"
                + format_sources(registry, vault)
            )
    return chosen


def title_tokens(text: str) -> set[str]:
    words = {w for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in _STOP}
    cjk = "".join(re.findall(r"[\u4e00-\u9fff]", text))
    bigrams = {cjk[i:i + 2] for i in range(len(cjk) - 1)}
    return words | bigrams


def titles_similar(a: str, b: str, registry: dict[str, Any]) -> bool:
    left, right = title_tokens(a), title_tokens(b)
    if not left or not right:
        return False
    shared = left & right
    minimum = int(registry.get("title_min_shared") or 3)
    if len(shared) < minimum:
        return False
    ratio = len(shared) / len(left | right)
    return ratio >= float(registry.get("title_jaccard") or 0.5)


def _as_day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()[:10]
    if re.match(r"^\d{4}-\d{2}-\d{2}$", text):
        return datetime.strptime(text, "%Y-%m-%d").date()
    return None


def _split_frontmatter(text: str) -> dict[str, Any]:
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    try:
        import yaml  # type: ignore
    except ImportError:
        return {}
    try:
        loaded = yaml.safe_load(parts[1]) or {}
    except Exception:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _tickers(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.upper()] if value.strip() else []
    out = []
    for item in value:
        text = str(item).strip().upper()
        if text and text not in out:
            out.append(text)
    return out


def iter_story_files(vault: Path) -> list[Path]:
    found: list[Path] = []
    for folder in (vault / "00-Inbox", vault / "Events"):
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*.md")):
            if path.name.lower() == "readme.md":
                continue
            found.append(path)
    return found


def load_stories(vault: Path, registry: dict[str, Any]) -> list[dict[str, Any]]:
    stories = []
    for path in iter_story_files(vault):
        meta = _split_frontmatter(path.read_text(encoding="utf-8"))
        if not meta:
            continue
        source_id = str(meta.get("source") or "").strip()
        spec = source_by_id(registry, source_id) if source_id else None
        when = _as_day(meta.get("captured") or meta.get("date"))
        url = str(meta.get("source_url") or "").strip()
        stories.append({
            "path": path,
            "title": str(meta.get("title") or path.stem),
            "tickers": _tickers(meta.get("tickers")),
            "source": source_id,
            "tier": str(meta.get("source_tier") or (spec or {}).get("tier") or ""),
            "lane": str((spec or {}).get("lane") or ""),
            "url": url,
            "canonical_url": canonical_url(url),
            "when": when,
        })
    return stories


def _ticker_ok(left: list[str], right: list[str]) -> bool:
    if not left or not right:
        return True
    return not set(left).isdisjoint(right)


def relate(
    vault: Path,
    incoming: dict[str, Any],
    registry: dict[str, Any],
    skip: Path | None = None,
) -> tuple[str, Path | None]:
    """返回 new、drop、corroborate、upgrade，以及要改的已有文件。"""
    window = int(registry.get("dedupe_days") or 3)
    incoming_url = canonical_url(str(incoming.get("url") or ""))
    incoming_day = incoming.get("when")
    if not isinstance(incoming_day, date):
        incoming_day = date.today()
    skip_path = skip.resolve() if skip else None
    for story in load_stories(vault, registry):
        if skip_path and story["path"].resolve() == skip_path:
            continue
        if incoming_url and story["canonical_url"] == incoming_url:
            return "drop", story["path"]
        if story["when"] is None:
            continue
        if abs((incoming_day - story["when"]).days) > window:
            continue
        if not titles_similar(str(incoming.get("title") or ""), story["title"], registry):
            continue
        if not _ticker_ok(list(incoming.get("tickers") or []), story["tickers"]):
            continue
        in_lane = str(incoming.get("lane") or "")
        if in_lane != "wire" and story["lane"] not in {"", "wire"} and in_lane != story["lane"]:
            continue
        in_tier = str(incoming.get("tier") or "")
        if in_tier == "wire" and story["tier"] == "primary":
            return "corroborate", story["path"]
        if in_tier == "primary" and story["tier"] == "wire":
            return "upgrade", story["path"]
        if incoming.get("source") and incoming.get("source") == story["source"]:
            return "drop", story["path"]
        return "corroborate", story["path"]
    return "new", None


def _quote(value: str) -> str:
    text = value.replace("\\", "\\\\").replace('"', '\\"')
    if re.search(r'[:#\n"-]|^\s|\s$', value) or text == "":
        return f'"{text}"'
    return text


def _set_scalar(text: str, key: str, value: str) -> str:
    line = f"{key}: {_quote(value)}"
    pattern = rf"^{key}:.*$"
    if re.search(pattern, text, re.M):
        return re.sub(pattern, line, text, count=1, flags=re.M)
    return text.replace("\n---", f"\n{line}\n---", 1)


def _append_report(text: str, item: str) -> str:
    quoted = _quote(item)
    empty = re.search(r"^also_reported_by:\s*\[\]\s*$", text, re.M)
    if empty:
        text = re.sub(r"^also_reported_by:\s*\[\]\s*$", f"also_reported_by:\n  - {quoted}", text, count=1, flags=re.M)
    elif re.search(r"^also_reported_by:\s*$", text, re.M):
        lines = text.splitlines()
        insert_at = None
        in_list = False
        for index, line in enumerate(lines):
            if line.startswith("also_reported_by:"):
                in_list = True
                insert_at = index + 1
                continue
            if in_list:
                if re.match(r"^\s+-\s+", line):
                    insert_at = index + 1
                    continue
                break
        if insert_at is None:
            text = text.replace("\n---", f"\nalso_reported_by:\n  - {quoted}\n---", 1)
        else:
            lines.insert(insert_at, f"  - {quoted}")
            text = "\n".join(lines) + ("\n" if text.endswith("\n") else "")
    else:
        text = text.replace("\n---", f"\nalso_reported_by:\n  - {quoted}\n---", 1)
    bullet = f"- {item}"
    if "## 其他来源" in text:
        if bullet not in text:
            text = text.rstrip() + "\n" + bullet + "\n"
    else:
        text = text.rstrip() + "\n\n## 其他来源\n\n" + bullet + "\n"
    return text


def apply_source_fields(data: dict[str, Any], inbox_meta: dict[str, Any], registry: dict[str, Any]) -> dict[str, Any]:
    """收件箱页眉里的来源优先。模型不能把已登记的来源改成别的名字。"""
    sid = str(inbox_meta.get("source") or data.get("source") or "").strip()
    spec = source_by_id(registry, sid) if sid else None
    reported = inbox_meta.get("also_reported_by") if inbox_meta.get("source") else data.get("also_reported_by")
    if isinstance(reported, str):
        reported = [reported] if reported.strip() else []
    if not isinstance(reported, list):
        reported = []
    if inbox_meta.get("source"):
        data["source"] = str(inbox_meta.get("source"))
        data["source_name"] = str(inbox_meta.get("source_name") or (spec or {}).get("name") or data["source"])
        data["source_tier"] = str(inbox_meta.get("source_tier") or (spec or {}).get("tier") or "")
        data["source_url"] = str(inbox_meta.get("source_url") or data.get("source_url") or "")
    elif spec:
        data["source"] = str(spec["id"])
        data["source_name"] = str(spec.get("name") or spec["id"])
        data["source_tier"] = str(spec.get("tier") or "")
        data["source_url"] = str(data.get("source_url") or "")
    else:
        data["source_name"] = str(data.get("source_name") or "")
        data["source_tier"] = "unverified" if str(data.get("source") or "").strip() else ""
        data["source_url"] = str(data.get("source_url") or "")
    data["also_reported_by"] = [str(item) for item in reported if str(item).strip()]
    return data


def attach(path: Path, incoming: dict[str, Any], mode: str) -> None:
    """corroborate：补一条佐证。upgrade：改挂到原始来源，原来的通讯社降为佐证。"""
    text = path.read_text(encoding="utf-8")
    meta = _split_frontmatter(text)
    new_id = str(incoming.get("source") or "")
    new_url = str(incoming.get("url") or "")
    report = new_id if not new_url else f"{new_id} | {new_url}"
    if mode == "upgrade":
        old_id = str(meta.get("source") or "")
        old_url = str(meta.get("source_url") or "")
        old_report = old_id if not old_url else f"{old_id} | {old_url}"
        text = _set_scalar(text, "source", new_id)
        text = _set_scalar(text, "source_name", str(incoming.get("source_name") or new_id))
        text = _set_scalar(text, "source_tier", str(incoming.get("tier") or "primary"))
        text = _set_scalar(text, "source_url", new_url)
        report = old_report
    existing = meta.get("also_reported_by") or []
    if isinstance(existing, str):
        existing = [existing] if existing else []
    known = {str(item) for item in existing}
    if report and report not in known and not (mode != "upgrade" and new_id and new_id == str(meta.get("source") or "")):
        text = _append_report(text, report)
    path.write_text(text, encoding="utf-8")
