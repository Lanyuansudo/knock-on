"""读取 System/agents.yaml，按角色调用对应的模型。密钥只来自环境变量。"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

class MissingKey(RuntimeError):
    pass


class RoleError(RuntimeError):
    pass


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml  # type: ignore
    except ImportError as e:
        raise RoleError("需要 PyYAML 才能读取角色配置。") from e
    loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(loaded, dict):
        raise RoleError(f"角色配置不是一份映射：{path}")
    return loaded


def vault_root() -> Path:
    raw = os.environ.get("EVENT_VAULT_PATH", "").strip()
    if raw:
        return Path(os.path.expanduser(raw)).resolve()
    for candidate in (Path("/Users/rango/EventVault"), Path.home() / "EventVault"):
        if candidate.is_dir():
            return candidate.resolve()
    return Path(os.path.expanduser("~/EventVault")).resolve()


def load_agents(vault: Path | None = None) -> dict[str, Any]:
    """优先读库里的 System/agents.yaml，没有则用脚本旁的示例。"""
    vault = vault or vault_root()
    candidates = [
        vault / "System" / "agents.yaml",
        Path(__file__).resolve().parent / "agents.example.yaml",
    ]
    for path in candidates:
        if path.is_file():
            data = _load_yaml(path)
            data["_source"] = str(path)
            return data
    raise RoleError("找不到 System/agents.yaml，也找不到 scripts/agents.example.yaml。")


def coordinator_name(agents: dict[str, Any]) -> str:
    return str(agents.get("coordinator") or "grok").strip()


def review_mode(agents: dict[str, Any]) -> str:
    mode = str((agents.get("validity") or {}).get("review") or "uncertain").strip().lower()
    if mode not in {"off", "uncertain", "always"}:
        return "uncertain"
    return mode


def uncertain_types(agents: dict[str, Any]) -> set[str]:
    raw = (agents.get("validity") or {}).get("uncertain_types") or []
    return {str(item).strip().lower() for item in raw if str(item).strip()}


def role_config(agents: dict[str, Any], name: str) -> dict[str, Any]:
    roles = agents.get("roles") or {}
    role = roles.get(name)
    if not isinstance(role, dict):
        raise RoleError(f"角色配置里没有 {name}。")
    if role.get("enabled") is False:
        raise RoleError(f"角色 {name} 已在配置里关掉。")
    return role


def provider_config(agents: dict[str, Any], provider: str) -> dict[str, Any]:
    providers = agents.get("providers") or {}
    cfg = providers.get(provider)
    if not isinstance(cfg, dict):
        raise RoleError(f"未定义模型提供方 {provider}。")
    return cfg


def role_model(role: dict[str, Any]) -> str:
    env_name = str(role.get("model_env") or "").strip()
    if env_name:
        override = os.environ.get(env_name, "").strip()
        if override:
            return override
    model = str(role.get("model") or "").strip()
    if not model:
        raise RoleError("角色没有 model。")
    return model


def _api_key(provider: dict[str, Any]) -> str:
    names = provider.get("api_key_env") or []
    if isinstance(names, str):
        names = [names]
    for name in names:
        value = os.environ.get(str(name), "").strip()
        if value:
            return value
    label = " / ".join(str(n) for n in names) or "（未声明环境变量）"
    raise MissingKey(f"未设置 {label}")


def _base_url(provider: dict[str, Any]) -> str:
    env_name = str(provider.get("base_url_env") or "").strip()
    if env_name:
        override = os.environ.get(env_name, "").strip()
        if override:
            return override.rstrip("/")
    base = str(provider.get("base_url") or "").strip()
    if not base:
        raise RoleError("提供方没有 base_url。")
    return base.rstrip("/")


def key_is_set(agents: dict[str, Any], role_name: str) -> bool:
    try:
        role = role_config(agents, role_name)
        _api_key(provider_config(agents, str(role.get("provider") or "")))
    except (MissingKey, RoleError):
        return False
    return True


def writes_allowed(agents: dict[str, Any], role_name: str, folder: str) -> bool:
    try:
        role = role_config(agents, role_name)
    except RoleError:
        return False
    writes = role.get("writes") or []
    return folder in [str(item) for item in writes]


def format_roles(agents: dict[str, Any]) -> str:
    lines = [f"配置文件：{agents.get('_source', '（未知）')}", f"审核角色：{coordinator_name(agents)}", f"审核时机：{review_mode(agents)}"]
    roles = agents.get("roles") or {}
    for name, role in roles.items():
        if not isinstance(role, dict):
            continue
        provider = str(role.get("provider") or "")
        try:
            model = role_model(role)
        except RoleError:
            model = "（未设置）"
        ready = "密钥已设置" if key_is_set(agents, name) else "密钥未设置"
        state = "启用" if role.get("enabled") is not False else "关闭"
        writes = "、".join(str(item) for item in (role.get("writes") or [])) or "（无）"
        lines.append(f"- {name}（{role.get('title') or name}） {state}，{provider} / {model}，可写 {writes}，{ready}")
    return "\n".join(lines)


def complete(
    agents: dict[str, Any],
    role_name: str,
    messages: list[dict[str, str]],
    max_tokens: int = 2000,
) -> tuple[str, str]:
    """按角色配置调用聊天接口。返回 (文本, 模型 id)。"""
    role = role_config(agents, role_name)
    provider_name = str(role.get("provider") or "").strip()
    provider = provider_config(agents, provider_name)
    model = role_model(role)
    key = _api_key(provider)
    url = _base_url(provider) + "/chat/completions"
    temperature = role.get("temperature", 0.2)
    try:
        temperature = float(temperature)
    except (TypeError, ValueError):
        temperature = 0.2
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if provider_name == "openrouter":
        ref = os.environ.get("OPENROUTER_HTTP_REFERER", "").strip()
        title = os.environ.get("OPENROUTER_APP_TITLE", "EventVault").strip()
        if ref:
            headers["HTTP-Referer"] = ref
        if title:
            headers["X-Title"] = title
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:400]
        raise RoleError(f"{role_name} 的接口返回 HTTP {e.code}。请核对 {provider_name} 的密钥和模型 id。{detail}") from e
    except urllib.error.URLError as e:
        raise RoleError(f"无法连接 {role_name} 的接口：{e.reason}") from e
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise RoleError(f"{role_name} 的返回里没有 choices[0].message.content。") from e
    return content, model
