"""拉 CD 中文海克斯表，补齐本地缺失的海克斯（名字 + 稀有度 + 图标）。

用法：python scripts/sync_augments.py
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
DATA = HERE / "data"
UA = {"User-Agent": "Mozilla/5.0"}
CD = "https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/zh_cn/v1/cherry-augments.json"
RARITY = {"kSilver": "silver", "kGold": "gold", "kPrismatic": "prismatic"}


def main() -> int:
    raw = urllib.request.urlopen(urllib.request.Request(CD, headers=UA), timeout=60).read()
    cd = {str(a["id"]): a for a in json.loads(raw)}

    bundled_path = DATA / "bundled" / "augments.json"
    bundled = json.loads(bundled_path.read_text(encoding="utf-8"))
    static = json.loads((DATA / "static_bundled.json").read_text(encoding="utf-8")).get("augments", {})
    icons_dir = DATA / "augment_icons"
    icons_dir.mkdir(parents=True, exist_ok=True)
    have_icons = {p.stem for p in icons_dir.glob("*.png")}

    known = set(bundled) | set(static)
    added_names = added_icons = 0
    for aid, a in cd.items():
        name = (a.get("nameTRA") or "").strip()
        rarity = RARITY.get(a.get("rarity") or "", "")
        if aid not in known and name:
            bundled[aid] = {"name": name, "rarity": rarity}
            added_names += 1

        if aid not in have_icons:
            p = a.get("augmentLargeIconPath") or a.get("augmentSmallIconPath") or ""
            if p:
                rel = p.split("/lol-game-data/assets/", 1)[-1].lower()
                url = ("https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/"
                       "global/default/" + rel)
                try:
                    b = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read()
                    (icons_dir / f"{aid}.png").write_bytes(b)
                    added_icons += 1
                except Exception as e:
                    print(f"  图标下载失败 {aid}: {e}")
                time.sleep(0.02)

    bundled_path.write_text(json.dumps(bundled, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"新增海克斯名 {added_names} 个，新增图标 {added_icons} 个，"
          f"现有海克斯 {len(bundled)} 个，图标 {len(list(icons_dir.glob('*.png')))} 个")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
