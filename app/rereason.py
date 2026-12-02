"""按已有情景重做推理，再让归档模型改文档表述。

研究判断只问 Grok。编辑或抓取只把传导句子写成笔记里的段落，不改概率。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import analyze_event as ae
import news_pull


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="minutes")


def _event_path(vault: Path, event_id: str) -> Path:
    rel = str(event_id or "").strip()
    root = (vault / "Events").resolve()
    path = (vault / rel).resolve()
    if path.suffix != ".md" or root not in path.parents or not path.is_file():
        raise ValueError("没有这条事件。")
    return path


def _split(text: str) -> tuple[str, str]:
    if not text.startswith("---"):
        raise ValueError("这篇笔记没有头信息。")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise ValueError("这篇笔记没有头信息。")
    return parts[1], parts[2]


def _later(body: str) -> str:
    chunks = []
    lines = body.splitlines()
    index = 0
    while index < len(lines):
        if lines[index].startswith("## 后续"):
            block = [lines[index][3:].strip()]
            index += 1
            while index < len(lines) and not lines[index].startswith("## "):
                block.append(lines[index])
                index += 1
            chunks.append("\n".join(block))
            continue
        index += 1
    return "\n".join(chunks).strip()


def _section(body: str, heading: str) -> str:
    marker = f"## {heading}"
    start = body.find(marker)
    if start < 0:
        return ""
    rest = body[start + len(marker):]
    nxt = rest.find("\n## ")
    chunk = rest if nxt < 0 else rest[:nxt]
    return chunk.strip()


def _replace_section(text: str, heading: str, body: str) -> str:
    marker = f"## {heading}"
    block = f"\n## {heading}\n\n{body.strip()}\n"
    start = text.find("\n" + marker)
    if start < 0:
        spot = text.find("\n## 监测点")
        if spot < 0:
            return text.rstrip() + "\n" + block
        return text[:spot] + "\n" + block + text[spot:]
    nxt = text.find("\n## ", start + len(marker) + 1)
    if nxt < 0:
        return text[:start] + block
    return text[:start] + block + text[nxt:]


def _tree(meta: dict) -> list[dict[str, Any]]:
    rows = []
    for item in meta.get("scenarios") or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        def sides(key: str) -> list[dict[str, str]]:
            found = []
            for side in item.get(key) or []:
                if not isinstance(side, dict) or not side.get("name"):
                    continue
                found.append({"name": str(side.get("name")), "note": str(side.get("note") or "")})
            return found
        rows.append({
            "id": str(item.get("id")),
            "fork": str(item.get("fork") or ""),
            "parent": str(item.get("parent") or ""),
            "label": str(item.get("label") or ""),
            "confidence": item.get("confidence"),
            "knock_on": str(item.get("knock_on") or ""),
            "tickers": [str(token) for token in (item.get("tickers") or [])],
            "stance": item.get("stance") if isinstance(item.get("stance"), dict) else {},
            "bullish": sides("bullish"),
            "bearish": sides("bearish"),
        })
    return rows


def _prompt(meta: dict, facts: str, developments: str) -> str:
    tree = json.dumps(_tree(meta), ensure_ascii=False)
    return (
        "[重新推理]\n"
        "这是一条已经写好的研究笔记。事件会往后发展。请按事实、后续和公布结果重新判断已有分支。\n"
        "不要新增情景，不要删除情景，不要新增代码，不要把观察名单外的公司写进持仓。\n"
        "同一问的 confidence 加总必须是 1。后续或公布结果改变了读法时，改这一问的概率。没有新材料就不要改数字，把这些 id 留在 confidences 外面。\n"
        "stance 只能改这一支里已经出现的代码，取值只限加仓、减仓、持有。\n"
        "bullish 和 bearish 只改已有名字的 note，不要加新名字。\n"
        "财报数字还没公布时，不要写成已经公布，也不要编造实际业绩。公布结果里写了的数字可以用来对上分支。\n"
        "这是预测概率，不是市场价格。只返回一个 JSON 对象，不要解说。\n"
        f"标题：{meta.get('title') or ''}\n"
        f"日期：{meta.get('date') or ''}\n"
        f"今天：{datetime.now().astimezone().date().isoformat()}\n"
        f"事实：\n{facts[:1600]}\n\n"
        f"进展：\n{developments[:1600] or '（还没有后续）'}\n\n"
        f"已有情景：{tree}\n\n"
        '{"confidences":{"情景id":0.5},"branch":"","branches":[{"id":"A","knock_on":"一句","stance":{"TSM":"持有"},'
        '"bullish":[{"name":"NVDA","note":"一句"}],"bearish":[]}],'
        '"transmission":["一阶：一句","二阶：一句"]}\n'
        "branch 只在已经有公布结果、并且对上某一支时填写那个 id，否则留空。\n"
        "knock_on、note、transmission 里不要用双引号。"
    )


def _notes(existing: dict, proposed: dict) -> None:
    knock = str(proposed.get("knock_on") or "").strip()
    if knock:
        existing["knock_on"] = re.sub(r"\s+", " ", knock)[:240]
    old_stance = existing.get("stance") if isinstance(existing.get("stance"), dict) else {}
    incoming = proposed.get("stance") if isinstance(proposed.get("stance"), dict) else {}
    for key in list(old_stance):
        label = str(incoming.get(key) or "").strip()
        if label in {"加仓", "减仓", "持有"}:
            old_stance[key] = label
    existing["stance"] = old_stance
    for side in ("bullish", "bearish"):
        by_name = {}
        for item in proposed.get(side) or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip().casefold()
            note = re.sub(r"\s+", " ", str(item.get("note") or "")).strip()
            if name and note:
                by_name[name] = note[:180]
        rows = existing.get(side) or []
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            note = by_name.get(str(row.get("name") or "").strip().casefold())
            if note:
                row["note"] = note


def _splice_scenarios(text: str, scenarios: list[dict]) -> str:
    import yaml
    dumped = yaml.safe_dump({"scenarios": scenarios}, allow_unicode=True, sort_keys=False)
    if not dumped.endswith("\n"):
        dumped += "\n"
    head, _rest = _split(text)
    updated = re.sub(
        r"(?ms)^scenarios:.*?(?=^[A-Za-z_][A-Za-z0-9_]*:)",
        dumped,
        head,
        count=1,
    )
    if updated == head:
        raise ValueError("笔记里没有情景可以替换。")
    return "---" + updated + "---" + text.split("---", 2)[2]


def _document(vault: Path, title: str, facts: str, transmission: list[str]) -> str:
    import agents
    lines = "\n".join(f"- {line}" for line in transmission) or "- （没有新的传导句子）"
    messages = [
        {
            "role": "system",
            "content": "你只改文档表述。不要新增公司，不要写概率，不要编造事实。只返回一个 JSON 对象。",
        },
        {
            "role": "user",
            "content": (
                "[文档]\n"
                f"标题：{title}\n"
                f"已核验事实：\n{facts[:1200]}\n\n"
                f"研究助手写好的传导：\n{lines}\n\n"
                '只返回 {"chain":"- 句子\\n- 句子"}。chain 是三四条传导，只转述上面给出的句子。'
            ),
        },
    ]
    cfg = agents.load_agents(vault)
    raw, _model = agents.complete(cfg, "editor", messages, max_tokens=1200, timeout=120)
    try:
        parsed = ae.parse_model_json(raw)
    except SystemExit as exc:
        raise RuntimeError(str(exc)[:200]) from exc
    chain = str(parsed.get("chain") or "").strip()
    if not chain:
        raise ValueError("归档没有写成传导段。")
    return chain


def rereason(vault: Path, event_id: str) -> dict[str, Any]:
    path = _event_path(vault, event_id)
    text = path.read_text(encoding="utf-8")
    from read_vault import is_hypothetical
    if is_hypothetical(text):
        raise ValueError("模板不重做推理。")
    meta = news_pull._front_meta(text)
    if not (meta.get("scenarios") or []):
        raise ValueError("这篇笔记还没有情景。")
    _head, body = _split(text)
    facts = _section(body, "事实") or _section(body, "摘要")
    developments = "\n".join(
        part for part in (_section(body, "公布结果"), _later(body)) if part
    )
    import server
    raw = server.ask_desk(vault, _prompt(meta, facts, developments))
    try:
        decision = ae.parse_model_json(raw)
    except SystemExit as exc:
        raise RuntimeError(str(exc)[:200]) from exc
    proposed = decision.get("confidences") if isinstance(decision.get("confidences"), dict) else {}
    branches = decision.get("branches") if isinstance(decision.get("branches"), list) else []
    by_id = {}
    for item in branches:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        by_id[str(item["id"])] = item
        if item.get("id") not in proposed and item.get("confidence") is not None:
            proposed[str(item["id"])] = item.get("confidence")
    for item in meta.get("scenarios") or []:
        if isinstance(item, dict) and item.get("id") in by_id:
            _notes(item, by_id[str(item["id"])])
    accepted = news_pull._accepted_confidences(meta, proposed)
    for item in meta.get("scenarios") or []:
        if isinstance(item, dict) and str(item.get("id")) in accepted:
            item["confidence"] = accepted[str(item["id"])]
    text = _splice_scenarios(text, list(meta.get("scenarios") or []))
    transmission = []
    for line in decision.get("transmission") or []:
        clean = re.sub(r"\s+", " ", str(line or "")).strip()
        if clean:
            transmission.append(clean[:160])
        if len(transmission) >= 6:
            break
    document = "editor"
    try:
        chain = _document(vault, str(meta.get("title") or ""), facts, transmission)
        text = _replace_section(text, "传导链", chain)
    except Exception as exc:
        document = f"文档没有写成：{str(exc)[:80]}"
    known_ids = {str(item.get("id")) for item in (meta.get("scenarios") or []) if isinstance(item, dict)}
    matched = str(decision.get("branch") or "").strip()
    if str(meta.get("results") or "") == "filed" and matched in known_ids:
        text = news_pull._set_meta(text, "results_branch", matched)
    stamp = _now()
    text = news_pull._set_meta(text, "reasoned_at", stamp)
    text = news_pull._set_meta(text, "model", "grok")
    from read_vault import development_hash
    text = news_pull._set_meta(text, "reasoned_from", development_hash(text))
    path.write_text(text, encoding="utf-8")
    try:
        server.RUNLOG.add("info", f"重新推理 · {meta.get('title') or path.name}")
    except Exception:
        pass
    return {"id": event_id, "reasoned_at": stamp, "document": document, "updated": len(accepted)}


def sync(vault: Path) -> int:
    """进展变了就重推。还没记过对齐标记的，按当前笔记记一笔，不调用模型。"""
    from read_vault import development_hash, is_hypothetical

    root = vault / "Events"
    if not root.is_dir():
        return 0
    updated = 0
    for path in sorted(root.rglob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if is_hypothetical(text):
            continue
        meta = news_pull._front_meta(text)
        if str(meta.get("type") or "") != "event" or str(meta.get("status") or "") == "closed":
            continue
        if str(meta.get("impact_phase") or "") in {"faded", "priced_in"}:
            continue
        if not meta.get("scenarios"):
            continue
        current = development_hash(text)
        stored = str(meta.get("reasoned_from") or "")
        if not stored:
            path.write_text(news_pull._set_meta(text, "reasoned_from", current), encoding="utf-8")
            continue
        if stored == current:
            continue
        rel = path.relative_to(vault).as_posix()
        try:
            rereason(vault, rel)
            updated += 1
        except Exception as exc:
            try:
                import server
                server.RUNLOG.add("warn", f"进展还没写进推理 · {meta.get('title') or path.name} · {str(exc)[:80]}")
            except Exception:
                pass
    return updated
