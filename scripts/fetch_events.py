#!/usr/bin/env python3
"""新闻抓取角色：程序拉取订阅，关键词筛选，再决定一条材料进不进收件箱。

--pull 跑一轮。没有材料参数时只打印角色和信息源，不调用模型。
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

import agents
import analyze_event as ae
import sources


def fetcher_messages(text: str, symbols: list[str]) -> list[dict[str, str]]:
    system = (
        "你负责新闻抓取，只判断这条材料值不值得放进个人研究笔记的收件箱。"
        "不要写事件分析，不要判断有效期，不要给买卖指令。"
        "输出必须是合法 JSON。"
    )
    user = (
        f"观察列表：{', '.join(symbols) or '（空）'}\n\n"
        f"材料：\n{text.strip()[:6000]}\n\n"
        "只返回一个 JSON 对象：\n"
        "{\n"
        '  "keep": true,\n'
        '  "title": "简短中文标题",\n'
        '  "reason": "一句：为什么收或为什么不收",\n'
        '  "tickers": ["NVDA"]\n'
        "}\n"
        "和观察列表、持仓产业链都无关时 keep 为 false。tickers 只填观察列表里的代码。"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def inbox_path(vault: Path, title: str, day: str) -> Path:
    slug = re.sub(r"[^a-z0-9\-]+", "-", title.lower()).strip("-")
    if not slug:
        slug = "item"
    slug = slug[:48]
    folder = vault / "00-Inbox"
    folder.mkdir(parents=True, exist_ok=True)
    base = folder / f"{day}-{slug}.md"
    if not base.exists():
        return base
    for i in range(2, 20):
        alt = folder / f"{day}-{slug}-{i}.md"
        if not alt.exists():
            return alt
    raise SystemExit(f"收件箱同名文件过多：{base}")


def render_inbox(
    title: str,
    reason: str,
    tickers: list[str],
    source: str,
    model: str,
    day: str,
    spec: dict,
    url: str,
) -> str:
    lines = [
        "---",
        "type: inbox",
        f"captured: {day}",
        "captured_by: fetcher",
        f"title: {ae._yaml_scalar(title)}",
        "tickers:" if tickers else "tickers: []",
    ]
    if tickers:
        lines.append(ae._yaml_list(tickers))
    lines.append(f"reason: {ae._yaml_scalar(reason)}")
    lines.append(f"source: {spec.get('id')}")
    lines.append(f"source_name: {ae._yaml_scalar(spec.get('name') or spec.get('id'))}")
    lines.append(f"source_tier: {spec.get('tier') or ''}")
    lines.append(f"source_url: {ae._yaml_scalar(url)}")
    lines.append("also_reported_by: []")
    lines.append(f"model: {ae._yaml_scalar(model)}")
    lines.append("---")
    lines.append("")
    lines.append(f"# {title}")
    lines.append("")
    lines.append(reason)
    lines.append("")
    lines.append("## 原文")
    lines.append("")
    lines.append(source.strip())
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ae._load_dotenv()
    parser = argparse.ArgumentParser(description="用抓取角色把一条材料放进 Obsidian 收件箱。")
    src = parser.add_mutually_exclusive_group(required=False)
    src.add_argument("--text", help="直接传入材料")
    src.add_argument("--file", dest="file_path", help="从文件读取材料")
    parser.add_argument("--dry-run", action="store_true", help="不调用模型，假定收下并打印")
    parser.add_argument("--write", action="store_true", help="与 --dry-run 一起用时仍写入收件箱")
    parser.add_argument("--stdout", action="store_true", help="打印将要写入的 Markdown")
    parser.add_argument("--source", help="sources.yaml 里的来源 id，例如 edgar、bbc")
    parser.add_argument("--url", help="原文链接，用来核对域名并去重")
    parser.add_argument("--sources", action="store_true", help="打印常备信息源名单")
    parser.add_argument("--pull", action="store_true", help="拉一轮订阅，关键词筛选后请抓取角色决定是否收下")
    parser.add_argument("--pull-dry", action="store_true", help="只拉订阅并按关键词筛选，不调用模型、不写入")
    args = parser.parse_args(argv)

    if args.pull or args.pull_dry:
        import news_pull
        news_pull.run(ae.vault_root(), dry=args.pull_dry)
        return 0

    vault = ae.vault_root()
    cfg = agents.load_agents(vault)
    registry = sources.load_sources(vault)
    if args.sources or (not args.text and not args.file_path):
        print(agents.format_roles(cfg))
        print(sources.format_sources(registry, vault))
        print("订阅默认每小时拉一次。手动跑一轮：python3 fetch_events.py --pull")
        if args.sources or (not args.text and not args.file_path):
            return 0

    if not agents.writes_allowed(cfg, "fetcher", "00-Inbox"):
        raise SystemExit("fetcher 的 writes 不含 00-Inbox，已按配置拒绝写入。")

    if args.file_path:
        fp = ae._expand(args.file_path)
        if not fp.is_file():
            raise SystemExit(f"找不到文件：{fp}")
        source = fp.read_text(encoding="utf-8")
    else:
        source = args.text or ""
    if not source.strip():
        raise SystemExit("材料是空的。")

    try:
        spec = sources.resolve_source(registry, args.source or "", args.url or "", vault)
    except sources.SourceError as e:
        raise SystemExit(str(e)) from e

    day = date.today()
    early, early_path = sources.relate(vault, {
        "title": "",
        "tickers": [],
        "source": spec.get("id"),
        "tier": spec.get("tier"),
        "lane": spec.get("lane"),
        "url": args.url or "",
        "when": day,
    }, registry)
    if early == "drop" and early_path is not None and (args.url or "").strip():
        print(f"同一链接已收录：{early_path}")
        return 0

    watchlist = ae.load_watchlist(vault)
    symbols = ae.watch_symbols(watchlist)
    day_s = day.isoformat()
    if args.dry_run:
        parsed = {"keep": True, "title": "（待抓取判断）", "reason": "dry-run，未调用抓取模型。", "tickers": []}
        model = "dry-run"
    else:
        raw, model = agents.complete(cfg, "fetcher", fetcher_messages(source, symbols), max_tokens=600)
        parsed = ae.parse_model_json(raw)

    keep = parsed.get("keep")
    if keep is False or str(keep).strip().lower() in {"false", "no", "0"}:
        print(f"不收入收件箱：{parsed.get('reason') or '抓取角色判定与观察列表无关。'}")
        return 0

    title = str(parsed.get("title") or "未命名材料").strip()
    reason = str(parsed.get("reason") or "").strip()
    allowed = set(symbols)
    tickers: list[str] = []
    for item in parsed.get("tickers") or []:
        mapped = ae.normalize_ticker(str(item), watchlist)
        if mapped in allowed and mapped not in tickers:
            tickers.append(mapped)

    action, existing = sources.relate(vault, {
        "title": title,
        "tickers": tickers,
        "source": spec.get("id"),
        "source_name": spec.get("name") or spec.get("id"),
        "tier": spec.get("tier"),
        "lane": spec.get("lane"),
        "url": args.url or "",
        "when": day,
    }, registry)
    if action in {"drop", "corroborate", "upgrade"} and existing is not None:
        if action == "drop":
            print(f"同一事件已收录：{existing}")
            return 0
        if (not args.dry_run) or args.write:
            sources.attach(existing, {
                "source": spec.get("id"),
                "source_name": spec.get("name") or spec.get("id"),
                "tier": spec.get("tier") or "",
                "url": args.url or "",
            }, action)
        verb = "已改挂到原始来源" if action == "upgrade" else "已并入已有笔记"
        print(f"{verb}：{existing}")
        return 0

    markdown = render_inbox(title, reason, tickers, source, model, day_s, spec, args.url or "")
    should_write = (not args.dry_run) or args.write
    if should_write:
        if not vault.exists():
            raise SystemExit(f"找不到库目录：{vault}")
        path = inbox_path(vault, title, day_s)
        path.write_text(markdown, encoding="utf-8")
        print(f"已写入收件箱：{path}")
        print("下一步由编辑角色写成事件笔记：")
        print(f"python3 analyze_event.py --file {path}")
    else:
        print("dry-run 未写入（若要占位落盘，加上 --write）。")
    if args.stdout or not should_write:
        print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
