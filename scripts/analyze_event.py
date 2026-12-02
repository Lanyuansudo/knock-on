#!/usr/bin/env python3
"""把一条事件文本归档进 Obsidian，并由研究助手补上推理和预测。

归档用配置里的编辑或抓取模型。情景、概率、传导和仓位只问 Grok。
密钥只从环境变量或 .env 读取，绝不写死在代码里。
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
from datetime import date, datetime, timedelta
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
    raw = os.environ.get("EVENT_VAULT_PATH", "").strip()
    if raw:
        return _expand(raw)
    for candidate in (Path("/Users/rango/EventVault"), Path.home() / "EventVault"):
        if candidate.is_dir():
            return candidate.resolve()
    return _expand("~/EventVault")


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


SIDE_LABEL = {
    "upstream": "上游",
    "downstream": "下游",
    "competitor": "竞争对手",
}

ROLE_MAP = {
    "upstream": "upstream",
    "downstream": "downstream",
    "competitor": "competitor",
    "supplier": "upstream",
    "customer": "downstream",
    "rival": "competitor",
    "上游": "upstream",
    "供应商": "upstream",
    "下游": "downstream",
    "客户": "downstream",
    "竞争对手": "competitor",
    "竞争": "competitor",
    "对手": "competitor",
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


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    raw, body = parts[1], parts[2]
    try:
        import yaml  # type: ignore
    except ImportError:
        matched = re.search(r"^ticker:\s*([A-Za-z0-9.\-]+)\s*$", raw, re.M)
        meta = {"type": "chain", "nodes": []}
        if matched:
            meta["ticker"] = matched.group(1)
        return meta, body
    try:
        loaded = yaml.safe_load(raw) or {}
    except Exception:
        return {}, body
    return loaded if isinstance(loaded, dict) else {}, body


def chain_excerpt(body: str) -> str:
    text = re.sub(r"```dataview.*?```", "", body, flags=re.S)
    text = re.split(r"\n## 相关事件\b", text, maxsplit=1)[0].strip()
    if len(text) > 3500:
        text = text[:3500].rstrip() + "…"
    return text


def load_chains(vault: Path) -> list[dict[str, Any]]:
    """读取 Chains/ 下的产业链笔记。一持仓一页，供模型判断上游、下游和竞争对手。"""
    folder = vault / "Chains"
    if not folder.is_dir():
        return []
    found: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.md")):
        meta, body = split_frontmatter(path.read_text(encoding="utf-8"))
        if str(meta.get("type") or "") != "chain":
            continue
        ticker = str(meta.get("ticker") or path.stem).strip().upper()
        if not ticker:
            continue
        nodes = meta.get("nodes") if isinstance(meta.get("nodes"), list) else []
        found.append({
            "ticker": ticker,
            "name": str(meta.get("name") or ""),
            "nodes": nodes,
            "excerpt": chain_excerpt(body),
        })
    return found


def chain_prompt_block(chains: list[dict[str, Any]]) -> str:
    if not chains:
        return "产业链：库里还没有 Chains/ 笔记。只按观察列表判断 tickers。"
    lines = [
        "产业链：每只持仓一页，文件在 Chains/<代码>.md。",
        "新闻落在某页的上游、下游或竞争对手时，影响可以传导到该持仓。",
        "只有写得出具体路径时才填 chain_hits。名字同时出现在两边，本身不算命中。",
        "竞争对手的进展单独判断方向：对手拿到客户、良率或产能，通常会分流订单；对手受阻则相反。方向不清就写 unclear。",
    ]
    for chain in chains:
        title = f"{chain['ticker']} {chain.get('name') or ''}".strip()
        lines.append(f"\n## {title}")
        grouped: dict[str, list[str]] = {"upstream": [], "downstream": [], "competitor": []}
        other: list[str] = []
        for node in chain.get("nodes") or []:
            if not isinstance(node, dict) or not node.get("name"):
                continue
            label = str(node["name"])
            aliases = [str(a) for a in (node.get("aliases") or []) if str(a).strip()]
            if aliases:
                label += "（" + "、".join(aliases) + "）"
            what = str(node.get("what") or "").strip()
            if what:
                label += "：" + what
            also = str(node.get("also") or "").strip()
            if also:
                label += "；兼" + SIDE_LABEL.get(also, also)
            side = str(node.get("side") or "")
            if side in grouped:
                grouped[side].append(label)
            else:
                other.append(label)
        for side, items in grouped.items():
            if items:
                lines.append(f"{SIDE_LABEL[side]}：" + "；".join(items))
        if other:
            lines.append("其他：" + "；".join(other))
        excerpt = str(chain.get("excerpt") or "").strip()
        if excerpt:
            lines.append("笔记摘录：\n" + excerpt)
    return "\n".join(lines)


def canonical_role(value: str) -> str:
    text = value.strip()
    return ROLE_MAP.get(text.lower()) or ROLE_MAP.get(text) or ""


def resolve_chain_holding(token: str, watchlist: dict[str, Any], alias: dict[str, str]) -> str:
    mapped = normalize_ticker(token, watchlist)
    if mapped in alias:
        return alias[mapped]
    return alias.get(token.strip().upper(), "")


def normalize_chain_hits(
    raw_hits: Any,
    chains: list[dict[str, Any]],
    watchlist: dict[str, Any],
) -> tuple[list[str], list[str], list[dict[str, str]]]:
    alias: dict[str, str] = {}
    for chain in chains:
        ticker = str(chain.get("ticker") or "").upper()
        if not ticker:
            continue
        alias[ticker] = ticker
        name = str(chain.get("name") or "").strip()
        if name:
            alias[name.upper()] = ticker
    holdings: list[str] = []
    nodes: list[str] = []
    hits: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in raw_hits or []:
        if not isinstance(item, dict):
            continue
        holding = resolve_chain_holding(str(item.get("holding") or ""), watchlist, alias)
        role = canonical_role(str(item.get("role") or ""))
        node = re.sub(r"\s+", " ", str(item.get("node") or "")).strip()
        path = re.sub(r"\s+", " ", str(item.get("path") or "")).strip()
        if not holding or not role or not node or not path:
            continue
        key = (holding, role, node.lower())
        if key in seen:
            continue
        seen.add(key)
        hits.append({"holding": holding, "role": role, "node": node, "path": path})
        if holding not in holdings:
            holdings.append(holding)
        if node not in nodes:
            nodes.append(node)
    return holdings, nodes, hits


# ---------------------------------------------------------------------------
# LLM
# ---------------------------------------------------------------------------

SCHEMA_HINT = """
请只返回一个 JSON 对象（不要 Markdown 围栏，不要解说），字段如下：
{
  "title": "简短中文标题",
  "date": "YYYY-MM-DD",
  "pending": false,
  "slug": "英文短横线别名，如 orcl-tencent-compute",
  "tickers": ["NVDA"],
  "scope": "market|industry|company",
  "industries": ["Semiconductors"],
  "event_type": "earnings|product|legal|mna|policy|election|conflict|geopol|management|other",
  "status": "open",
  "severity": "low|medium|high|critical",
  "impact_direction": "bullish|bearish|mixed|unclear",
  "horizon": "immediate|short|medium|long",
  "review_on": "YYYY-MM-DD，下次必须重读这条笔记的日期",
  "valid_until": "YYYY-MM-DD，或空字符串。空表示没有硬性截止",
  "valid_basis": "一句中文：为什么是这个窗口。说得清才写，说不清就留空字符串",
  "validity_uncertain": false,
  "second_order": true,
  "related_companies": ["Tencent"],
  "chain_hits": [
    {"holding": "TSM", "role": "upstream|downstream|competitor", "node": "产业链节点名", "path": "这个节点的变化如何传到持仓"}
  ],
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
  "open_questions": ["待验证问题"],
  "scenarios": [
    {"id": "A", "fork": "这一问的名字", "parent": "", "label": "互斥结果", "confidence": 0.5, "knock_on": "这一支的传导", "tickers": ["NVDA"], "stance": {"TSM": "持有"}, "bullish": [{"name": "NVDA", "kind": "stock", "note": "为什么这一支利好"}], "bearish": [{"name": "数据中心资本开支", "kind": "sector", "note": "为什么这一支利空"}]}
  ]
}
scope 是影响面，不要和 horizon 混用。
议息、战争、选举结果用 market，tickers 可以留空，因为它们打到全部观察和持仓。
一条产业链或一个行业用 industry，并在 industries 里写公司页 sector 的同样字样，例如 Semiconductors。
只打到个别公司用 company。
原文如果是商讨、拟议、据报道或尚未宣布，仍然要写成事件。第一问就是这件事成不成，不要把它写成已经发生。没证实的放进 facts_unverified。
date 是事情发生或公布的那一天，不是这篇报道的日期。听证、财报、投票还没到时，date 用那个未来的日子。还没有确定日子、事情仍在商谈时，date 用报道日，并把 pending 设为 true。
同一个问题的几个互斥结果必须写在同一个 fork 里，confidence 相加为 1。不要把每一支拆成一个单独的 fork。
国会听证、作证、出口管制问询还没召开时也要写成事件。第一问是这场听证对出口管制和行业信心的口径，不要把未经证实的人事或安全指控写成已核验事实。
公司已经排定财报日、数字还没公布时，也要写成事件。第一问是这份业绩和下一季指引把需求读成哪一种。日历上的一致预期不是公司指引，放进 facts_unverified，并写明它来自日历。不要把还没公布的营收和利润写成已核验事实。
结果还没发生时，用 scenarios 做多步推理。同一个 fork 是一个问题，里面的 confidence 是该结果的预测概率，必须相加为 1。后一个问题只有在前一支发生后才看时，parent 填那一支的 id。不要把一条链上的每一格都写成必然发生，也不要把整条链都标成利好或利空。
每一支都要写 bullish 和 bearish，可以是空数组。bullish 是这一支利好的股票或板块，bearish 是利空的。股票 kind 为 stock，name 必须是持仓或观察列表里的代码。板块 kind 为 sector，name 用中文板块名。note 用一句中文说明为什么是这一支。没被这一支改方向的代码不要写。持仓和观察都要逐个看过。子分支要写这一整支世界里的利好和利空，让人只看这一支也完整。stance 只写这一支真发生时持仓要加仓、减仓还是持有。没有分歧时 scenarios 为 []。
tickers 只能使用观察列表中的代码（已做别名映射，如 TSMC→TSM）。
不在观察列表、但出现在传导链上的名称放入 related_companies。
chain_hits.holding 必须是某条产业链的代码。该代码若在观察列表里，同时放进 tickers。
节点公司不在观察列表时，名称写入 related_companies。没有命中时 chain_hits 为 []。
有效期按事件种类填写，不要把 horizon 当成截止日期。
财报 earnings：review_on 约一周，valid_until 约三周；原文写了下一次财报日，可以把 valid_until 设成那一天。
中期选举等 election：valid_until 只用原文里的投票日、认证日或就职日；没写就留空。review_on 用更近的那个节点，没有就两周。
战争 conflict：valid_until 留空，除非原文有停火日或明确期限；review_on 两周。
政策、诉讼、制裁没有已知生效日或判决日时，valid_until 留空。
status 保持 open。不要编造投票日、停火日或财报日。
选举、战争、政策、诉讼、制裁如果原文里没有日期、你也写不出 valid_basis，把 validity_uncertain 设为 true，valid_basis 留空。说得清窗口就设为 false。
不确定的事实一律放进 facts_unverified，不要编造已核验事实。
""".strip()


FILING_HINT = """
请只返回一个 JSON 对象（不要 Markdown 围栏，不要解说），字段如下：
{
  "title": "简短中文标题",
  "date": "YYYY-MM-DD",
  "pending": false,
  "slug": "英文短横线别名",
  "tickers": ["NVDA"],
  "scope": "market|industry|company",
  "industries": ["Semiconductors"],
  "event_type": "earnings|product|legal|mna|policy|election|conflict|geopol|management|other",
  "status": "open",
  "horizon": "immediate|short|medium|long",
  "related_companies": ["Tencent"],
  "source": "来源简称或空字符串",
  "source_url": "",
  "tags": ["event"],
  "summary": "三四句中文，只复述原文",
  "facts_verified": ["原文已经写明的事实"],
  "facts_unverified": ["原文没证实的说法"]
}
这是归档，不是研究判断。不要写 scenarios、confidence、stance、knock_on、bullish、bearish、transmission、impact_direction、severity。
不要写概率、仓位、利好、利空或传导。
scope 是影响面。议息、战争、选举结果用 market。一条产业链或一个行业用 industry。只打到个别公司用 company。
date 是事情发生或公布的那一天，不是这篇报道的日期，也不是今天。原文写了报道日时，事件日不能晚于报道日。标题只是在复述已经宣布的交易时，date 用宣布日；原文没有宣布日就用报道日。听证、财报、投票还没到时，date 用那个未来的日子。还没有确定日子时，date 用报道日，并把 pending 设为 true。
tickers 只能使用观察列表中的代码。不在名单上的名称放入 related_companies。
没证实的放进 facts_unverified。不要编造原文里没有的日期和数字。
""".strip()

DECISION_FIELDS = (
    "scenarios",
    "transmission",
    "impacts",
    "chain_hits",
    "impact_direction",
    "severity",
    "confidence",
    "second_order",
    "monitors",
    "open_questions",
)


def filing_messages(
    text: str,
    symbols: list[str],
    aliases: dict[str, str],
    event_date: str,
) -> list[dict[str, str]]:
    alias_txt = ", ".join(f"{k}→{v}" for k, v in aliases.items()) or "（无）"
    system = (
        "你只把新闻原文归档成笔记字段。"
        "不要做推理，不要写预测概率，不要写仓位、利好、利空或传导。"
        "输出必须是合法 JSON。"
    )
    user = (
        f"今天日期：{event_date}\n"
        f"观察列表：{', '.join(symbols) or '（空）'}\n"
        f"别名映射：{alias_txt}\n\n"
        f"事件原文：\n{text.strip()}\n\n"
        f"{FILING_HINT}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def decision_prompt(
    text: str,
    symbols: list[str],
    aliases: dict[str, str],
    event_date: str,
    filing: dict[str, Any],
    chains: list[dict[str, Any]] | None = None,
) -> str:
    alias_txt = ", ".join(f"{k}→{v}" for k, v in aliases.items()) or "（无）"
    filed = {
        "title": filing.get("title"),
        "date": filing.get("date"),
        "event_type": filing.get("event_type"),
        "tickers": filing.get("tickers"),
        "summary": filing.get("summary"),
        "facts_verified": filing.get("facts_verified"),
        "facts_unverified": filing.get("facts_unverified"),
    }
    return (
        "[事件分析]\n"
        "下面是已经归档的事实。你只补研究判断：情景、预测概率、传导、利好利空和仓位。\n"
        "不要新编原文里没有的数字、日期或已核验事实。同一问的 confidence 加总必须是 1。\n"
        "stance 只写这一支真会改仓位的持仓，取值只限加仓、减仓、持有。没被这一支改到的名字不要写。\n"
        "标成模板示例或假想的材料不要当成事实，也不要据此改仓位。\n"
        "只返回一个 JSON 对象，不要解说。\n"
        f"今天日期：{event_date}\n"
        f"观察列表：{', '.join(symbols) or '（空）'}\n"
        f"别名映射：{alias_txt}\n\n"
        f"{chain_prompt_block(chains or [])}\n\n"
        f"归档：{json.dumps(filed, ensure_ascii=False)}\n\n"
        f"原文：\n{text.strip()[:4000]}\n\n"
        "{\n"
        '  "impact_direction": "bullish|bearish|mixed|unclear",\n'
        '  "severity": "low|medium|high|critical",\n'
        '  "confidence": "low|medium|high",\n'
        '  "second_order": true,\n'
        '  "transmission": ["一阶：...", "二阶：..."],\n'
        '  "impacts": [{"ticker": "NVDA", "direction": "mixed", "thesis": "逻辑", "monitors": ["监测点"]}],\n'
        '  "monitors": ["总监测点"],\n'
        '  "open_questions": ["待验证问题"],\n'
        '  "chain_hits": [{"holding": "TSM", "role": "upstream|downstream|competitor", "node": "节点", "path": "如何传到持仓"}],\n'
        '  "scenarios": [{"id": "A", "fork": "这一问的名字", "parent": "", "label": "互斥结果", "confidence": 0.5, "knock_on": "这一支的传导", "tickers": ["NVDA"], "stance": {"TSM": "持有"}, "bullish": [{"name": "NVDA", "kind": "stock", "note": "为什么"}], "bearish": []}]\n'
        "}\n"
        "同一个问题的互斥结果必须在同一个 fork，confidence 相加为 1。后一步才看的问题，parent 填前一支的 id。\n"
        "没有分歧时 scenarios 为 []。chain_hits 没有命中时为 []。\n"
        "听证还没召开时，第一问是口径会不会变，不要把未经证实的人事或安全指控写成事实。\n"
        "财报还没公布时，第一问是业绩和下一季指引把需求读成哪一种。日历上的一致预期不是公司指引。"
    )


def ask_research(vault: Path, prompt: str) -> str:
    """推理和预测只问研究助手。归档模型不参与。"""
    import server

    return server.ask_desk(vault, prompt)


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
    model = os.environ.get("OPENROUTER_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")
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
        "chain_hits": [],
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


def _impact_sides(raw: Any, watchlist: dict[str, Any], symbols: set[str]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw or []:
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "stock").strip().lower()
        if kind not in {"stock", "sector"}:
            kind = "sector"
        name = str(item.get("name") or item.get("ticker") or "").strip()
        note = str(item.get("note") or "").strip()
        if kind == "stock":
            mapped = normalize_ticker(name, watchlist)
            if mapped not in symbols:
                continue
            name = mapped
        if not name:
            continue
        key = (kind, name)
        if key in seen:
            continue
        seen.add(key)
        rows.append({"name": name, "kind": kind, "note": note})
    return rows


def _yaml_scenarios(items: list[dict[str, Any]]) -> str:
    if not items:
        return "scenarios: []"
    lines = ["scenarios:"]
    for item in items:
        lines.append(f"  - id: {_yaml_scalar(item.get('id') or '')}")
        if item.get("fork"):
            lines.append(f"    fork: {_yaml_scalar(item.get('fork') or '')}")
        if item.get("parent"):
            lines.append(f"    parent: {_yaml_scalar(item.get('parent') or '')}")
        lines.append(f"    label: {_yaml_scalar(item.get('label') or '')}")
        confidence = item.get("confidence")
        lines.append(f"    confidence: {confidence if isinstance(confidence, (int, float)) else 0}")
        lines.append(f"    knock_on: {_yaml_scalar(item.get('knock_on') or '')}")
        tickers = item.get("tickers") or []
        if tickers:
            lines.append("    tickers:")
            for ticker in tickers:
                lines.append(f"      - {_yaml_scalar(ticker)}")
        else:
            lines.append("    tickers: []")
        stance = item.get("stance") if isinstance(item.get("stance"), dict) else {}
        if stance:
            lines.append("    stance:")
            for key, value in stance.items():
                lines.append(f"      {key}: {_yaml_scalar(value)}")
        _yaml_sides(lines, "bullish", item.get("bullish"))
        _yaml_sides(lines, "bearish", item.get("bearish"))
    return "\n".join(lines)


def _yaml_sides(lines: list[str], key: str, items: Any) -> None:
    rows = [item for item in (items or []) if isinstance(item, dict) and str(item.get("name") or "").strip()]
    if not rows:
        lines.append(f"    {key}: []")
        return
    lines.append(f"    {key}:")
    for item in rows:
        lines.append(f"      - name: {_yaml_scalar(item.get('name') or '')}")
        lines.append(f"        kind: {_yaml_scalar(item.get('kind') or 'stock')}")
        lines.append(f"        note: {_yaml_scalar(item.get('note') or '')}")


def _yaml_chain_hits(hits: list[dict[str, str]]) -> str:
    if not hits:
        return "chain_hits: []"
    lines = ["chain_hits:"]
    for hit in hits:
        lines.append(f"  - holding: {_yaml_scalar(hit['holding'])}")
        lines.append(f"    role: {_yaml_scalar(hit['role'])}")
        lines.append(f"    node: {_yaml_scalar(hit['node'])}")
        lines.append(f"    path: {_yaml_scalar(hit['path'])}")
    return "\n".join(lines)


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


EVENT_WINDOWS: dict[str, tuple[int, int | None]] = {
    # review_on 距事件日的天数，valid_until 的天数。None 表示不设硬性截止。
    "earnings": (7, 21),
    "product": (30, 90),
    "legal": (30, None),
    "mna": (21, 180),
    "policy": (30, None),
    "election": (14, None),
    "conflict": (14, None),
    "geopol": (21, None),
    "management": (14, 60),
    "other": (14, None),
}

DEFAULT_BASIS = {
    "earnings": "财报和指引的定价窗口。默认三周后关闭，或并入下一次财报。",
    "product": "产品发布后的订单与采纳窗口，默认看到约一个季度。",
    "legal": "诉讼和监管程序没有固定结束日，按月看下一个节点。",
    "mna": "从宣布到交割或破裂。默认半年内重估，原文有交割日时改用那一天。",
    "policy": "政策从信号到落地常常没有单日截止。按月看它是否生效或被替代。",
    "election": "选举看到下一个已知节点（投票、认证、就职或新一届就位）。节点写明了才填 valid_until。其后的立法另记一条。",
    "conflict": "战争没有自然截止日。不设 valid_until，两周复核一次。停火、扩大或制裁升级时改期、关闭，或另记一条。",
    "geopol": "制裁和地缘限制多数要持续跟踪。没有已知生效日或到期日就只设复核日。",
    "management": "人事变动默认看到下一次正式沟通。",
    "other": "未归类事件先给两周复核，不设硬性截止。",
}


def parse_iso(value: Any) -> str:
    text = str(value or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", text):
        return text
    return ""


def shift_iso(iso: str, days: int) -> str:
    return (datetime.strptime(iso, "%Y-%m-%d").date() + timedelta(days=days)).isoformat()


def apply_validity(
    raw: dict[str, Any],
    event_type: str,
    event_date: str,
    fill_default_until: bool = True,
) -> dict[str, str]:
    """模型给了合法日期就沿用；否则按事件种类填默认窗口。"""
    if event_type not in EVENT_WINDOWS:
        event_type = "other"
    review_days, valid_days = EVENT_WINDOWS[event_type]
    review_on = parse_iso(raw.get("review_on"))
    if not review_on or review_on < event_date:
        review_on = shift_iso(event_date, review_days)
    valid_until = parse_iso(raw.get("valid_until"))
    if not valid_until and valid_days is not None and fill_default_until:
        valid_until = shift_iso(event_date, valid_days)
    if valid_until and valid_until < event_date:
        valid_until = shift_iso(event_date, valid_days) if (valid_days is not None and fill_default_until) else ""
    if valid_until and review_on > valid_until:
        review_on = valid_until
    basis = re.sub(r"\s+", " ", str(raw.get("valid_basis") or "")).strip()
    if not basis:
        basis = DEFAULT_BASIS[event_type]
    return {"review_on": review_on, "valid_until": valid_until, "valid_basis": basis}


_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9,
    "oct": 10, "nov": 11, "dec": 12,
}


def _mentioned_days(text: str) -> list[date]:
    found: list[date] = []
    for match in re.finditer(r"(20\d{2})-(\d{2})-(\d{2})", text):
        try:
            found.append(date(int(match.group(1)), int(match.group(2)), int(match.group(3))))
        except ValueError:
            continue
    for match in re.finditer(r"([A-Za-z]+)\s+(\d{1,2}),\s*(20\d{2})", text):
        month = _MONTHS.get(match.group(1).casefold())
        if not month:
            continue
        try:
            found.append(date(int(match.group(3)), month, int(match.group(2))))
        except ValueError:
            continue
    return found


def _catalyst_date(date_s: str, blob: str, etype: str) -> str:
    """报道日被写成事件日、正文里又有一个明确的未来日子时，改到那个日子。"""
    if etype not in {"earnings", "policy", "election", "product"}:
        return date_s
    today = date.today()
    future = sorted({day for day in _mentioned_days(blob) if day > today})
    if not future:
        return date_s
    if len(future) > 1 and (future[-1] - future[0]).days > 3:
        return date_s
    try:
        current = date.fromisoformat(date_s)
    except ValueError:
        current = today
    if current > today:
        return date_s
    return future[0].isoformat()


def _collapse_split_forks(scenarios: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """模型把一个问题拆成多个 fork、每个 fork 只有一支时，收成同一问。"""
    roots = [item for item in scenarios if not item.get("parent")]
    if len(roots) < 2:
        return scenarios
    names = [item.get("fork") or "" for item in roots]
    if len(set(names)) != len(roots):
        return scenarios
    total = sum(float(item.get("confidence") or 0) for item in roots)
    if total < 0.9 or total > 1.1:
        return scenarios
    shared = names[0] or "结果尚未发生时的预测"
    scale = 1 / total
    scaled = [round(float(item.get("confidence") or 0) * scale, 2) for item in roots]
    scaled[0] = round(scaled[0] + (1 - sum(scaled)), 2)
    for item, confidence in zip(roots, scaled):
        item["fork"] = shared
        item["confidence"] = confidence
    return scenarios


def normalize_result(
    data: dict[str, Any],
    watchlist: dict[str, Any],
    model_name: str,
    event_date: str,
    chains: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    symbols = set(watch_symbols(watchlist))
    chain_holdings, chain_nodes, chain_hits = normalize_chain_hits(
        data.get("chain_hits"), chains or [], watchlist
    )
    raw_tickers = data.get("tickers") or []
    tickers: list[str] = []
    for t in raw_tickers:
        mapped = normalize_ticker(str(t), watchlist)
        if mapped in symbols and mapped not in tickers:
            tickers.append(mapped)
    for holding in chain_holdings:
        if holding in symbols and holding not in tickers:
            tickers.append(holding)
    tags = data.get("tags") or ["event"]
    if "event" not in tags:
        tags = ["event"] + list(tags)
    date_s = str(data.get("date") or event_date)
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_s):
        date_s = event_date
    etype = str(data.get("event_type") or "other").strip().lower()
    blob = " ".join([
        str(data.get("title") or ""),
        str(data.get("summary") or ""),
        " ".join(str(item) for item in (data.get("facts_verified") or [])),
        " ".join(str(item) for item in (data.get("facts_unverified") or [])),
    ])
    date_s = _catalyst_date(date_s, blob, etype if etype in EVENT_WINDOWS else "other")
    if etype not in EVENT_WINDOWS:
        etype = "other"
    scope = str(data.get("scope") or "").strip().lower()
    if scope not in {"market", "industry", "company"}:
        if etype in {"earnings", "product", "management", "mna"}:
            scope = "company"
        elif etype in {"conflict", "election"}:
            scope = "market"
        elif len(tickers) <= 1 and not chain_hits:
            scope = "company"
        else:
            scope = "industry"
    industries: list[str] = []
    for name in data.get("industries") or []:
        text = str(name).strip()
        if text and text not in industries:
            industries.append(text)
    scenarios: list[dict[str, Any]] = []
    for item in data.get("scenarios") or []:
        if not isinstance(item, dict) or not item.get("label"):
            continue
        try:
            confidence = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        confidence = min(1.0, max(0.0, confidence))
        branch_tickers = []
        for ticker in item.get("tickers") or []:
            mapped = normalize_ticker(str(ticker), watchlist)
            if mapped in symbols and mapped not in branch_tickers:
                branch_tickers.append(mapped)
        stance = {}
        raw_stance = item.get("stance") if isinstance(item.get("stance"), dict) else {}
        for key, value in raw_stance.items():
            mapped = normalize_ticker(str(key), watchlist)
            label = str(value or "").strip()
            if mapped in symbols and label in {"加仓", "减仓", "持有"}:
                stance[mapped] = label
        scenarios.append({
            "id": str(item.get("id") or chr(65 + len(scenarios))),
            "fork": str(item.get("fork") or "").strip(),
            "parent": str(item.get("parent") or "").strip(),
            "label": str(item.get("label")).strip(),
            "confidence": confidence,
            "knock_on": str(item.get("knock_on") or "").strip(),
            "tickers": branch_tickers,
            "stance": stance,
            "bullish": _impact_sides(item.get("bullish"), watchlist, symbols),
            "bearish": _impact_sides(item.get("bearish"), watchlist, symbols),
        })
    scenarios = _collapse_split_forks(scenarios)
    talks = bool(re.search(r"商讨|谈判|talks|尚未宣布", blob, re.I))
    pending = bool(data.get("pending")) or (etype == "mna" and talks and date_s <= today_iso())
    if date_s > today_iso():
        pending = False
    validity = apply_validity(data, etype, date_s)
    return {
        "type": "event",
        "title": str(data.get("title") or "未命名事件").strip(),
        "date": date_s,
        "pending": pending,
        "allDay": True,
        "tickers": tickers,
        "scope": scope,
        "industries": industries,
        "scenarios": scenarios,
        "event_type": etype,
        "status": str(data.get("status") or "open"),
        "severity": str(data.get("severity") or "medium"),
        "impact_direction": str(data.get("impact_direction") or "unclear"),
        "horizon": str(data.get("horizon") or "short"),
        "review_on": validity["review_on"],
        "valid_until": validity["valid_until"],
        "valid_basis": validity["valid_basis"],
        "second_order": bool(data.get("second_order") or False) or bool(chain_hits),
        "related_companies": [str(x) for x in (data.get("related_companies") or [])],
        "chains": chain_holdings,
        "chain_nodes": chain_nodes,
        "chain_hits": chain_hits,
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
        f"pending: {'true' if data.get('pending') else 'false'}",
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
    fm.append(f"scope: {data.get('scope') or 'company'}")
    if data.get("industries"):
        fm.append("industries:")
        fm.append(_yaml_list(data["industries"]))
    else:
        fm.append("industries: []")
    fm.append(f"review_on: {data['review_on']}")
    fm.append(f"valid_until: {data['valid_until']}" if data["valid_until"] else 'valid_until: ""')
    fm.append(f"valid_basis: {_yaml_scalar(data['valid_basis'])}")
    fm.append(f"validity_judgment: {data.get('validity_judgment') or 'default'}")
    fm.append(f"judged_by: {_yaml_scalar(data.get('judged_by') or '')}")
    fm.append(f"review_notes: {_yaml_scalar(data.get('review_notes') or '')}")
    fm.append(f"second_order: {_yaml_scalar(data['second_order'])}")
    if data["related_companies"]:
        fm.append("related_companies:")
        fm.append(_yaml_list(data["related_companies"]))
    else:
        fm.append("related_companies: []")
    fm.append("chains:" if data["chains"] else "chains: []")
    if data["chains"]:
        fm.append(_yaml_list(data["chains"]))
    fm.append("chain_nodes:" if data["chain_nodes"] else "chain_nodes: []")
    if data["chain_nodes"]:
        fm.append(_yaml_list(data["chain_nodes"]))
    fm.append(_yaml_chain_hits(data["chain_hits"]))
    fm.append(_yaml_scenarios(data.get("scenarios") or []))
    fm.append(f"source: {_yaml_scalar(data['source'])}")
    fm.append(f"source_name: {_yaml_scalar(data.get('source_name') or '')}")
    fm.append(f"source_tier: {data.get('source_tier') or ''}")
    if data.get("also_reported_by"):
        fm.append("also_reported_by:")
        fm.append(_yaml_list(data["also_reported_by"]))
    else:
        fm.append("also_reported_by: []")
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

    def cell(value: str) -> str:
        return value.replace("|", "／").replace("\n", " ")

    hit_rows = ["| 持仓 | 角色 | 节点 | 路径 |", "|------|------|------|------|"]
    for hit in data.get("chain_hits") or []:
        hit_rows.append(
            "| {holding} | {role} | {node} | {path} |".format(
                holding=cell(hit["holding"]),
                role=cell(SIDE_LABEL.get(hit["role"], hit["role"])),
                node=cell(hit["node"]),
                path=cell(hit["path"]),
            )
        )
    chain_section = "\n".join(hit_rows) if data.get("chain_hits") else "- （无）"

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
        "## 产业链传导",
        "",
        chain_section,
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


def _flagged_uncertain(raw: dict[str, Any]) -> bool:
    flag = raw.get("validity_uncertain")
    return flag is True or str(flag).strip().lower() in {"true", "yes", "1"}


def judgment_for(raw: dict[str, Any], event_type: str, agents: dict[str, Any]) -> str:
    """编辑模型没写出日期也没写出依据，且种类在配置的难判断列表里时，交给审核。"""
    supplied = bool(parse_iso(raw.get("valid_until"))) or bool(str(raw.get("valid_basis") or "").strip())
    if _flagged_uncertain(raw) or (event_type in uncertain_types_of(agents) and not supplied):
        return "pending"
    if supplied:
        return "editor"
    return "default"


def uncertain_types_of(agents: dict[str, Any]) -> set[str]:
    import agents as roles
    return roles.uncertain_types(agents)


def should_auto_judge(judgment: str, agents: dict[str, Any], no_judge: bool) -> bool:
    import agents as roles
    if no_judge:
        return False
    if (agents.get("validity") or {}).get("auto_judge") is False:
        return False
    mode = roles.review_mode(agents)
    if mode == "off":
        return False
    if mode == "always":
        return True
    return judgment == "pending"


def judge_messages(data: dict[str, Any], source_text: str) -> list[dict[str, str]]:
    system = (
        "你是这套研究笔记的审核。"
        "编辑模型已经写了初步判断。你负责审核，并在有效期难判断时给出窗口。"
        "不要改写事实，不要给买卖指令，不要编造原文里没有的日期。"
        "输出必须是合法 JSON。"
    )
    user = (
        f"事件类型：{data.get('event_type')}\n"
        f"事件日：{data.get('date')}\n"
        f"编辑给出的复核日：{data.get('review_on')}\n"
        f"编辑给出的截止日：{data.get('valid_until') or '（空）'}\n"
        f"编辑给出的依据：{data.get('valid_basis')}\n"
        f"标题：{data.get('title')}\n"
        f"摘要：{data.get('summary')}\n\n"
        f"原文：\n{source_text.strip()[:4000]}\n\n"
        "只返回一个 JSON 对象：\n"
        "{\n"
        '  "accept": true,\n'
        '  "review_notes": "一句审核意见",\n'
        '  "review_on": "YYYY-MM-DD",\n'
        '  "valid_until": "YYYY-MM-DD 或空字符串",\n'
        '  "valid_basis": "一句中文",\n'
        '  "validity_uncertain": false\n'
        "}\n"
        "原文没有投票日、停火日、生效日或下一次财报日时，valid_until 用空字符串，不要编一个。\n"
        "你也无法判断时，validity_uncertain 设为 true，accept 设为 false。\n"
        "战争没有停火或期限时保持 valid_until 为空，review_on 用大约两周。"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def apply_grok(data: dict[str, Any], parsed: dict[str, Any], model_name: str) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "review_on": parsed.get("review_on") or data.get("review_on"),
        "valid_basis": parsed.get("valid_basis") or data.get("valid_basis"),
    }
    if "valid_until" in parsed:
        raw["valid_until"] = parsed.get("valid_until")
    else:
        raw["valid_until"] = data.get("valid_until")
    window = apply_validity(raw, str(data.get("event_type") or "other"), str(data["date"]), fill_default_until=False)
    if "valid_until" not in parsed:
        window["valid_until"] = str(data.get("valid_until") or "")
    data["review_on"] = window["review_on"]
    data["valid_until"] = window["valid_until"]
    data["valid_basis"] = window["valid_basis"]
    unsure = _flagged_uncertain(parsed)
    accept = parsed.get("accept", True)
    data["validity_judgment"] = "needs_human" if (accept is False or unsure) else "grok"
    data["judged_by"] = model_name
    data["review_notes"] = re.sub(r"\s+", " ", str(parsed.get("review_notes") or "")).strip()
    return data


def run_editor_model(provider_flag: str | None, messages: list[dict[str, str]], agents: dict[str, Any]) -> tuple[str, str]:
    """编辑角色优先。--provider 或 LLM_PROVIDER=nim|openrouter 时改走原来的开关。"""
    import agents as roles
    explicit = (provider_flag or "").strip().lower()
    env_provider = (os.environ.get("LLM_PROVIDER") or "").strip().lower()
    if explicit:
        return run_model(choose_provider(explicit), messages)
    if env_provider in {"nim", "openrouter", "none"}:
        return run_model(env_provider, messages)
    try:
        if not roles.writes_allowed(agents, "editor", "Events"):
            raise roles.RoleError("editor 的 writes 不含 Events")
        return roles.complete(agents, "editor", messages, max_tokens=4000, timeout=120)
    except roles.MissingKey as e:
        print(f"编辑角色不可用（{e}），改走 NIM / OpenRouter。")
        return run_model("auto", messages)


def judge_data(data: dict[str, Any], source_text: str, agents: dict[str, Any]) -> dict[str, Any]:
    del agents
    try:
        raw = ask_research(vault_root(), "[有效期]\n" + judge_messages(data, source_text)[1]["content"])
        parsed = parse_model_json(raw)
    except (SystemExit, OSError, RuntimeError) as e:
        data["validity_judgment"] = "needs_human"
        data["review_notes"] = f"审核没有完成：{e}"
        print(data["review_notes"])
        return data
    return apply_grok(data, parsed, "grok")


def patch_frontmatter(text: str, updates: dict[str, Any]) -> str:
    if not text.startswith("---"):
        return text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return text
    lines = parts[1].splitlines()
    done: set[str] = set()
    new_lines: list[str] = []
    for line in lines:
        matched = re.match(r"^([A-Za-z0-9_]+):", line)
        if matched and matched.group(1) in updates:
            key = matched.group(1)
            new_lines.append(f"{key}: {_yaml_scalar(updates[key])}")
            done.add(key)
        else:
            new_lines.append(line)
    for key, value in updates.items():
        if key not in done:
            new_lines.append(f"{key}: {_yaml_scalar(value)}")
    body = parts[2]
    if not body.startswith("\n"):
        body = "\n" + body
    return "---\n" + "\n".join(new_lines).strip("\n") + "\n---" + body


def judge_pending(vault: Path) -> int:
    """把 pending / needs_human 的笔记交给审核角色。显式调用，不扫新闻。"""
    import agents as roles
    agents = roles.load_agents(vault)
    root = vault / "Events"
    if not root.is_dir():
        raise SystemExit(f"找不到事件目录：{root}")
    name = roles.coordinator_name(agents)
    found = 0
    for path in sorted(root.rglob("*.md")):
        original = path.read_text(encoding="utf-8")
        meta, body = split_frontmatter(original)
        if str(meta.get("type") or "") != "event":
            continue
        judgment = str(meta.get("validity_judgment") or "")
        if judgment not in {"pending", "needs_human"}:
            continue
        found += 1
        data = {
            "event_type": str(meta.get("event_type") or "other"),
            "date": parse_iso(meta.get("date")) or today_iso(),
            "review_on": parse_iso(meta.get("review_on")),
            "valid_until": parse_iso(meta.get("valid_until")),
            "valid_basis": str(meta.get("valid_basis") or ""),
            "title": str(meta.get("title") or path.stem),
            "summary": "",
        }
        data = judge_data(data, body, agents)
        updated = patch_frontmatter(original, {
            "review_on": data["review_on"],
            "valid_until": data.get("valid_until") or "",
            "valid_basis": data.get("valid_basis") or "",
            "validity_judgment": data["validity_judgment"],
            "judged_by": data.get("judged_by") or "",
            "review_notes": data.get("review_notes") or "",
        })
        path.write_text(updated, encoding="utf-8")
        print(f"已审核：{path} → {data['validity_judgment']}")
    if not found:
        print(f"没有等待 {name} 判断有效期的笔记。")
    return 0


def print_review(vault: Path, today: str | None = None) -> int:
    """列出待复核和已过有效期的事件。只读笔记，不调用模型，也不改状态。"""
    today_s = today or today_iso()
    root = vault / "Events"
    if not root.is_dir():
        raise SystemExit(f"找不到事件目录：{root}")
    due: list[tuple[str, str]] = []
    expired: list[tuple[str, str]] = []
    waiting: list[str] = []
    for path in sorted(root.rglob("*.md")):
        meta, _ = split_frontmatter(path.read_text(encoding="utf-8"))
        if str(meta.get("type") or "") != "event":
            continue
        if str(meta.get("status") or "open") == "closed":
            continue
        title = str(meta.get("title") or path.stem).strip()
        kind = str(meta.get("event_type") or "other")
        review_on = parse_iso(meta.get("review_on"))
        valid_until = parse_iso(meta.get("valid_until"))
        line = f"{review_on or '（无复核日）'}  {kind}  {title}  [{path}]"
        if review_on and review_on <= today_s:
            due.append((review_on, line))
        if valid_until and valid_until < today_s:
            expired.append((valid_until, f"{valid_until}  {kind}  {title}  [{path}]"))
        judgment = str(meta.get("validity_judgment") or "")
        if judgment in {"pending", "needs_human"}:
            waiting.append(f"{judgment}  {kind}  {title}  [{path}]")
    print("待判断有效期（编辑没定下来，或审核交给了人）")
    if waiting:
        for line in waiting:
            print(f"- {line}")
    else:
        print("- （无）")
    print(f"待复核（review_on 已到 {today_s}，状态未关闭）")
    if due:
        for _, line in sorted(due):
            print(f"- {line}")
    else:
        print("- （无）")
    print(f"已过有效期（valid_until 早于 {today_s}，状态未关闭）")
    if expired:
        for _, line in sorted(expired):
            print(f"- {line}")
    else:
        print("- （无）")
    print("处理方式：难判断的有效期运行 --judge 交给审核角色。复核日到了就往后推、改写依据，或把 status 改成 closed。")
    return 0


def main(argv: list[str] | None = None) -> int:
    _load_dotenv()
    parser = argparse.ArgumentParser(
        description="分析一条事件并写入 Obsidian 库（只在确有新文本时调用模型）。"
    )
    src = parser.add_mutually_exclusive_group(required=False)
    src.add_argument("--text", help="直接传入事件原文")
    src.add_argument("--file", dest="file_path", help="从文件读取事件原文（建议放在 00-Inbox/）")
    parser.add_argument("--review", action="store_true",
                        help="列出待判断有效期、待复核和已过有效期的事件，不调用模型")
    parser.add_argument("--judge", action="store_true",
                        help="把 pending / needs_human 的有效期交给审核角色")
    parser.add_argument("--no-judge", action="store_true",
                        help="这次分析不调用审核角色")
    parser.add_argument("--roles", action="store_true",
                        help="打印三个角色的提供方、模型和密钥是否已设置")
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

    if args.roles:
        import agents as roles
        print(roles.format_roles(roles.load_agents(vault_root())))
        return 0

    if args.review:
        return print_review(vault_root())

    if args.judge:
        return judge_pending(vault_root())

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
        raise SystemExit("事件原文是空的。分析用 --text 或 --file；查看有效期用 --review。")

    vault = vault_root()
    watchlist = load_watchlist(vault)
    chains = load_chains(vault)
    symbols = watch_symbols(watchlist)
    digest = content_hash(raw_text)
    log = load_processed(vault)
    hashes: dict[str, Any] = log.setdefault("hashes", {})
    if digest in hashes and not args.force:
        prev = hashes[digest]
        print(f"相同原文已处理过：{prev.get('path', '（无路径）')}。若要重跑，加 --force。")
        return 0

    import agents as roles
    agent_cfg = roles.load_agents(vault)
    provider = choose_provider(args.provider) if args.provider else ""
    if args.dry_run or provider == "none":
        result = stub_analysis(raw_text, symbols, event_date)
        model_name = "dry-run"
    else:
        messages = filing_messages(
            raw_text, symbols, watchlist.get("aliases") or {}, event_date
        )
        raw, _filed_by = run_editor_model(args.provider, messages, agent_cfg)
        try:
            result = parse_model_json(raw)
        except SystemExit:
            if args.provider or (os.environ.get("LLM_PROVIDER") or "").strip():
                raise
            print("归档没有写成合法 JSON，改由抓取角色再归档一次。")
            raw, _filed_by = roles.complete(agent_cfg, "fetcher", messages, max_tokens=4000, timeout=120)
            result = parse_model_json(raw)
        for key in DECISION_FIELDS:
            result.pop(key, None)
        try:
            decision = parse_model_json(ask_research(
                vault,
                decision_prompt(raw_text, symbols, watchlist.get("aliases") or {}, event_date, result, chains),
            ))
        except (SystemExit, OSError, RuntimeError) as exc:
            raise SystemExit(f"研究助手没有写成推理，笔记先不落盘：{exc}") from exc
        for key in DECISION_FIELDS:
            if key in decision:
                result[key] = decision[key]
        model_name = "grok"

    data = normalize_result(result, watchlist, model_name, event_date, chains)
    import sources as source_registry
    registry = source_registry.load_sources(vault)
    inbox_meta: dict[str, Any] = {}
    if raw_text.startswith("---"):
        maybe_meta, _body = split_frontmatter(raw_text)
        if str(maybe_meta.get("type") or "") == "inbox":
            inbox_meta = maybe_meta
    data = source_registry.apply_source_fields(data, inbox_meta, registry)
    if data.get("source") == "fed":
        data["scope"] = "market"
    data["validity_judgment"] = judgment_for(result, data["event_type"], agent_cfg)
    data["judged_by"] = ""
    data["review_notes"] = ""
    if provider != "none" and not args.dry_run and should_auto_judge(data["validity_judgment"], agent_cfg, args.no_judge):
        who = roles.coordinator_name(agent_cfg)
        print(f"有效期交给审核角色 {who}。")
        data = judge_data(data, raw_text, agent_cfg)

    spec = source_registry.source_by_id(registry, str(data.get("source") or ""))
    incoming = {
        "title": data["title"],
        "tickers": data["tickers"],
        "source": data.get("source") or "",
        "source_name": data.get("source_name") or "",
        "tier": data.get("source_tier") or "",
        "lane": (spec or {}).get("lane") or "",
        "url": data.get("source_url") or "",
        "when": datetime.strptime(data["date"], "%Y-%m-%d").date(),
    }
    skip = _expand(args.file_path) if args.file_path else None
    if not args.force:
        action, existing = source_registry.relate(vault, incoming, registry, skip=skip)
        if action != "new" and existing is not None:
            should_write = (not args.dry_run) or args.write
            if action in {"corroborate", "upgrade"} and should_write:
                source_registry.attach(existing, incoming, action)
                hashes[digest] = {"path": str(existing), "analyzed": data["analyzed"], "title": data["title"]}
                save_processed(vault, log)
            if action == "drop":
                print(f"同一事件已收录：{existing}")
            elif action == "upgrade":
                print(f"已改挂到原始来源：{existing}")
            else:
                print(f"已并入已有笔记：{existing}")
            return 0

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
