#!/usr/bin/env python3
"""Knock-on 本地界面。读 Obsidian 库，右侧对话走 knock-on-desk。"""

from __future__ import annotations

import json
import os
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
import sources  # noqa: E402
from read_vault import read_companies, read_events, read_thread, write_thread  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
HOST = os.environ.get("KNOCK_BIND", "0.0.0.0")
PORT = int(os.environ.get("KNOCK_PORT", "8765"))
LOG_KEEP = timedelta(days=30)


class RunLog:
    """本次进程的运行日志。只在内存里，不写盘。退出进程即消失，早于 30 天的条目也会丢掉。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: list[dict[str, str]] = []
        self.started = datetime.now().astimezone()

    def add(self, level: str, message: str) -> None:
        now = datetime.now().astimezone()
        item = {"at": now.isoformat(timespec="seconds"), "level": level, "message": message}
        with self._lock:
            self._items.append(item)
            self._drop_old(now)

    def snapshot(self) -> dict:
        now = datetime.now().astimezone()
        with self._lock:
            self._drop_old(now)
            return {
                "started": self.started.isoformat(timespec="seconds"),
                "retain_days": 30,
                "items": list(self._items),
            }

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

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


def book_rows(vault: Path) -> list[dict]:
    raw = ae.load_watchlist(vault)
    companies = {row["ticker"]: row for row in read_companies(vault)}
    rows = []
    for item in raw.get("tickers") or []:
        if isinstance(item, str):
            symbol, holding, themes, notes, item_name = item.upper(), False, [], "", ""
        elif isinstance(item, dict) and item.get("symbol"):
            holding = bool(item.get("holding"))
            if item.get("watch") is False and not holding:
                continue
            symbol = str(item["symbol"]).upper()
            themes = [str(t) for t in (item.get("themes") or [])]
            notes = str(item.get("notes") or "")
            item_name = str(item.get("name") or "")
        else:
            continue
        company = companies.get(symbol, {})
        rows.append({
            "symbol": symbol,
            "name": company.get("name") or item_name,
            "sector": company.get("sector") or "",
            "line": company.get("line") or "",
            "holding": holding,
            "themes": themes,
            "notes": notes,
        })
    return rows


def roles_public(vault: Path) -> list[dict]:
    cfg = agents.load_agents(vault)
    out = []
    for name, role in (cfg.get("roles") or {}).items():
        if not isinstance(role, dict):
            continue
        try:
            model = agents.role_model(role)
        except agents.RoleError:
            model = ""
        out.append({
            "id": name,
            "title": role.get("title") or name,
            "provider": role.get("provider") or "",
            "model": model,
            "enabled": role.get("enabled") is not False,
            "ready": agents.key_is_set(cfg, name),
        })
    return out


def sources_public(vault: Path) -> dict:
    registry = sources.load_sources(vault)
    active = []
    for item in sources.active_sources(vault, registry):
        active.append({
            "id": item.get("id"),
            "name": item.get("name"),
            "scope": item.get("scope") or "",
            "reason": item.get("_reason") or "",
            "covered": item.get("_covered") or [],
        })
    inactive = []
    for source, reason in sources.inactive_sources(vault, registry):
        inactive.append({"id": source.get("id"), "name": source.get("name"), "reason": reason})
    return {"active": active, "inactive": inactive}


def bootstrap(vault: Path) -> dict:
    return {
        "vault": str(vault),
        "events": read_events(vault),
        "book": book_rows(vault),
        "roles": roles_public(vault),
        "sources": sources_public(vault),
        "thread": read_thread(vault),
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
        branches = []
        for item in event.get("scenarios") or []:
            branches.append(f"{item.get('id')} {item.get('label')} 把握 {item.get('confidence')}")
        if branches:
            lines.append("[分支] " + "；".join(branches))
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


def _send_to_desk(vault: Path, prompt: str) -> str:
    state = _read_desk_state(vault)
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
    try:
        reply = _send_to_desk(vault, _prompt(vault, text, event, history)).strip()
    except DeskError as exc:
        RUNLOG.add("error", f"对话失败 · {event_title} · {exc}")
        raise
    now = datetime.now().isoformat(timespec="minutes")
    history.append({"role": "user", "content": text, "at": now, "event": event_title if event else ""})
    history.append({"role": "assistant", "content": reply, "at": now, "event": event_title if event else "", "model": "grok-4.7"})
    write_thread(vault, history)
    RUNLOG.add("info", f"已回复 · {event_title}")
    return {"reply": reply, "model": "grok-4.7", "thread": history}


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
        if path == "/api/run-log":
            self._json(200, RUNLOG.snapshot())
            return
        if path == "/api/fear":
            self._json(200, fear_index.snapshot())
            return
        self._send(404, b"not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path != "/api/chat":
            self._json(404, {"error": "没有这个接口"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._json(400, {"error": "请求不是 JSON"})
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


def main() -> None:
    vault = resolve_vault()
    Handler.vault = vault
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    RUNLOG.add("info", "界面进程启动")
    fear_index.start()
    print(f"Knock-on  http://{HOST}:{PORT}")
    print(f"库  {vault}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        fear_index.stop()
        RUNLOG.clear()


if __name__ == "__main__":
    main()
