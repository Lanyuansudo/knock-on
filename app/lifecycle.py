"""已经发生的事件的生命周期。

复核日到了才请 Grok 判断一次：影响还在、已经消退，或已经计入价格。
待机不巡询。判断失败后 6 小时内不再问。
影响消退或已计入价格的笔记，在复核日和有效期都过去 14 天后删除。
影响还在的只把复核日往后推，不删除。模板示例不删除。
"""

from __future__ import annotations

import fcntl
import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from read_vault import is_hypothetical, read_events

KEEP_DAYS = 14
RETRY_HOURS = 6
PHASES = {"live", "faded", "priced_in"}
REVIEW_DAYS = {
    "earnings": 7,
    "product": 30,
    "legal": 30,
    "mna": 21,
    "policy": 30,
    "election": 14,
    "conflict": 14,
    "geopol": 21,
    "management": 14,
    "other": 14,
}
PHASE_ZH = {"live": "影响还在", "faded": "影响消退", "priced_in": "已计入价格"}


def _today() -> str:
    return date.today().isoformat()


def _shift(iso: str, days: int) -> str:
    return (date.fromisoformat(iso) + timedelta(days=days)).isoformat()


def _log_dir() -> Path:
    raw = os.environ.get("KNOCK_LOG_DIR", "").strip()
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parent.parent / "logs"


def _note(level: str, message: str) -> None:
    try:
        import server
    except ImportError:
        return
    server.RUNLOG.add(level, message)


def _hypothetical(vault: Path, event: dict) -> bool:
    path = vault / str(event.get("id") or "")
    if not path.is_file():
        return False
    try:
        return is_hypothetical(path.read_text(encoding="utf-8"))
    except OSError:
        return False


def cleanup_on(event: dict) -> str:
    phase = str(event.get("impact_phase") or "")
    checked = str(event.get("phase_checked") or "")
    if phase not in {"faded", "priced_in"} or len(checked) != 10:
        return ""
    until = str(event.get("valid_until") or "")
    anchor = until if len(until) == 10 and until > checked else checked
    return _shift(anchor, KEEP_DAYS)


def _needs_forecast(event: dict, today: str) -> bool:
    """事件还没发生，但复核日到了。这时重估预测，不判影响消退。"""
    happened = str(event.get("date") or "")
    review = str(event.get("review_on") or "")
    checked = str(event.get("forecast_checked") or "")
    if event.get("status") == "closed":
        return False
    if len(happened) != 10 or happened <= today:
        return False
    if len(review) != 10 or review > today:
        return False
    return not checked or checked < review


def _needs_review(event: dict, today: str) -> bool:
    happened = str(event.get("date") or "")
    review = str(event.get("review_on") or "")
    checked = str(event.get("phase_checked") or "")
    if event.get("status") == "closed":
        return False
    if len(happened) != 10 or happened >= today:
        return False
    if len(review) != 10 or review > today:
        return False
    return not checked or checked < review


def _scalar(value: str) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return '""'
    if re.fullmatch(r"[A-Za-z0-9_\-]+", text):
        return text
    return json.dumps(text, ensure_ascii=False)


def _patch(path: Path, updates: dict[str, str]) -> None:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return
    parts = text.split("---", 2)
    if len(parts) < 3:
        return
    block = parts[1]
    for key, value in updates.items():
        line = f"{key}: {_scalar(value)}"
        pattern = rf"(?m)^{re.escape(key)}:.*$"
        if re.search(pattern, block):
            block = re.sub(pattern, line, block, count=1)
        else:
            if not block.endswith("\n"):
                block += "\n"
            block += line + "\n"
    path.write_text("---" + block + "---" + parts[2], encoding="utf-8")


def _prompt(vault: Path, events: list[dict]) -> str:
    lines = [
        "[生命周期]",
        "这些事件已经发生，而且到了复核日。对每一条判断现在的影响。",
        "phase 只能是 live、faded、priced_in。",
        "live：影响还在，持仓和观察还要看它。",
        "faded：影响已经消退。",
        "priced_in：这件事已经反映在价格里，笔记不再改下一步仓位。这不是一个新的概率，也不要写成市场价格。",
        "只根据给出的材料。模板示例判成 faded。没有依据就用 live，note 写还要看什么。",
        "只返回一个 JSON 对象：{\"items\":[{\"id\":\"文件路径\",\"phase\":\"live\",\"note\":\"一句\"}]}",
    ]
    for event in events:
        kind = "模板示例" if _hypothetical(vault, event) else "材料"
        lines.append(
            f"- [{kind}] id={event.get('id')} {event.get('date')} {event.get('title')}\n"
            f"  有效期至 {event.get('valid_until') or '不设'}\n"
            f"  摘要：{(event.get('summary') or '（无）')[:400]}"
        )
    return "\n".join(lines)


def _parse(raw: str) -> dict[str, dict]:
    text = raw.strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("生命周期不是 JSON")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("生命周期不是 JSON")
    found = {}
    for item in data.get("items") or []:
        if not isinstance(item, dict):
            continue
        event_id = str(item.get("id") or "").strip()
        phase = str(item.get("phase") or "").strip()
        if event_id and phase in PHASES:
            found[event_id] = {"phase": phase, "note": str(item.get("note") or "").strip()[:160]}
    return found


def _apply(vault: Path, event: dict, phase: str, note: str, today: str) -> None:
    path = vault / str(event.get("id") or "")
    if not path.is_file():
        return
    if _hypothetical(vault, event) and phase == "live":
        phase = "faded"
        note = note or "模板示例，不当作还在生效的影响。"
    review_days = REVIEW_DAYS.get(str(event.get("event_type") or ""), 14)
    updates = {
        "impact_phase": phase,
        "phase_note": note or PHASE_ZH[phase],
        "phase_checked": today,
    }
    if phase == "live":
        nxt = _shift(today, review_days)
        until = str(event.get("valid_until") or "")
        if len(until) == 10 and today < until < nxt:
            nxt = until
        updates["review_on"] = nxt
        updates["status"] = "open"
    else:
        updates["status"] = "closed"
    _patch(path, updates)
    _note("info", f"生命周期 · {event.get('title') or event.get('id')} · {PHASE_ZH[phase]}")


def _delete(vault: Path, event: dict) -> None:
    if _hypothetical(vault, event):
        return
    rel = str(event.get("id") or "")
    root = (vault / "Events").resolve()
    path = (vault / rel).resolve()
    if path.suffix != ".md" or root not in path.parents or not path.is_file():
        return
    path.unlink()
    _note("info", f"已删除过期事件 · {event.get('title') or rel}")


def _cooldown_path() -> Path:
    return _log_dir() / "lifecycle.json"


def _cooling() -> bool:
    path = _cooldown_path()
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    until = str(data.get("next_at") or "")
    return bool(until) and until > datetime.now().astimezone().isoformat(timespec="minutes")


def _cool() -> None:
    path = _cooldown_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    nxt = (datetime.now().astimezone() + timedelta(hours=RETRY_HOURS)).isoformat(timespec="minutes")
    path.write_text(json.dumps({"next_at": nxt}, ensure_ascii=False) + "\n", encoding="utf-8")


def _clear_cool() -> None:
    path = _cooldown_path()
    if path.is_file():
        path.unlink()


def sweep(vault: Path) -> None:
    """复核到期的已发生事件，并删除影响已经结束且过了保留期的笔记。"""
    lock_path = _log_dir() / "lifecycle.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            _sweep_locked(vault)
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _forecast_prompt(vault: Path, events: list[dict]) -> str:
    lines = [
        "[预测复核]",
        "这些事件还没发生，但到了复核日。只调整已有情景的 confidence。",
        "不要新增或删除情景。同一问的 confidence 加总必须是 1。",
        "没有新材料就保持原数字，note 写没有新材料。",
        "只返回一个 JSON 对象："
        '{"items":[{"id":"文件路径","confidences":{"情景id":0.5},"note":"一句"}]}',
    ]
    for event in events:
        lines.append(f"- id={event.get('id')} {event.get('date')} {event.get('title')}")
        lines.append(f"  摘要：{(event.get('summary') or '（无）')[:300]}")
        for item in event.get("scenarios") or []:
            lines.append(
                f"  {item.get('id')} | {item.get('fork') or ''} | {item.get('label') or ''} | {item.get('confidence')}"
            )
    return "\n".join(lines)


def _apply_forecast(vault: Path, event: dict, confidences: dict[str, float], note: str, today: str) -> None:
    path = vault / str(event.get("id") or "")
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    try:
        import news_pull
        text = news_pull._patch_confidences(text, confidences)
        text = news_pull._set_meta(text, "forecast_checked", today)
        text = news_pull._set_meta(text, "forecast_note", note or "复核日到了，预测已看过。")
    except Exception:
        return
    happened = str(event.get("date") or "")
    if len(happened) == 10 and happened > today:
        text = news_pull._set_meta(text, "review_on", happened)
    path.write_text(text, encoding="utf-8")
    _note("info", f"预测复核 · {event.get('title') or event.get('id')}")


def _sweep_forecasts(vault: Path, events: list[dict], today: str) -> None:
    due = [event for event in events if _needs_forecast(event, today) and not _hypothetical(vault, event)]
    if not due or _cooling():
        return
    try:
        import server
        import news_pull
        judged = news_pull._parse_json(server.ask_desk(vault, _forecast_prompt(vault, due)))
    except Exception as exc:
        _cool()
        _note("warn", f"预测复核没有写成 · {exc}"[:180])
        return
    _clear_cool()
    items = judged.get("items") if isinstance(judged, dict) else None
    found = {}
    for item in items or []:
        if isinstance(item, dict) and item.get("id"):
            found[str(item["id"])] = item
    for event in due:
        item = found.get(str(event.get("id") or ""))
        proposed = item.get("confidences") if isinstance(item, dict) else None
        if not isinstance(proposed, dict):
            proposed = {}
        accepted = {}
        try:
            import news_pull
            accepted = news_pull._accepted_confidences({"scenarios": event.get("scenarios") or []}, proposed)
        except Exception:
            accepted = {}
        note = str((item or {}).get("note") or "").strip()[:160] if isinstance(item, dict) else ""
        _apply_forecast(vault, event, accepted, note, today)


def _sweep_locked(vault: Path) -> None:
    today = _today()
    events = read_events(vault)
    for event in events:
        when = cleanup_on(event)
        if when and when <= today:
            _delete(vault, event)
    events = read_events(vault)
    _sweep_forecasts(vault, events, today)
    due = [event for event in read_events(vault) if _needs_review(event, today)]
    if not due or _cooling():
        return
    try:
        import server

        judged = _parse(server.ask_desk(vault, _prompt(vault, due)))
    except Exception as exc:
        _cool()
        _note("warn", f"生命周期没有判成 · {exc}"[:180])
        return
    _clear_cool()
    for event in due:
        item = judged.get(str(event.get("id") or ""))
        if item:
            _apply(vault, event, item["phase"], item["note"], today)
        else:
            _apply(vault, event, "live", "这一轮没有改判断，先保持影响还在。", today)
