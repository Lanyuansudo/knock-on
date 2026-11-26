"""把 Obsidian 库读成界面用的结构。库仍是唯一数据。"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any


def _yaml(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    try:
        import yaml  # type: ignore
    except ImportError:
        return {}, parts[2]
    try:
        loaded = yaml.safe_load(parts[1]) or {}
    except Exception:
        return {}, parts[2]
    return (loaded if isinstance(loaded, dict) else {}), parts[2]


def _day(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value or "").strip()[:10]
    return text if len(text) == 10 else ""


def _section(body: str, heading: str) -> str:
    marker = f"## {heading}"
    start = body.find(marker)
    if start < 0:
        return ""
    rest = body[start + len(marker):]
    nxt = rest.find("\n## ")
    chunk = rest if nxt < 0 else rest[:nxt]
    lines = [line.strip() for line in chunk.strip().splitlines() if line.strip() and not line.startswith("#")]
    return "\n".join(lines).strip()


def _tickers(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    return [str(item) for item in value if str(item).strip()]


def _scenarios(value: Any) -> list[dict[str, Any]]:
    out = []
    for item in value or []:
        if not isinstance(item, dict):
            continue
        try:
            confidence = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        out.append({
            "id": str(item.get("id") or ""),
            "label": str(item.get("label") or ""),
            "confidence": confidence,
            "knock_on": str(item.get("knock_on") or ""),
            "tickers": _tickers(item.get("tickers")),
        })
    return out


def read_events(vault: Path) -> list[dict[str, Any]]:
    root = vault / "Events"
    if not root.is_dir():
        return []
    events = []
    for path in sorted(root.rglob("*.md")):
        meta, body = _yaml(path.read_text(encoding="utf-8"))
        if str(meta.get("type") or "") != "event":
            continue
        rel = path.relative_to(vault).as_posix()
        events.append({
            "id": rel,
            "title": str(meta.get("title") or path.stem),
            "date": _day(meta.get("date")),
            "event_type": str(meta.get("event_type") or "other"),
            "scope": str(meta.get("scope") or "company"),
            "status": str(meta.get("status") or "open"),
            "severity": str(meta.get("severity") or ""),
            "tickers": _tickers(meta.get("tickers")),
            "industries": _tickers(meta.get("industries")),
            "chains": _tickers(meta.get("chains")),
            "summary": _section(body, "摘要"),
            "scenarios": _scenarios(meta.get("scenarios")),
            "review_on": _day(meta.get("review_on")),
            "valid_until": _day(meta.get("valid_until")),
            "valid_basis": str(meta.get("valid_basis") or ""),
        })
    events.sort(key=lambda item: item["date"], reverse=True)
    return events


def read_companies(vault: Path) -> list[dict[str, Any]]:
    root = vault / "Companies"
    if not root.is_dir():
        return []
    rows = []
    for path in sorted(root.glob("*.md")):
        meta, body = _yaml(path.read_text(encoding="utf-8"))
        if str(meta.get("type") or "") != "company":
            continue
        rows.append({
            "ticker": str(meta.get("ticker") or path.stem),
            "name": str(meta.get("name") or ""),
            "sector": str(meta.get("sector") or ""),
            "line": _section(body, "一句话"),
        })
    return rows


def read_thread(vault: Path) -> list[dict[str, Any]]:
    path = vault / "System" / "grok-thread.json"
    if not path.is_file():
        return []
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    messages = loaded.get("messages") if isinstance(loaded, dict) else None
    if not isinstance(messages, list):
        return []
    clean = []
    for item in messages:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        if role not in {"user", "assistant"}:
            continue
        clean.append({
            "role": role,
            "content": str(item.get("content") or ""),
            "at": str(item.get("at") or ""),
            "event": str(item.get("event") or ""),
        })
    return clean


def write_thread(vault: Path, messages: list[dict[str, Any]]) -> None:
    path = vault / "System" / "grok-thread.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"messages": messages}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
