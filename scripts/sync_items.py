"""从 CommunityDragon 补齐装备表（名字 + 图标）。

为什么需要：
  腾讯的 items 表只有 706 个，像「歌之权冠」(2530) 这种新装备不在里面，
  报告上就会显示成「?」+ #2530。
  CommunityDragon 的 zh_cn items.json 有 863 个，名字图标都全。

用法：
    python scripts/sync_items.py
"""
from __future__ import annotations

import base64
import json
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
DATA = HERE / "data"
UA = {"User-Agent": "Mozilla/5.0"}
CD = ("https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/"
      "global/zh_cn/v1/items.json")
CD_BASE = ("https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/"
           "global/default/")


def main() -> int:
    raw = urllib.request.urlopen(urllib.request.Request(CD, headers=UA), timeout=60).read()
    cd = {str(x["id"]): x for x in json.loads(raw)}
    print(f"CD zh_cn items: {len(cd)}")

    static_path = DATA / "static_bundled.json"
    static = json.loads(static_path.read_text(encoding="utf-8"))
    items = static.get("items") or {}
    extra_path = DATA / "item_names_extra.json"
    extra = json.loads(extra_path.read_text(encoding="utf-8")) if extra_path.is_file() else {}
    icons_path = DATA / "item_icons.json"
    icons_doc = json.loads(icons_path.read_text(encoding="utf-8"))
    icons = icons_doc["icons"]["item"]

    added_names = added_icons = 0

    # 1) 名字：static 里没有名字的，从 CD 补到 item_names_extra
    for iid, a in cd.items():
        name = (a.get("name") or "").strip()
        if not name:
            continue
        have = ((items.get(iid) or {}).get("name") or "").strip()
        if have or extra.get(iid):
            continue
        extra[iid] = name
        added_names += 1

    # 2) 图标：所有 CD 里有、我们本地没有的，下下来
    for iid, a in cd.items():
        if iid in icons:
            continue
        p = a.get("iconPath") or ""
        if not p:
            continue
        rel = p.split("/lol-game-data/assets/", 1)[-1].lower()
        url = CD_BASE + rel
        try:
            b = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read()
            icons[iid] = base64.b64encode(b).decode("ascii")
            added_icons += 1
        except Exception as e:
            print(f"  图标下载失败 {iid}: {e}")
        time.sleep(0.01)

    extra_path.write_text(json.dumps(extra, ensure_ascii=False, indent=1), encoding="utf-8")
    icons_path.write_text(json.dumps(icons_doc, ensure_ascii=False), encoding="utf-8")
    print(f"新增装备名 {added_names} 个，新增图标 {added_icons} 个")
    print(f"现在: item 图标 {len(icons)} 个（原 698），名字补充 {len(extra)} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
