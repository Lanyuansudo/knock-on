"""侧栏状态灯。按真实请求判断，不使用演示数据。"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import agents
import sources

_STOP = threading.Event()
_LOCK = threading.Lock()
_VAULT: Path | None = None
_DESK: dict | None = None
_NEWS: dict | None = None
_ROLES: dict[str, dict] = {}
_CATALOGS: dict[str, tuple[float, set[str] | None]] = {}
_AFTER = 0.0
_NEWS_RUNNING = False
_ROLE_RUNNING = False

_UA = "Knock-on status check"
_EVERY = 600.0


def note_test(role: str, ok: bool) -> None:
    with _LOCK:
        cached = dict(_ROLES.get(role) or {})
        cached["state"] = "ok" if ok else "warn"
        cached["detail"] = "正常" if ok else "上次测试没有通过"
        _ROLES[role] = cached


def note_save(role: str) -> None:
    with _LOCK:
        _ROLES.pop(role, None)


def snapshot(vault: Path) -> dict:
    global _VAULT
    _VAULT = vault
    _ensure_news()
    items = [_role_item(vault, "fetcher", "抓取"), _role_item(vault, "editor", "编辑"), _desk(), _news_item(vault)]
    _note_backup(items)
    return {"items": items}


def start(vault: Path) -> None:
    global _VAULT
    _VAULT = vault
    _STOP.clear()
    threading.Thread(target=_loop, name="status-board", daemon=True).start()


def stop() -> None:
    _STOP.set()


def _retry_delay() -> float:
    """出站全灭或模型接口没接通时，一分钟后再探，不把一次失败留满十分钟。"""
    with _LOCK:
        news = _NEWS
        roles = list(_ROLES.values())
    kinds = [row.get("kind") for row in (news or {}).get("rows") or [] if row.get("kind") != "skip"]
    if kinds and all(kind != "ok" for kind in kinds):
        return 60.0
    if any(item.get("detail") == "接口没有接通" for item in roles):
        return 60.0
    return _EVERY


def _loop() -> None:
    global _AFTER
    while not _STOP.is_set():
        _refresh_desk()
        if time.monotonic() >= _AFTER:
            _refresh_news()
            _refresh_roles()
            _AFTER = time.monotonic() + _retry_delay()
        if _STOP.wait(30):
            return


def _note_backup(items: list[dict]) -> None:
    by_id = {item["id"]: item for item in items}
    for name, peer, peer_label in (("fetcher", "editor", "编辑"), ("editor", "fetcher", "抓取")):
        item = by_id.get(name)
        other = by_id.get(peer)
        if not item or not other or item.get("state") == "ok" or other.get("state") != "ok":
            continue
        detail = str(item.get("detail") or "")
        if "顶上" not in detail:
            item["detail"] = f"{detail}。{peer_label}可暂时顶上"


def _item(item_id: str, label: str, state: str, detail: str) -> dict:
    return {"id": item_id, "label": label, "state": state, "detail": detail}


def _role_item(vault: Path, name: str, label: str) -> dict:
    try:
        cfg = agents.load_agents(vault)
    except agents.RoleError:
        return _item(name, label, "warn", "配置没有读出来")
    role = (cfg.get("roles") or {}).get(name)
    if not isinstance(role, dict) or role.get("enabled") is False:
        return _item(name, label, "off", "未启用")
    if not agents.key_is_set(cfg, name):
        provider = str(role.get("provider") or "")
        key_name = agents.PROVIDERS.get(provider, {}).get("key_name", "密钥")
        return _item(name, label, "warn", f"未设置 {key_name}")
    fp = _fingerprint(cfg, role)
    with _LOCK:
        cached = _ROLES.get(name)
    if not cached or cached.get("fp") != fp or "state" not in cached:
        _kick_roles()
        return _item(name, label, "wait", "正在确认")
    return _item(name, label, str(cached.get("state") or "wait"), str(cached.get("detail") or "正在确认"))


def _fingerprint(cfg: dict, role: dict) -> str:
    provider = str(role.get("provider") or "")
    try:
        model = agents.role_model(role)
    except agents.RoleError:
        model = ""
    try:
        key = agents._api_key(agents.provider_config(cfg, provider))
    except (agents.MissingKey, agents.RoleError):
        key = ""
    digest = hashlib.sha256(key.encode()).hexdigest()[:16] if key else ""
    return f"{provider}|{model}|{digest}"


def _desk() -> dict:
    if not os.environ.get("KNOCK_DESK_TOKEN", "").strip():
        return _item("grok", "对话", "off", "未启用")
    with _LOCK:
        cached = _DESK
    if not cached:
        return _item("grok", "对话", "wait", "正在确认")
    return _item("grok", "对话", str(cached["state"]), str(cached["detail"]))


def _news_item(vault: Path) -> dict:
    try:
        registry = sources.load_sources(vault)
        enabled = sources.enabled_sources(registry)
        active = sources.active_sources(vault, registry)
    except sources.SourceError:
        return _item("news", "新闻", "warn", "名单没有读出来")
    if not enabled:
        return _item("news", "新闻", "off", "未启用")
    if not active:
        return _item("news", "新闻", "off", "当前没有要打开的来源")
    names = [_source_name(item) for item in active]
    ids = [item.get("id") for item in active]
    with _LOCK:
        cached = _NEWS
    if not cached or cached.get("ids") != ids:
        _kick_news()
        return _item("news", "新闻", "wait", f"{len(active)} 路正在确认")
    rows = {row["name"]: row["kind"] for row in cached.get("rows") or []}
    bad = []
    checked = []
    for name in names:
        kind = rows.get(name)
        if kind == "skip":
            continue
        checked.append(name)
        if kind == "ok":
            continue
        bad.append(f"{name}拒绝访问" if kind == "denied" else f"{name}不可达")
    names = checked
    if not bad:
        return _item("news", "新闻", "ok", f"{len(names)} 路正常")
    if len(bad) == len(names):
        return _item("news", "新闻", "warn", "都不可用")
    return _item("news", "新闻", "warn", "、".join(bad[:3]))


def _source_name(item: dict) -> str:
    return str(item.get("name") or item.get("id") or "")


def _ensure_news() -> None:
    with _LOCK:
        cached = _NEWS
        running = _NEWS_RUNNING
    if cached is None and not running:
        _kick_news()


def _kick_news() -> None:
    with _LOCK:
        if _NEWS_RUNNING:
            return
    threading.Thread(target=_refresh_news, name="status-news", daemon=True).start()


def _kick_roles() -> None:
    with _LOCK:
        if _ROLE_RUNNING:
            return
    threading.Thread(target=_refresh_roles, name="status-roles", daemon=True).start()


def _refresh_desk() -> None:
    global _DESK
    if not os.environ.get("KNOCK_DESK_TOKEN", "").strip():
        with _LOCK:
            _DESK = None
        return
    state, detail = _desk_status()
    with _LOCK:
        _DESK = {"state": state, "detail": detail}


def _desk_status() -> tuple[str, str]:
    """只探测端口是否在听。不发送口令，不读取会话，不调用模型。"""
    raw = os.environ.get("KNOCK_DESK_URL", "http://host.docker.internal:3920").strip()
    parsed = urlparse(raw if "://" in raw else f"http://{raw}")
    host = parsed.hostname or "host.docker.internal"
    port = parsed.port or 3920
    try:
        with socket.create_connection((host, port), timeout=2):
            return "ok", "正常"
    except Exception:
        return "warn", "对话框没有接通"


def _refresh_news() -> None:
    global _NEWS, _NEWS_RUNNING
    vault = _VAULT
    if vault is None:
        return
    with _LOCK:
        if _NEWS_RUNNING:
            return
        _NEWS_RUNNING = True
    payload = None
    try:
        registry = sources.load_sources(vault)
        active = sources.active_sources(vault, registry)
        payload = {"ids": [item.get("id") for item in active], "rows": _probe_sources(active)}
    except Exception:
        payload = None
    with _LOCK:
        if payload is not None:
            _NEWS = payload
        _NEWS_RUNNING = False


def _probe_sources(active: list[dict]) -> list[dict]:
    if not active:
        return []

    def one(item: dict) -> dict:
        if item.get("feed") is False:
            return {"name": _source_name(item), "kind": "skip"}
        url = str(item.get("home") or "").strip()
        kind = _classify(url) if url else "down"
        return {"name": _source_name(item), "kind": kind}

    with ThreadPoolExecutor(max_workers=min(4, len(active))) as pool:
        return list(pool.map(one, active))


def _classify(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "*/*"}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            response.read(1)
            if 200 <= response.status < 300:
                return "ok"
            return "down"
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 429):
            return "denied"
        return "down"
    except Exception:
        return "down"


def _refresh_roles() -> None:
    global _ROLE_RUNNING
    vault = _VAULT
    if vault is None:
        return
    with _LOCK:
        if _ROLE_RUNNING:
            return
        _ROLE_RUNNING = True
    try:
        cfg = agents.load_agents(vault)
    except agents.RoleError:
        with _LOCK:
            _ROLE_RUNNING = False
        return
    found: dict[str, dict] = {}
    for name in ("fetcher", "editor"):
        role = (cfg.get("roles") or {}).get(name)
        if not isinstance(role, dict) or role.get("enabled") is False or not agents.key_is_set(cfg, name):
            continue
        fp = _fingerprint(cfg, role)
        state, detail = _probe_role(cfg, role)
        found[name] = {"fp": fp, "state": state, "detail": detail}
    with _LOCK:
        for name, payload in found.items():
            _ROLES[name] = payload
        _ROLE_RUNNING = False


def _probe_role(cfg: dict, role: dict) -> tuple[str, str]:
    provider_name = str(role.get("provider") or "")
    try:
        provider = agents.provider_config(cfg, provider_name)
        model = agents.role_model(role)
        key = agents._api_key(provider)
        base = agents._base_url(provider)
    except (agents.MissingKey, agents.RoleError):
        return "warn", "配置没有读出来"
    catalog = _catalog(base)
    if catalog is not None and model not in catalog:
        return "warn", "模型不在提供方名单里"
    if provider_name == "openrouter":
        return _openrouter_key(base, key)
    if provider_name == "nim":
        return _nim_key(base, key, model)
    return "warn", "接口没有接通"


def _catalog(base: str) -> set[str] | None:
    now = time.monotonic()
    cached = _CATALOGS.get(base)
    if cached and now - cached[0] < _EVERY:
        return cached[1]
    ids = _fetch_ids(base + "/models")
    _CATALOGS[base] = (now, ids)
    return ids


def _fetch_ids(url: str) -> set[str] | None:
    request = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            if response.status >= 300:
                return None
            body = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
    rows = body.get("data") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        return None
    return {str(item.get("id")) for item in rows if isinstance(item, dict) and item.get("id")}


def _openrouter_key(base: str, key: str) -> tuple[str, str]:
    code = _status_code(base + "/key", {"Authorization": f"Bearer {key}", "Accept": "application/json"})
    if code is not None and 200 <= code < 300:
        return "ok", "正常"
    if code in (401, 403):
        return "warn", "密钥被拒绝"
    return "warn", "接口没有接通"


def _nim_key(base: str, key: str, model: str) -> tuple[str, str]:
    payload = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": "OK"}],
        "max_tokens": 1,
    }).encode("utf-8")
    code = _status_code(
        base + "/chat/completions",
        {
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        payload,
    )
    if code is not None and 200 <= code < 300:
        return "ok", "正常"
    if code in (401, 403):
        return "warn", "密钥被拒绝"
    if code == 410:
        return "warn", "模型已下线"
    return "warn", "接口没有接通"


def _status_code(url: str, headers: dict[str, str], data: bytes | None = None) -> int | None:
    request = urllib.request.Request(url, data=data, headers={"User-Agent": _UA, **headers}, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            response.read(1)
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception:
        return None
