"""读取 System/agents.yaml，按角色调用对应的模型。密钥只来自环境变量。"""

from __future__ import annotations

import json
import os
import sys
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
        override = env_value(env_name)
        if override:
            return override
    model = str(role.get("model") or "").strip()
    if not model:
        raise RoleError("角色没有 model。")
    return model


CONFIGURABLE = ("fetcher", "editor")
PROVIDERS = {
    "nim": {"label": "NVIDIA NIM", "key_name": "NVIDIA_API_KEY"},
    "openrouter": {"label": "OpenRouter", "key_name": "OPENROUTER_API_KEY"},
}
ROLE_MODEL_ENV = {"fetcher": "FETCHER_MODEL", "editor": "EDITOR_MODEL"}
ROLE_BLURB = {
    "fetcher": "程序每小时拉取订阅，并用观察与持仓的关键词筛选。这个角色只决定材料进不进收件箱。不写概率、传导和仓位。抓取不可用时，由 Obsidian 编辑暂时顶上归档。",
    "editor": "把收件箱原文归档成笔记：标题、日期、事实和出处。不写概率、传导和仓位。归档不可用时，由新闻抓取暂时顶上。",
}
PEER = {"fetcher": "editor", "editor": "fetcher"}
ROLE_TITLE = {"fetcher": "新闻抓取", "editor": "Obsidian 编辑"}
# 2026-11-27 从两家的公开模型目录核对。只要免费、能对话、不是中国厂商的模型。
# 每个来源都按能力从高到低排列。
FREE_MODELS = {
    "openrouter": [
        {"id": "nvidia/nemotron-3-ultra-550b-a55b:free", "label": "Nemotron 3 Ultra"},
        {"id": "nvidia/nemotron-3.5-super-vl:free", "label": "Nemotron 3.5 Super"},
        {"id": "google/gemma-4-31b-it:free", "label": "Gemma 4 31B"},
        {"id": "google/gemma-4-26b-a4b-it:free", "label": "Gemma 4 26B"},
    ],
    "nim": [
        {"id": "mistralai/mistral-large-4-1t-a52b", "label": "Mistral Large 4"},
        {"id": "nvidia/nemotron-3-ultra-550b-a55b", "label": "Nemotron 3 Ultra"},
        {"id": "nvidia/nemotron-3.5-lightning-30b-a3b", "label": "Nemotron 3.5 Lightning"},
        {"id": "poolside/laguna-xs-2.1", "label": "Laguna XS 2.1"},
    ],
}


def env_file() -> Path | None:
    raw = os.environ.get("KNOCK_ENV_FILE", "").strip()
    if raw:
        path = Path(raw)
        if path.is_file():
            return path
    local = Path(__file__).resolve().parent / ".env"
    if local.is_file():
        return local
    return None


def _read_env_key(path: Path, name: str) -> str:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    prefix = f"{name}="
    for line in lines:
        if line.startswith(prefix):
            return line[len(prefix):].strip().strip('"').strip("'")
    return ""


def env_value(name: str) -> str:
    """密钥文件优先。页面保存后，新进程不用等容器重启。"""
    path = env_file()
    if path is not None:
        value = _read_env_key(path, name).strip()
        if value:
            return value
    return os.environ.get(name, "").strip()


def write_env_key(name: str, value: str) -> None:
    path = env_file()
    if path is None:
        raise RoleError("找不到 scripts/.env，密钥没有写入。")
    lines = path.read_text(encoding="utf-8").splitlines()
    prefix = f"{name}="
    found = False
    out: list[str] = []
    for line in lines:
        if line.startswith(prefix):
            if not found:
                out.append(prefix + value)
                found = True
            continue
        out.append(line)
    if not found:
        if out and out[-1] != "":
            out.append("")
        out.append(prefix + value)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)
    os.environ[name] = value


def clear_env_key(name: str) -> None:
    path = env_file()
    if path is not None and path.is_file():
        lines = path.read_text(encoding="utf-8").splitlines()
        prefix = f"{name}="
        kept = [line for line in lines if not line.startswith(prefix)]
        if kept != lines:
            path.write_text("\n".join(kept) + "\n", encoding="utf-8")
            os.chmod(path, 0o600)
    os.environ.pop(name, None)


def _api_key(provider: dict[str, Any]) -> str:
    names = provider.get("api_key_env") or []
    if isinstance(names, str):
        names = [names]
    for name in names:
        value = env_value(str(name))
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
    roles = agents.get("roles") or {}
    role = roles.get(role_name)
    if not isinstance(role, dict):
        return False
    if role_name not in CONFIGURABLE and role.get("enabled") is False:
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
    timeout: int = 90,
) -> tuple[str, str]:
    """按角色配置调用聊天接口。抓取和编辑互相顶上。返回 (文本, 模型 id)。"""
    try:
        return _invoke(agents, role_name, messages, max_tokens, timeout)
    except (MissingKey, RoleError) as primary:
        peer = PEER.get(role_name)
        if not peer:
            raise
        try:
            text, model = _invoke(agents, peer, messages, max_tokens, timeout)
        except (MissingKey, RoleError):
            raise primary
        _backup_note(role_name, peer, model)
        return text, model


def _backup_note(role_name: str, peer: str, model: str) -> None:
    message = f"{ROLE_TITLE.get(role_name, role_name)}不可用，改由{ROLE_TITLE.get(peer, peer)}顶上 · {model}"
    server = sys.modules.get("server")
    log = getattr(server, "RUNLOG", None) if server is not None else None
    if log is not None:
        log.add("warn", message)


def _invoke(
    agents: dict[str, Any],
    role_name: str,
    messages: list[dict[str, str]],
    max_tokens: int,
    timeout: int,
) -> tuple[str, str]:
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
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:400]
        raise RoleError(f"{role_name} 的接口返回 HTTP {e.code}。请核对 {provider_name} 的密钥和模型 id。{detail}") from e
    except urllib.error.URLError as e:
        raise RoleError(f"无法连接 {role_name} 的接口：{e.reason}") from e
    try:
        message = body["choices"][0]["message"] or {}
    except (KeyError, IndexError, TypeError) as e:
        raise RoleError(f"{role_name} 的返回里没有 choices[0].message。") from e
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        for key in ("reasoning", "reasoning_content"):
            alt = message.get(key)
            if isinstance(alt, str) and "{" in alt and "}" in alt:
                content = alt
                break
    if not isinstance(content, str) or not content.strip():
        raise RoleError(f"{role_name} 的返回是空的。")
    return content, model


def agents_file(vault: Path) -> Path:
    path = vault / "System" / "agents.yaml"
    if not path.is_file():
        raise RoleError("库里没有 System/agents.yaml。")
    return path


def patch_role(vault: Path, role: str, enabled: bool, provider: str, model: str) -> None:
    if role not in CONFIGURABLE:
        raise RoleError("这个角色不在配置页修改。")
    if provider not in PROVIDERS:
        raise RoleError("提供方只能是 NVIDIA NIM 或 OpenRouter。")
    path = agents_file(vault)
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith(f"  {role}:")), None)
    if start is None:
        raise RoleError(f"配置里没有 {role}。")
    end = len(lines)
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if line.startswith("  ") and not line.startswith("    ") and line.strip():
            end = i
            break
        if line and not line.startswith(" "):
            end = i
            break
    block = lines[start:end]

    def set_field(name: str, value: str) -> None:
        prefix = f"    {name}:"
        for i, line in enumerate(block):
            if line.startswith(prefix):
                block[i] = f"{prefix} {value}"
                return
        block.append(f"{prefix} {value}")

    set_field("enabled", "true" if enabled else "false")
    set_field("provider", provider)
    set_field("model", model)
    updated = lines[:start] + block + lines[end:]
    path.write_text("\n".join(updated) + "\n", encoding="utf-8")


def provider_ready(agents: dict[str, Any], provider: str) -> bool:
    try:
        _api_key(provider_config(agents, provider))
    except (MissingKey, RoleError):
        return False
    return True
