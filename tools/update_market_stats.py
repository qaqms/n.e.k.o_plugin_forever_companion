"""Refresh the market ranking block in README.md from the public N.E.K.O. market API.

The market exposes a public, unauthenticated JSON API:

* ``GET /api/v1/plugins/<id>``                  -- one plugin (download_count, likes, zone, version)
* ``GET /api/v1/plugins?page=N&page_size=50``   -- paginated list of all plugins (no server-side sort)
* ``GET /api/v1/plugins/stats``                 -- site totals

Download / like counts are shown as live shields.io badges, so this script only maintains what
badges cannot compute: rankings. It rewrites the text between the README markers
``<!-- market-stats:start -->`` and ``<!-- market-stats:end -->`` and leaves the file untouched
when the rankings did not change (so a daily scheduled run does not create a commit every day).

Usage: ``python tools/update_market_stats.py [--plugin-id 53] [--readme README.md]``
Exit code 0 always on success; prints ``changed`` or ``unchanged``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import urllib.request
from pathlib import Path

API = "https://market.project-neko.cn/api/v1"
START = "<!-- market-stats:start -->"
END = "<!-- market-stats:end -->"
DATE_RE = re.compile(r"排名统计于 \d{4}-\d{2}-\d{2}")
ZONE_NAMES = {"function": "功能区", "companion": "陪伴区", "tool": "工具区"}


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "forever-companion-readme-stats"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def fetch_all_plugins() -> list[dict]:
    plugins: dict[int, dict] = {}
    page = 1
    while True:
        data = _get(f"{API}/plugins?page={page}&page_size=50")
        for item in data.get("items") or []:
            plugins[item["id"]] = item
        if not data.get("has_next") or not data.get("items"):
            break
        page += 1
        if page > 100:  # safety stop
            break
    return list(plugins.values())


def rank_of(items: list[dict], plugin_id: int, key: str) -> int:
    ordered = sorted(items, key=lambda x: x.get(key) or 0, reverse=True)
    return next(i for i, x in enumerate(ordered, 1) if x["id"] == plugin_id)


def build_block(plugin_id: int, today: str) -> str:
    plugins = fetch_all_plugins()
    me = next((p for p in plugins if p["id"] == plugin_id), None)
    if me is None:
        raise SystemExit(f"plugin {plugin_id} not found in market listing")
    zone = [p for p in plugins if p.get("zone_id") == me.get("zone_id")]
    zone_name = ZONE_NAMES.get(me.get("zone_slug", ""), me.get("zone_slug") or "本分区")

    def cell(n: int) -> str:
        return f"**第 {n} 名**"

    tags = " · ".join(me.get("tags") or [])
    lines = [
        START,
        "### 市场成绩",
        "",
        f"| 榜单 | 全站（{len(plugins)} 款插件） | {zone_name}（{len(zone)} 款插件） |",
        "|------|:------------------:|:-------------------:|",
        f"| 下载量 | {cell(rank_of(plugins, plugin_id, 'download_count'))} "
        f"| {cell(rank_of(zone, plugin_id, 'download_count'))} |",
        f"| 点赞数 | {cell(rank_of(plugins, plugin_id, 'likes'))} | {cell(rank_of(zone, plugin_id, 'likes'))} |",
        "",
        f"排名统计于 {today}，由 GitHub Actions 每日从插件市场公开接口自动刷新；顶部徽章为实时数据。",
    ]
    if tags:
        lines.append(f"标签：{tags}。")
    lines.append(END)
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plugin-id", type=int, default=53)
    parser.add_argument("--readme", type=Path, default=Path(__file__).resolve().parent.parent / "README.md")
    args = parser.parse_args()

    text = args.readme.read_text(encoding="utf-8")
    start, end = text.find(START), text.find(END)
    if start < 0 or end < start:
        print(f"markers {START} / {END} not found in {args.readme}", file=sys.stderr)
        return 1
    old = text[start : end + len(END)]

    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
    new = build_block(args.plugin_id, today)

    # Ignore the date when deciding whether anything changed.
    if DATE_RE.sub("", old) == DATE_RE.sub("", new):
        print("unchanged")
        return 0
    eol = "\r\n" if b"\r\n" in args.readme.read_bytes() else "\n"  # keep the checkout's line endings
    args.readme.write_text(text[:start] + new + text[end + len(END) :], encoding="utf-8", newline=eol)
    print("changed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
