#!/usr/bin/env python3
"""把一条事件文本分类、分析，并写入 Obsidian 库中的结构化 Markdown 事件笔记。

密钥只从环境变量或 .env 读取，绝不写死在代码里。
默认优先使用 NVIDIA NIM（免费额度），未配置或失败时再尝试 OpenRouter。
没有新文本时不要调用本脚本——不要拿它做空转轮询。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# 可选依赖：python-dotenv、PyYAML。没有也能跑（.env 需自行 export）。
# ---------------------------------------------------------------------------

def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv  # type: ignore
    except ImportError:
        return
    here = Path(__file__).resolve().parent
    for candidate in (here / ".env", Path.cwd() / ".env"):
        if candidate.is_file():
            load_dotenv(candidate)
            return


def _expand(path: str) -> Path:
    return Path(os.path.expanduser(path)).resolve()


def vault_root() -> Path:
    raw = os.environ.get("EVENT_VAULT_PATH", "~/Documents/EventVault")
    return _expand(raw)


def today_iso() -> str:
    # 用户在上海时区；Mac 若已设 Asia/Shanghai，date.today() 即正确。
    return date.today().isoformat()


def load_watchlist(vault: Path) -> dict[str, Any]:
    candidates = [
        vault / "Watchlists" / "watchlist.yaml",
        Path(__file__).resolve().parent / "watchlist.example.yaml",
    ]
    path = next((p for p in candidates if p.is_file()), None)
    if path is None:
        return {"tickers": [], "aliases": {}}
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(text) or {}
    except ImportError:
        data = _minimal_yaml_watchlist(text)
    data.setdefault("tickers", [])
    data.setdefault("aliases", {})
    return data


def _minimal_yaml_watchlist(text: str) -> dict[str, Any]:
    """没有 PyYAML 时的退路：只抽 symbol / 别名，不追求完整 YAML。"""
    symbols = re.findall(r"^\s*-\s+symbol:\s*([A-Za-z0-9.\-]+)\s*$", text, re.M)
    aliases: dict[str, str] = {}
    in_aliases = False
    for line in text.splitlines():
        if re.match(r"^aliases:\s*$", line):
            in_aliases = True
            continue
        if in_aliases:
            if re.match(r"^\S", line) and not line.startswith(" "):
                in_aliases = False
                continue
            m = re.match(r"^\s+([^:#]+):\s*([A-Za-z0-9.\-]+)\s*$", line)
            if m:
                aliases[m.group(1).strip()] = m.group(2).strip()
    return {
        "tickers": [{"symbol": s} for s in symbols],
        "aliases": aliases,
    }


def watch_symbols(watchlist: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for item in watchlist.get("tickers") or []:
        if isinstance(item, str):
            out.append(item.upper())
        elif isinstance(item, dict) and item.get("symbol"):
            out.append(str(item["symbol"]).upper())
    return out


def normalize_ticker(token: str, watchlist: dict[str, Any]) -> str:
    t = token.strip().upper()
    aliases = {str(k).upper(): str(v).upper() for k, v in (watchlist.get("aliases") or {}).items()}
    return aliases.get(t, t)


# ---------------------------------------------------------------------------
# LLM
# ---------------------------------------------------------------------------

SCHEMA_HINT = """
请只返回一个 JSON 对象（不要 Markdown 围栏，不要解说），字段如下：
{
  "title": "简短中文标题",
  "date": "YYYY-MM-DD",
  "slug": "英文短横线别名，如 orcl-tencent-compute",
  "tickers": ["NVDA"],
  "event_type": "earnings|product|legal|mna|policy|geopol|management|other",
  "status": "open",
  "severity": "low|medium|high|critical",
  "impact_direction": "bullish|bearish|mixed|unclear",
  "horizon": "immediate|short|medium|long",
  "second_order": true,
  "related_companies": ["Tencent"],
  "source": "来源简称或空字符串",
  "source_url": "",
  "confidence": "low|medium|high",
  "tags": ["event", "policy"],
  "summary": "三四句中文摘要",
  "facts_verified": ["已核验事实"],
  "facts_unverified": ["待核验事实"],
  "transmission": ["一阶：...", "二阶：..."],
  "impacts": [
    {"ticker": "NVDA", "direction": "mixed", "thesis": "逻辑", "monitors": ["监测点"]}
  ],
  "monitors": ["总监测点"],
  "open_questions": ["待验证问题"]
}
tickers 只能使用观察列表中的代码（已做别名映射，如 TSMC→TSM）。
不在观察列表、但出现在传导链上的名称放入 related_companies。
不确定的事实一律放进 facts_unverified，不要编造已核验事实。
""".strip()


def build_messages(text: str, symbols: list[str], aliases: dict[str, str], event_date: str) -> list[dict[str, str]]:
    alias_txt = ", ".join(f"{k}→{v}" for k, v in aliases.items()) or "（无）"
    system = (
        "你是事件分析助手，服务于个人投资研究笔记。"
        "只做分类、传导和影响判断，不要给出买卖指令，不要编造来源。"
        "输出必须是合法 JSON。"
    )
    user = (
        f"今天日期：{event_date}\n"
        f"观察列表：{', '.join(symbols) or '（空）'}\n"
        f"别名映射：{alias_txt}\n\n"
        f"事件原文：\n{text.strip()}\n\n"
        f"{SCHEMA_HINT}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _chat(url: str, key: str, payload: dict[str, Any], extra_headers: dict[str, str] | None = None) -> str:
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:400]
        raise SystemExit(f"模型接口返回 HTTP {e.code}。请检查密钥、模型名和额度。详情已截断：{detail}") from e
    except urllib.error.URLError as e:
        raise SystemExit(f"无法连接模型接口：{e.reason}") from e
    try:
        return body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise SystemExit("模型返回格式无法解析（缺少 choices[0].message.content）。") from e


def nim_key() -> str:
    return (os.environ.get("NVIDIA_API_KEY") or os.environ.get("NVIDIA_NIM_API_KEY") or "").strip()


def openrouter_key() -> str:
    return (os.environ.get("OPENROUTER_API_KEY") or "").strip()


def call_nim(messages: list[dict[str, str]]) -> tuple[str, str]:
    key = nim_key()
    if not key:
        raise RuntimeError("未设置 NVIDIA_API_KEY 或 NVIDIA_NIM_API_KEY")
    base = os.environ.get("NVIDIA_NIM_BASE_URL", "https://integrate.api.nvidia.com/v1").rstrip("/")
    model = os.environ.get("NVIDIA_NIM_MODEL", "meta/llama-3.1-8b-instruct")
    content = _chat(
        f"{base}/chat/completions",
        key,
        {"model": model, "messages": messages, "temperature": 0.2, "max_tokens": 2000},
    )
    return content, model


def call_openrouter(messages: list[dict[str, str]]) -> tuple[str, str]:
    key = openrouter_key()
    if not key:
        raise RuntimeError("未设置 OPENROUTER_API_KEY")
    base = os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
    model = os.environ.get("OPENROUTER_MODEL", "openai/gpt-4o-mini")
    extra: dict[str, str] = {}
    ref = os.environ.get("OPENROUTER_HTTP_REFERER", "").strip()
    title = os.environ.get("OPENROUTER_APP_TITLE", "EventVault").strip()
    if ref:
        extra["HTTP-Referer"] = ref
    if title:
        extra["X-Title"] = title
    content = _chat(
        f"{base}/chat/completions",
        key,
        {"model": model, "messages": messages, "temperature": 0.2, "max_tokens": 2000},
        extra_headers=extra or None,
    )
    return content, model


def parse_model_json(raw: str) -> dict[str, Any]:
    text = raw.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)
    else:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            text = text[start : end + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise SystemExit("模型没有返回合法 JSON，请用 --dry-run 检查提示词或换模型重试。") from e
    if not isinstance(data, dict):
        raise SystemExit("模型 JSON 根节点不是对象。")
    return data


def stub_analysis(text: str, symbols: list[str], event_date: str) -> dict[str, Any]:
    """不调用模型时的占位结果，便于先打通写文件路径。"""
    mentioned = [s for s in symbols if re.search(rf"\b{re.escape(s)}\b", text, re.I)]
    if re.search(r"\bTSMC\b|台积电", text, re.I) and "TSM" not in mentioned and "TSM" in symbols:
        mentioned.append("TSM")
    title = "（待分析）" + re.sub(r"\s+", " ", text).strip()[:40]
    return {
        "title": title,
        "date": event_date,
        "slug": "draft",
        "tickers": mentioned,
        "event_type": "other",
        "status": "open",
        "severity": "medium",
        "impact_direction": "unclear",
        "horizon": "short",
        "second_order": False,
        "related_companies": [],
        "source": "",
        "source_url": "",
        "confidence": "low",
        "tags": ["event", "draft"],
        "summary": "此为 --dry-run 占位，未经模型分析。原文已保存，请配置密钥后重新运行。",
        "facts_verified": [],
        "facts_unverified": [re.sub(r"\s+", " ", text).strip()[:300]],
        "transmission": [],
        "impacts": [],
        "monitors": [],
        "open_questions": ["需要模型分析后才能判断传导与影响。"],
    }


# ---------------------------------------------------------------------------
# 写笔记
# ---------------------------------------------------------------------------

def _yaml_scalar(value: Any) -> str:
    if value is None:
        return '""'
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    if re.search(r'[:#\n"-]|^\s|\s$', str(value)) or text == "":
        return f'"{text}"'
    return text


def _yaml_list(items: list[Any], indent: int = 0) -> str:
    pad = " " * indent
    if not items:
        return "[]"
    lines = []
    for it in items:
        lines.append(f"{pad}- {_yaml_scalar(it)}")
    return "\n".join(lines)


def slugify(data: dict[str, Any]) -> str:
    slug = str(data.get("slug") or "").strip().lower()
    slug = re.sub(r"[^a-z0-9\-]+", "-", slug).strip("-")
    if slug and slug != "draft":
        return slug
    tickers = [str(t).lower() for t in (data.get("tickers") or [])][:3]
    if tickers:
        return "-".join(tickers)
    digest = hashlib.sha256(str(data.get("title") or "event").encode("utf-8")).hexdigest()[:8]
    return digest


def normalize_result(data: dict[str, Any], watchlist: dict[str, Any], model_name: str, event_date: str) -> dict[str, Any]:
    symbols = set(watch_symbols(watchlist))
    raw_tickers = data.get("tickers") or []
    tickers: list[str] = []
    for t in raw_tickers:
        mapped = normalize_ticker(str(t), watchlist)
        if mapped in symbols and mapped not in tickers:
            tickers.append(mapped)
    tags = data.get("tags") or ["event"]
    if "event" not in tags:
        tags = ["event"] + list(tags)
    date_s = str(data.get("date") or event_date)
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_s):
        date_s = event_date
    return {
        "type": "event",
        "title": str(data.get("title") or "未命名事件").strip(),
        "date": date_s,
        "allDay": True,
        "tickers": tickers,
        "event_type": str(data.get("event_type") or "other"),
        "status": str(data.get("status") or "open"),
        "severity": str(data.get("severity") or "medium"),
        "impact_direction": str(data.get("impact_direction") or "unclear"),
        "horizon": str(data.get("horizon") or "short"),
        "second_order": bool(data.get("second_order") or False),
        "related_companies": [str(x) for x in (data.get("related_companies") or [])],
        "source": str(data.get("source") or ""),
        "source_url": str(data.get("source_url") or ""),
        "confidence": str(data.get("confidence") or "low"),
        "analyzed": today_iso(),
        "model": model_name,
        "tags": [str(t) for t in tags],
        "summary": str(data.get("summary") or "").strip(),
        "facts_verified": [str(x) for x in (data.get("facts_verified") or [])],
        "facts_unverified": [str(x) for x in (data.get("facts_unverified") or [])],
        "transmission": [str(x) for x in (data.get("transmission") or [])],
        "impacts": data.get("impacts") or [],
        "monitors": [str(x) for x in (data.get("monitors") or [])],
        "open_questions": [str(x) for x in (data.get("open_questions") or [])],
        "slug": slugify(data),
    }


def render_note(data: dict[str, Any]) -> str:
    fm = [
        "---",
        "type: event",
        f"title: {_yaml_scalar(data['title'])}",
        f"date: {data['date']}",
        "allDay: true",
        "tickers:" if data["tickers"] else "tickers: []",
    ]
    if data["tickers"]:
        fm.append(_yaml_list(data["tickers"]))
    for key in (
        "event_type",
        "status",
        "severity",
        "impact_direction",
        "horizon",
    ):
        fm.append(f"{key}: {data[key]}")
    fm.append(f"second_order: {_yaml_scalar(data['second_order'])}")
    if data["related_companies"]:
        fm.append("related_companies:")
        fm.append(_yaml_list(data["related_companies"]))
    else:
        fm.append("related_companies: []")
    fm.append(f"source: {_yaml_scalar(data['source'])}")
    fm.append(f"source_url: {_yaml_scalar(data['source_url'])}")
    fm.append(f"confidence: {data['confidence']}")
    fm.append(f"analyzed: {data['analyzed']}")
    fm.append(f"model: {_yaml_scalar(data['model'])}")
    fm.append("tags:")
    fm.append(_yaml_list(data["tags"]))
    fm.append("---")

    def bullets(items: list[str]) -> str:
        if not items:
            return "- （无）"
        return "\n".join(f"- {x}" for x in items)

    rows = ["| 代码 | 方向 | 逻辑 | 监测点 |", "|------|------|------|--------|"]
    impacts = data.get("impacts") or []
    if not impacts:
        rows.append("|  |  |  |  |")
    else:
        for it in impacts:
            if not isinstance(it, dict):
                continue
            monitors = it.get("monitors") or []
            mon = "；".join(str(m) for m in monitors) if isinstance(monitors, list) else str(monitors)
            rows.append(
                f"| {it.get('ticker', '')} | {it.get('direction', '')} | {it.get('thesis', '')} | {mon} |"
            )

    body = [
        f"# {data['title']}",
        "",
        "## 摘要",
        "",
        data.get("summary") or "（无）",
        "",
        "## 事实",
        "",
        "### 已核验",
        "",
        bullets(data.get("facts_verified") or []),
        "",
        "### 待核验",
        "",
        bullets(data.get("facts_unverified") or []),
        "",
        "## 传导链",
        "",
        bullets(data.get("transmission") or []),
        "",
        "## 分标的影响",
        "",
        "\n".join(rows),
        "",
        "## 监测点",
        "",
        bullets(data.get("monitors") or []),
        "",
        "## 待验证问题",
        "",
        bullets(data.get("open_questions") or []),
        "",
    ]
    return "\n".join(fm) + "\n\n" + "\n".join(body)


def content_hash(text: str) -> str:
    norm = re.sub(r"\s+", " ", text).strip().lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def processed_log(vault: Path) -> Path:
    return vault / "00-Inbox" / ".processed.json"


def load_processed(vault: Path) -> dict[str, Any]:
    path = processed_log(vault)
    if not path.is_file():
        return {"hashes": {}}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"hashes": {}}


def save_processed(vault: Path, data: dict[str, Any]) -> None:
    path = processed_log(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def note_path(vault: Path, data: dict[str, Any]) -> Path:
    year, month, _ = data["date"].split("-")
    folder = vault / "Events" / year / month
    folder.mkdir(parents=True, exist_ok=True)
    base = folder / f"{data['date']}-{data['slug']}.md"
    if not base.exists():
        return base
    for i in range(2, 20):
        alt = folder / f"{data['date']}-{data['slug']}-{i}.md"
        if not alt.exists():
            return alt
    raise SystemExit(f"同名笔记过多：{base}")


def choose_provider(explicit: str) -> str:
    explicit = (explicit or os.environ.get("LLM_PROVIDER") or "auto").lower()
    if explicit not in {"auto", "nim", "openrouter", "none"}:
        raise SystemExit("LLM_PROVIDER / --provider 只能是 auto、nim、openrouter 或 none")
    return explicit


def run_model(provider: str, messages: list[dict[str, str]]) -> tuple[str, str]:
    errors: list[str] = []
    if provider in {"auto", "nim"}:
        if nim_key():
            try:
                return call_nim(messages)
            except RuntimeError as e:
                errors.append(str(e))
            except SystemExit as e:
                if provider == "nim":
                    raise
                errors.append(str(e))
        elif provider == "nim":
            raise SystemExit("已指定 NIM，但未设置 NVIDIA_API_KEY 或 NVIDIA_NIM_API_KEY。")
    if provider in {"auto", "openrouter"}:
        if openrouter_key():
            return call_openrouter(messages)
        if provider == "openrouter":
            raise SystemExit("已指定 OpenRouter，但未设置 OPENROUTER_API_KEY。")
    hint = "；".join(errors) if errors else "未设置 NVIDIA_API_KEY / NVIDIA_NIM_API_KEY 或 OPENROUTER_API_KEY"
    raise SystemExit(f"没有可用的模型接口。{hint}。可先用 --dry-run 打通写文件。")


def main(argv: list[str] | None = None) -> int:
    _load_dotenv()
    parser = argparse.ArgumentParser(
        description="分析一条事件并写入 Obsidian 库（只在确有新文本时调用模型）。"
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--text", help="直接传入事件原文")
    src.add_argument("--file", dest="file_path", help="从文件读取事件原文（建议放在 00-Inbox/）")
    parser.add_argument("--provider", choices=["auto", "nim", "openrouter", "none"], default=None,
                        help="默认 auto：先 NIM 后 OpenRouter")
    parser.add_argument("--dry-run", action="store_true",
                        help="不调用模型，生成占位笔记并打印路径（可加 --write 落盘）")
    parser.add_argument("--write", action="store_true",
                        help="与 --dry-run 一起用时仍写入库；正式分析默认就会写入")
    parser.add_argument("--force", action="store_true", help="忽略「相同原文已处理」记录，重新分析")
    parser.add_argument("--date", dest="event_date", help="覆盖事件日期，格式 YYYY-MM-DD")
    parser.add_argument("--stdout", action="store_true", help="把生成的 Markdown 打到标准输出")
    args = parser.parse_args(argv)

    if args.event_date and not re.match(r"^\d{4}-\d{2}-\d{2}$", args.event_date):
        raise SystemExit("--date 必须是 YYYY-MM-DD")
    event_date = args.event_date or today_iso()

    if args.file_path:
        fp = _expand(args.file_path)
        if not fp.is_file():
            raise SystemExit(f"找不到文件：{fp}")
        raw_text = fp.read_text(encoding="utf-8")
    else:
        raw_text = args.text or ""
    if not raw_text.strip():
        raise SystemExit("事件原文是空的。")

    vault = vault_root()
    watchlist = load_watchlist(vault)
    symbols = watch_symbols(watchlist)
    digest = content_hash(raw_text)
    log = load_processed(vault)
    hashes: dict[str, Any] = log.setdefault("hashes", {})
    if digest in hashes and not args.force:
        prev = hashes[digest]
        print(f"相同原文已处理过：{prev.get('path', '（无路径）')}。若要重跑，加 --force。")
        return 0

    provider = choose_provider(args.provider) if not args.dry_run else "none"
    if args.dry_run or provider == "none":
        result = stub_analysis(raw_text, symbols, event_date)
        model_name = "dry-run"
    else:
        messages = build_messages(raw_text, symbols, watchlist.get("aliases") or {}, event_date)
        raw, model_name = run_model(provider, messages)
        result = parse_model_json(raw)

    data = normalize_result(result, watchlist, model_name, event_date)
    markdown = render_note(data)

    should_write = (not args.dry_run) or args.write
    out_path: Path | None = None
    if should_write:
        if not vault.exists():
            raise SystemExit(
                f"找不到库目录：{vault}\n"
                "请先把 vault-template 复制到该路径，或设置 EVENT_VAULT_PATH。"
            )
        out_path = note_path(vault, data)
        out_path.write_text(markdown, encoding="utf-8")
        hashes[digest] = {
            "path": str(out_path),
            "analyzed": data["analyzed"],
            "title": data["title"],
        }
        save_processed(vault, log)
        print(f"已写入：{out_path}")
    else:
        print("dry-run 未写入（若要占位落盘，加上 --write）。")

    if args.stdout or not should_write:
        print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
