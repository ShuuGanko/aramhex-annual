"""把一年 984 局摊成一本图片报告（不做视频）。

页面按官网 demo 的页型组织，只保留「有真实数据支撑」的部分：
    01 封面            11 什么时候最能赢
    02 故事的开始       12 最上头的月份
    03 把这些局摊开     13 最疯狂的一天
    04 本命英雄         14 最长连胜 / 连败
    05 英雄池           15 棱彩时刻
    06 拿到它们就是稳   16 个人纪录
    07 这几位有点难     17 高光时刻
    08 这一年拿过的海克斯 18 你最爱出的装备
    09 拿到就赢的海克斯  19 最后一页
    10 你的作息

用法：
    python pages.py                # 出整本 out/report/
    python pages.py --days 365     # 一年（默认）
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

import gen
import lcu_report as R
from branding import BRAND, CREDIT, CREDIT_IN_IMAGES, CREDIT_SIZE_IN_IMAGE

HERE = Path(__file__).resolve().parent
W, H = 1284, 2436
M = 72

INK, INK_SOFT, MUTED, MUTED_L = gen.INK, gen.INK_SOFT, gen.MUTED, gen.MUTED_LIGHT
BLUE, LINE = gen.BLUE, gen.LINE
RARITY_CN = {"silver": "白银", "gold": "黄金", "prismatic": "棱彩"}
RARITY_COLOR = {"silver": (176, 186, 203), "gold": (214, 168, 74), "prismatic": (150, 116, 226)}
# 两列布局的分界（左右各占半屏）
COL_R = 660


# ---------------------------------------------------------------- 版面骨架

class Page:
    """一页：背景、页码、栏目名、标题、页脚。"""

    def __init__(self, n: int, total: int, section: str, data: gen.AramData, fonts: gen.Fonts,
                 scale: float = 1.0):
        self.n, self.total = n, total
        self.data, self.F, self.scale = data, fonts, scale
        self.img = gen.vgradient((round(W * scale), round(H * scale)), gen.BG_TOP, gen.BG_BOTTOM).convert("RGBA")
        self.d = ImageDraw.Draw(self.img)
        self.draw_text((M, 74), f"{n:02d} / {total:02d}", 27, 500, MUTED_L)
        if section:
            self.draw_text((M, 300), section, 30, 700, BLUE, tracking=0.6)
        self._decor()

    def _decor(self):
        """右下淡蓝圆环，填一下下半页的空白；画在内容之前，不挡字。"""
        layer = Image.new("RGBA", self.img.size, (0, 0, 0, 0))
        dd = ImageDraw.Draw(layer)
        dd.ellipse([self.s(W - 620), self.s(1760), self.s(W + 340), self.s(2840)], fill=(237, 243, 253))
        dd.ellipse([self.s(W - 556), self.s(1824), self.s(W + 276), self.s(2776)], fill=(245, 249, 255))
        self.img.alpha_composite(layer)

    # -- 单位换算
    def s(self, v: float) -> float:
        return v * self.scale

    def draw_text(self, xy, text, size, weight=400, fill=INK, anchor="ls", tracking=0.0):
        gen.text(self.d, (self.s(xy[0]), self.s(xy[1])), text, self.F.get(size, weight), fill,
                 anchor=anchor, tracking=self.s(tracking))

    def title(self, runs, y: float = 386, size: float = 82) -> float:
        """标题：runs 里可以混色，例如 [("这一年你拿了 ", INK), ("5,120", BLUE), (" 次海克斯", INK)]。"""
        x = self.s(M)
        for text, color in runs:
            f = self.F.get(size, 900)
            gen.text(self.d, (x, self.s(y)), text, f, color, anchor="ls")
            x += gen.tlen(self.d, text, f)
        return y + size

    def rule(self, y: float, color=LINE, width: float = 1.4):
        self.d.rectangle([self.s(M), self.s(y), self.s(W - M), self.s(y + width)], fill=color)

    def footer(self, span: str, mode: str = "海克斯大乱斗"):
        fy = H - 92
        self.draw_text((M, fy), BRAND, 30, 900, INK, tracking=5)
        bx = self.s(M) + gen.tlen(self.d, BRAND, self.F.get(30, 900)) + self.s(5) * (len(BRAND) - 1)
        gen.text(self.d, (bx + self.s(28), self.s(fy)), f"{span} · {mode}",
                 self.F.get(26, 500), MUTED)
        if CREDIT and CREDIT_IN_IMAGES:
            # 右端淡色小字，和左边那串同色阶，不当广告看
            self.draw_text((W - M, fy), CREDIT, CREDIT_SIZE_IN_IMAGE, 500, MUTED_L, anchor="rs")

    # -- 组件

    def big_stat(self, x, y, value, unit, label, sub="", color=BLUE, vsize=104, width=360):
        self.draw_text((x, y), value, vsize, 900, color)
        vw = gen.tlen(self.d, value, self.F.get(vsize, 900))
        if unit:
            gen.text(self.d, (self.s(x) + vw + self.s(10), self.s(y)), unit, self.F.get(34, 700), color)
        self.draw_text((x, y + 58), label, 28, 500, MUTED)
        if sub:
            self.draw_text((x, y + 106), sub, 27, 500, MUTED_L)

    def grid(self, cells, top, cols=3, row_h=300, gap=0, value_size=92):
        """cells: [(value, unit, label, sub, color)]"""
        col_w = (W - 2 * M) / cols
        for i, (value, unit, label, sub, color) in enumerate(cells):
            cx = M + col_w * (i % cols)
            cy = top + row_h * (i // cols)
            self.big_stat(cx, cy, value, unit, label, sub, color, value_size)
            if i % cols:
                self.d.rectangle([self.s(cx - 24), self.s(cy - 40), self.s(cx - 22), self.s(cy + 120)], fill=LINE)

    def bars(self, items, top, max_value=None, row_h=96, label_w=250, bar_w=620, color=BLUE):
        """items: [(label, value, note)]"""
        mx = max_value or max((v for _, v, _ in items), default=1) or 1
        for i, (label, value, note) in enumerate(items):
            y = top + i * row_h
            self.draw_text((M, y + 40), label, 32, 700, INK)
            w = bar_w * (value / mx)
            self.d.rounded_rectangle([self.s(M + label_w), self.s(y + 14), self.s(M + label_w + bar_w), self.s(y + 46)],
                                     self.s(16), fill=(233, 239, 250))
            if w > 2:
                self.d.rounded_rectangle([self.s(M + label_w), self.s(y + 14), self.s(M + label_w + w), self.s(y + 46)],
                                         self.s(16), fill=color)
            self.draw_text((M + label_w + bar_w + 28, y + 41), note or f"{value:,}", 27, 700, INK_SOFT)

    def icon(self, kind, key, xy, size, ring=None):
        try:
            if kind == "hero":
                art = self.data.hero_icon(key)
                pic = gen.rounded_square(art, size, round(size * 0.27)) if art else \
                    gen.placeholder(size, self.data.hero_meta(key).get("name", "?"), self.F.get(size * 0.4, 700), round(size * 0.27))
            elif kind == "item":
                art = self.data.item_icon(key)
                pic = gen.rounded_square(art, size, round(size * 0.2)) if art else \
                    gen.placeholder(size, self.data.item_meta(key).get("name", "?"), self.F.get(size * 0.4, 700), round(size * 0.2))
            else:
                art = self.data.augment_icon(key)
                pic = gen.circled(art, size, ring=ring or (198, 160, 82), ring_w=max(2, round(size * 0.045))) if art else \
                    gen.placeholder(size, self.data.augment_meta(key).get("name", "?"), self.F.get(size * 0.4, 700))
            self.img.alpha_composite(pic, (round(self.s(xy[0])), round(self.s(xy[1]))))
        except Exception:
            pass

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.img.convert("RGB").save(path, quality=94)
        return path


# ---------------------------------------------------------------- 统计

class Report:
    def __init__(self, agg: dict, who: dict, data: gen.AramData):
        self.agg, self.who, self.data = agg, who, data
        rows = agg["rows"]
        self.rows = rows
        self.by_hour = Counter(r["at"].hour for r in rows)
        self.by_day = Counter(r["at"].date() for r in rows)
        self.by_month = Counter((r["at"].year, r["at"].month) for r in rows)
        self.by_weekday = defaultdict(list)
        for r in rows:
            self.by_weekday[r["at"].weekday()].append(r)
        self.heroes = defaultdict(list)
        for r in rows:
            self.heroes[r["champion"]].append(r)
        self.augments = defaultdict(list)
        for r in rows:
            for a in r["augments"]:
                self.augments[str(a)].append(r)
        # 只统计前 6 格（第 7 格是饰品位的赘罗小吃）
        self.items = Counter(str(i) for r in rows for i in set(r["items"][:6]) if i)
        self.rarity = Counter()
        for a in self.augments:
            rar = (data.augments.get(a) or {}).get("rarity")
            self.rarity[rar] += len(self.augments[a])
        self.span = self._span()
        self.mates = agg.get("mates") or []
        self.baseline = agg.get("baseline") or {}
        self.main_hero = agg.get("main_hero")

    def _span(self) -> str:
        days = sorted(r["at"] for r in self.rows)
        if not days:
            return ""
        # 写清「近 N 局」：数据源只给最近 1000 局，跨度不是「全年」
        return f"近 {len(self.rows)} 局 · {days[0]:%Y.%m} – {days[-1]:%Y.%m}"

    # 每局平均时长
    @property
    def avg_min(self) -> float:
        return sum(r["duration"] for r in self.rows) / max(1, len(self.rows)) / 60

    def hero_name(self, hid) -> str:
        return self.data.hero_meta(hid).get("name") or f"#{hid}"

    # ---- 趣味统计 ----
    def flash_split(self) -> tuple[int, int]:
        """F 键闪现 / D 键闪现的局数（召唤师技能 4 = 闪现）。

        ⚠ 注意映射：spell1Id 是 **D 键**（左边），spell2Id 是 **F 键**（右边）。
        Riot Match-V5 里 summoner1Id = D、summoner2Id = F，旧的 spell1Id/spell2Id 同样。
        之前弄反了，把 F 闪的人统计到 D 闪去了。
        """
        f = d = 0
        for r in self.rows:
            s1, s2 = r.get("spells") or (None, None)
            if s2 == 4:          # spell2Id = F 键
                f += 1
            elif s1 == 4:        # spell1Id = D 键
                d += 1
        return f, d

    def snowball_games(self) -> int:
        """带雪球（标记，技能 32）的局数。"""
        return sum(1 for r in self.rows if 32 in (r.get("spells") or ()))

    def snowball_split(self):
        """返回 (带雪球局数, 其胜率, 不带雪球局数, 其胜率)。"""
        on = [r for r in self.rows if 32 in (r.get("spells") or ())]
        off = [r for r in self.rows if 32 not in (r.get("spells") or ())]

        def wr(rs):
            return (sum(r["win"] for r in rs) / len(rs)) if rs else None

        return len(on), wr(on), len(off), wr(off)

    def spell_name(self, sid) -> str:
        return ((self.data.static.get("spells") or {}).get(str(sid)) or {}).get("name") or f"#{sid}"

    def max_augments(self) -> int:
        return max((len(r["augments"]) for r in self.rows), default=0)

    def augment_count_dist(self) -> list[tuple[int, int]]:
        """每局拿到几个海克斯 → 局数。"""
        c = Counter(len(r["augments"]) for r in self.rows)
        return sorted(c.items())

    def rarity_stats(self) -> list[tuple[str, int, float]]:
        """[(稀有度, 次数, 胜率)]，按次数从多到少。"""
        cnt: Counter = Counter()
        win = defaultdict(lambda: [0, 0])
        for r in self.rows:
            for a in r["augments"]:
                rar = (self.data.augments.get(str(a)) or {}).get("rarity") or "unknown"
                cnt[rar] += 1
                win[rar][0] += int(r["win"])
                win[rar][1] += 1
        out = [(k, v, win[k][0] / max(1, win[k][1])) for k, v in cnt.items() if k in RARITY_CN]
        out.sort(key=lambda t: -t[1])
        return out

    def item_count_dist(self) -> list[tuple[int, int]]:
        """每局前 6 个槽位里有几件装备（item6 是饰品位，不算）。"""
        c = Counter(len([i for i in r["items"][:6] if i]) for r in self.rows)
        return sorted(c.items())

    def boot_choice(self) -> tuple[int, int]:
        """六格满满时：留鞋 / 卖鞋换第六件。"""
        keep = sell = 0
        for r in self.rows:
            gear = [i for i in r["items"][:6] if i]
            if len(gear) < 6:
                continue
            if any("靴" in str(self.data.item_meta(i).get("name") or "") for i in gear):
                keep += 1
            else:
                sell += 1
        return keep, sell

    def item_combos(self, limit: int = 3) -> list[tuple[list[int], int]]:
        """前三件成装的组合，取出现最多的。"""
        c: Counter = Counter()
        for r in self.rows:
            core = tuple(sorted([i for i in r["items"][:6] if i]))
            if len(core) >= 3:
                c[core[:3]] += 1
        return [([*k], v) for k, v in c.most_common(limit) if v >= 2]

    def boots(self, limit: int = 3) -> list[tuple[int, int]]:
        """鞋子（名字里带“靴”）。"""
        c: Counter = Counter()
        for r in self.rows:
            for i in r["items"]:
                if not i:
                    continue
                name = str(self.data.item_meta(i).get("name") or "")
                if "靴" in name:
                    c[i] += 1
                    break
        return c.most_common(limit)

    # ---- 总量页扩展 ----
    def duration_dist(self) -> list[tuple[str, int]]:
        """每局时长分段。"""
        buckets = [("<15分", 0, 15), ("15-20分", 15, 20), ("20-25分", 20, 25), ("25分+", 25, 999)]
        out = []
        for label, lo, hi in buckets:
            c = sum(1 for r in self.rows if lo * 60 <= r["duration"] < hi * 60)
            if c:
                out.append((label, c))
        return out

    def worst_streak(self) -> int:
        worst = cur = 0
        for r in self.rows:
            cur = cur + 1 if not r["win"] else 0
            worst = max(worst, cur)
        return worst

    def totals(self) -> dict:
        return {
            "damage": sum(r["damage"] for r in self.rows),
            "taken": sum(r["taken"] for r in self.rows),
            "heal": sum(r["heal"] for r in self.rows),
            "kills": sum(r["kills"] for r in self.rows),
            "deaths": sum(r["deaths"] for r in self.rows),
            "assists": sum(r["assists"] for r in self.rows),
            "double": sum(r.get("double") or 0 for r in self.rows),
            "triple": sum(r.get("triple") or 0 for r in self.rows),
        }

    # ---- 英雄池扩展 ----
    def role_dist(self) -> list[tuple[str, int, float]]:
        """按英雄主定位分组：[(中文定位, 局数, 胜率)]。"""
        ROLE_CN = {"fighter": "战士", "mage": "法师", "assassin": "刺客",
                   "tank": "坦克", "marksman": "射手", "support": "辅助"}
        groups: dict[str, list] = defaultdict(list)
        for hid, rs in self.heroes.items():
            roles = (self.data.hero_meta(hid).get("roles") or [])
            key = ROLE_CN.get(roles[0] if roles else "", "其他")
            groups[key] += rs
        out = [(k, len(v), sum(r["win"] for r in v) / len(v)) for k, v in groups.items()]
        out.sort(key=lambda t: -t[1])
        return out

    def pool_depth(self) -> list[tuple[str, int, float]]:
        """[(“只玩过 1 局”, 英雄数, 总占比)] 这样的分档。"""
        buckets = [("1 局", 1, 1), ("2–4 局", 2, 4), ("5–9 局", 5, 9), ("10 局以上", 10, 9999)]
        out = []
        for label, lo, hi in buckets:
            hs = [h for h, rs in self.heroes.items() if lo <= len(rs) <= hi]
            if hs:
                games = sum(len(self.heroes[h]) for h in hs)
                out.append((label, len(hs), games / max(1, len(self.rows))))
        return out

    # ---- 本命页扩展 ----
    def hero_detail(self, hid: str) -> dict:
        rs = self.heroes[hid]
        d: dict = {"games": len(rs), "win": sum(r["win"] for r in rs) / max(1, len(rs))}
        d["kda"] = (sum(r["kills"] + r["assists"] for r in rs) / max(1, sum(r["deaths"] for r in rs)))
        # 「打得最好」= KDA 最高的一局（赢的局优先）。
        # 以前按 kills+assists 总和选，会选到杀得多但送了 15 个的那种局。
        pool = [r for r in rs if r["win"]] or rs
        best = max(pool, key=lambda r: ((r["kills"] + r["assists"]) / max(1, r["deaths"]), r["damage"]))
        d["best"] = best
        d["best_kda"] = (best["kills"] + best["assists"]) / max(1, best["deaths"])
        d["items"] = Counter(i for r in rs for i in set(r["items"][:6]) if i).most_common(3)
        d["augments"] = Counter(a for r in rs for a in r["augments"]).most_common(3)
        d["first"] = rs[0]["at"]
        return d

    def odd_mates(self, limit: int = 3) -> list[dict]:
        """队友里最逆天的几个：统计“同一种奇葩”出现了多少次，取最多的。"""
        groups: dict[tuple, dict] = {}
        for m in self.mates:
            key = (m["kind"], m["hero"], m["dtype"])
            g = groups.setdefault(key, {"kind": m["kind"], "hero": m["hero"], "dtype": m["dtype"],
                                        "base": m["base"], "count": 0, "wins": 0})
            g["count"] += 1
            g["wins"] += int(m["win"])
        out = sorted(groups.values(), key=lambda g: -g["count"])
        return out[:limit]

    def snax_count(self) -> int:
        """魄罗零食出现了多少次（饰品位 item6，海斗专属）。

        ⚠ 不能从 self.items 里取：那个只统计前 6 格装备（v1.0.9 为了不把饰品位
        当装备算），魄罗零食就在第 7 格，从那里取永远是 0。
        """
        n = 0
        for r in self.rows:
            its = r.get("items") or []
            if len(its) > 6 and its[6]:
                name = str(self.data.item_meta(its[6]).get("name") or "")
                if "魄罗" in name:        # 2052 和 220013 都叫「魄罗小吃」
                    n += 1
        return n

    def naked_mates(self) -> int:
        return sum(1 for m in self.mates if m["kind"] == "naked")

    # ---- 高光 / 纪录 ----
    def records(self) -> list[tuple[str, str, str, str]]:
        """[(项目, 数值, 说明, 英雄ID)]，单局极值。"""
        rows = self.rows
        if not rows:
            return []
        def best(key):
            return max(rows, key=lambda r: r.get(key) or 0)
        dmg = best("damage")
        taken = best("taken")
        heal = best("heal")
        kills = best("kills")
        assists = best("assists")
        out = [
            ("单局最高伤害", f"{dmg['damage']/10000:.1f} 万", f"{self.hero_name(dmg['champion'])} · {dmg['at']:%m-%d}", dmg["champion"]),
            ("单局最高承伤", f"{taken['taken']/10000:.1f} 万", f"{self.hero_name(taken['champion'])} · {taken['at']:%m-%d}", taken["champion"]),
            ("单局最高治疗", f"{heal['heal']/10000:.1f} 万", f"{self.hero_name(heal['champion'])} · {heal['at']:%m-%d}", heal["champion"]),
            ("单局最多击杀", f"{kills['kills']}", f"{self.hero_name(kills['champion'])} · {kills['at']:%m-%d}", kills["champion"]),
            ("单局最多助攻", f"{assists['assists']}", f"{self.hero_name(assists['champion'])} · {assists['at']:%m-%d}", assists["champion"]),
        ]
        kda_best = max(rows, key=lambda r: (r["kills"] + r["assists"]) / max(1, r["deaths"]))
        kda = (kda_best["kills"] + kda_best["assists"]) / max(1, kda_best["deaths"])
        out.append(("单局最高 KDA", f"{kda:.1f}",
                    f"{self.hero_name(kda_best['champion'])} · {kda_best['at']:%m-%d}", kda_best["champion"]))

        # ---- 更有意思的那些「时刻」 ----
        def note(r):
            return f"{self.hero_name(r['champion'])} · {r['at']:%m-%d}"

        # 一局打了全场多少伤害（“一打九”）
        if any(r.get("share") for r in rows):
            sr = max(rows, key=lambda r: r.get("share") or 0)
            out.append(("单局最高伤害占比", f"{sr['share']*100:.1f}%", note(sr), sr["champion"]))
        fr = min(rows, key=lambda r: r.get("duration") or 1e9)
        if fr.get("duration"):
            out.append(("最快的一局", f"{fr['duration']//60} 分 {fr['duration']%60} 秒",
                        note(fr), fr["champion"]))
        sr2 = max(rows, key=lambda r: r.get("duration") or 0)
        if sr2.get("duration"):
            out.append(("最久的一局", f"{round(sr2['duration']/60)} 分钟", note(sr2), sr2["champion"]))
        died = max(rows, key=lambda r: r.get("deaths") or 0)
        if died.get("deaths"):
            out.append(("单局最多死亡", f"{died['deaths']} 次", note(died), died["champion"]))
        lv = max(rows, key=lambda r: r.get("life") or 0)
        if lv.get("life"):
            out.append(("单局存活最久", f"{lv['life']//60} 分 {lv['life']%60:02d} 秒", note(lv), lv["champion"]))
        sp = max(rows, key=lambda r: r.get("spree") or 0)
        if sp.get("spree"):
            out.append(("单局最多连杀", f"{sp['spree']} 人", note(sp), sp["champion"]))
        gd = max(rows, key=lambda r: r.get("gold") or 0)
        if gd.get("gold"):
            out.append(("单局最多金币", f"{gd['gold']/10000:.1f} 万", note(gd), gd["champion"]))
        pt = max(rows, key=lambda r: r.get("penta") or 0)
        if pt.get("penta"):
            out.append(("单局最多五杀", f"{pt['penta']} 次", note(pt), pt["champion"]))
        return out

    def party_split(self) -> tuple[int, int, int, int]:
        """(开黑局数, 开黑胜场, 单排局数, 单排胜场)。"""
        p = self.agg.get("party") or {}
        return (p.get("games", 0), p.get("wins", 0),
                p.get("solo_games", 0), p.get("solo_wins", 0))

    def item_name(self, iid) -> str:
        return self.data.item_meta(iid).get("name") or f"#{iid}"

    def aug_name(self, aid) -> str:
        return self.data.augment_meta(aid).get("name") or f"#{aid}"

    def streaks(self):
        best = (0, None)
        worst = (0, None)
        cur_w = cur_l = 0
        for r in self.rows:
            if r["win"]:
                cur_w += 1
                cur_l = 0
                if cur_w > best[0]:
                    best = (cur_w, r["at"])
            else:
                cur_l += 1
                cur_w = 0
                if cur_l > worst[0]:
                    worst = (cur_l, r["at"])
        return best, worst

    def hero_winrate(self, min_games=10):
        out = []
        for hid, rs in self.heroes.items():
            if len(rs) < min_games:
                continue
            out.append((hid, len(rs), sum(r["win"] for r in rs) / len(rs)))
        return out

    @property
    def partners(self) -> list[tuple[str, str, int, int, str | None]]:
        """(puuid, name, 局数, 胜场, 他最爱用的英雄)"""
        raw = self.agg.get("partners") or {}
        out = [(k, v.get("name") or "", v["games"], v["wins"], v.get("top_hero"))
               for k, v in raw.items()]
        out.sort(key=lambda t: -t[2])
        return out

    def offtype_heroes(self, limit: int = 4) -> list[dict]:
        """「AP 寒冰」这类：同一个英雄你打过的非主流流派。"""
        out = []
        for hid, rs in self.heroes.items():
            if len(rs) < 6:
                continue
            ap = sum(1 for r in rs if r["dtype"] == "AP")
            ad = sum(1 for r in rs if r["dtype"] == "AD")
            if ap < 3 and ad < 3:
                continue
            major, minor, count = ("AP", "AD", ad) if ap >= ad else ("AD", "AP", ap)
            if count < 3:
                continue
            picks = [r for r in rs if r["dtype"] == minor]
            out.append({"hero": hid, "dtype": minor, "major": major, "games": count,
                        "total": len(rs), "win": sum(r["win"] for r in picks) / len(picks)})
        out.sort(key=lambda x: (-x["games"], x["hero"]))
        return out[:limit]

    def rolling(self, window: int = 30) -> list[tuple]:
        """滚动胜率曲线（按对局顺序）。"""
        wins = [1 if r["win"] else 0 for r in self.rows]
        out = []
        run = 0
        for i, w in enumerate(wins):
            run += w
            if i >= window:
                run -= wins[i - window]
            if i + 1 >= window:
                out.append((i + 1, run / window))
        return out


# ---------------------------------------------------------------- 各页

def page_start(rp: Report, n, total, data, F) -> Page:
    p = Page(n, total, "故事的开始", data, F)
    rows = rp.rows
    first, last = rows[0]["at"], rows[-1]["at"]
    span_days = (last.date() - first.date()).days + 1
    p.title([("你打下了这段记录里的 ", INK), ("第一局", BLUE), (" 海斗", INK)], y=510, size=66)
    p.draw_text((M, 646), f"{first:%Y 年 %m 月 %d 日}", 42, 700, INK)
    p.draw_text((M, 700), f"一直记录到 {last:%Y 年 %m 月 %d 日}，前后 {span_days} 天", 27, 500, MUTED)

    p.grid([
        (f"{rst(rp.agg['active_days'])}", "天", "在这上面花的时间", f"有对局的日子", BLUE),
        (f"{rst(rp.agg['games'])}", "局", "一共打了", f"平均每天 {rp.agg['games']/max(1,rp.agg['active_days']):.1f} 局", BLUE),
        (f"{rst(rp.agg['hours'])}", "小时", "一共", f"平均一局 {rp.avg_min:.0f} 分钟", BLUE),
    ], top=880, row_h=320)

    # ---- 第一局长什么样 ----
    f0 = rows[0]
    p.rule(1320)
    p.draw_text((M, 1376), "那一天的第一局", 29, 700, INK)
    p.icon("hero", f0["champion"], (M, 1430), 130)
    p.draw_text((M + 160, 1490), rp.hero_name(f0["champion"]), 40, 800, INK)
    p.draw_text((M + 160, 1544), f"{f0['kills']} / {f0['deaths']} / {f0['assists']}", 30, 600, INK_SOFT)
    p.draw_text((W - M, 1490), "赢" if f0["win"] else "输", 44, 900,
                BLUE if f0["win"] else (226, 96, 88), anchor="rs")
    p.draw_text((W - M, 1544), f"{f0['duration']//60} 分钟", 25, 500, MUTED, anchor="rs")

    p.draw_text((M, 1660), f"从那天到现在，你一共换过 {rp.agg['champions_used']} 个英雄，"
                          f"拿了 {len(rp.augments)} 种海克斯", 27, 500, INK_SOFT)

    # ---- 那一天 + 第一个月 ----
    p.rule(1730)
    day0 = f0["at"].date()
    day_rows = [r for r in rows if r["at"].date() == day0]
    day_win = sum(r["win"] for r in day_rows)
    p.draw_text((M, 1786), f"那一天你一共打了 {len(day_rows)} 局，赢了 {day_win} 局",
                29, 700, INK)

    first30 = [r for r in rows if (r["at"].date() - day0).days < 30]
    if first30:
        w30 = sum(r["win"] for r in first30)
        p.draw_text((M, 1848), f"头一个月你就打了 {len(first30)} 局，胜率 {w30/len(first30)*100:.0f}%",
                    27, 500, INK_SOFT)

    # 那天的几个英雄
    heroes0, seen0 = [], set()
    for r in day_rows:
        if r["champion"] not in seen0:
            seen0.add(r["champion"])
            heroes0.append(r["champion"])
    p.draw_text((M, 1930), "那天用的英雄", 25, 700, MUTED)
    for i, h in enumerate(heroes0[:8]):
        p.icon("hero", h, (M + i * 112, 1966), 96)

    p.draw_text((M, 2140), f"{span_days} 天里，有 {rp.agg['active_days']} 天在打海斗",
                24, 500, MUTED_L)
    p.draw_text((M, 2196), f"注：客户端接口最多只给最近 1000 局，这里是你的最近 "
                          f"{rst(rp.agg['games'])} 局，不是全部生涯", 22, 500, MUTED_L)
    p.footer(rp.span)
    return p


def rst(v):
    return f"{v:,}" if isinstance(v, int) else v


def gap_phrase(diff_pts: float, fmt: str = ".1f") -> str:
    """「比你整体高 X 个点」；差不到 0.05 个点时直说差不多，别写「低 0.0 个点」。"""
    if abs(diff_pts) < 0.05:
        return "跟你整体几乎一样"
    return f"比你整体{'高' if diff_pts > 0 else '低'} {abs(diff_pts):{fmt}} 个点"


def page_totals(rp: Report, n, total, data, F) -> Page:
    p = Page(n, total, f"{rst(rp.agg['games'])} 局海斗", data, F)
    p.title([("把这些局", INK), ("摊开来看", BLUE)], y=466, size=72)
    t = rp.totals()
    p.grid([
        (rst(rp.agg["wins"]), "场", "胜场", "", BLUE),
        (f"{rp.agg['win_rate']*100:.1f}", "%", "胜率", "", BLUE),
        (str(rp.agg["champions_used"]), "个", "用过的英雄", "", BLUE),
        (rst(t["kills"]), "次", "击杀", "", INK),
        (rst(t["assists"]), "次", "助攻", "", INK),
        (f"{rp.agg['kda']:.2f}", "", "场均 KDA", f"{rp.agg['kills']}/{rp.agg['deaths']}/{rp.agg['assists']}", INK),
        (f"{t['damage']/10000:.0f}", "万", "造成伤害", f"承伤 {t['taken']/10000:.0f} 万", INK),
        (f"{(rp.agg.get('damage_share') or 0)*100:.1f}", "%", "场均伤害占比", "你占全队的比例", BLUE),
        (f"{(rp.agg.get('turnover') or 0)*100:.0f}", "%", "伤转率", "伤害 ÷ 金币", BLUE),
        (f"{t['heal']/10000:.1f}", "万", "治疗量", "", INK),
        (str(len(rp.augments)), "种", "拿过的海克斯", "", INK),
        (f"{rp.avg_min:.0f}", "分钟", "平均一局", "", INK),
    ], top=690, row_h=196, value_size=68)

    # ---- 每局多长 ----
    p.rule(1480)
    p.draw_text((M, 1536), "一局打多久", 29, 700, INK)
    dist = rp.duration_dist()
    if dist:
        base_y, top_y = 1730, 1600
        mxv = max(c for _, c in dist) or 1
        bw = (W - 2 * M) / max(1, len(dist))
        for i, (label, c) in enumerate(dist):
            x = M + i * bw
            h = (base_y - top_y) * (c / mxv)
            peak = c == mxv
            p.d.rounded_rectangle([p.s(x + 14), p.s(base_y - h), p.s(x + bw - 14), p.s(base_y)],
                                  p.s(8), fill=BLUE if peak else (198, 214, 244))
            p.draw_text((x + bw / 2, base_y + 32), label, 22, 500, MUTED, anchor="ms")
            p.draw_text((x + bw / 2, base_y - h - 22), f"{c}", 21, 700, INK_SOFT, anchor="ms")
    p.draw_text((M, 1820), f"平均一局 {rp.avg_min:.0f} 分钟，一共 {rp.agg['hours']} 小时",
                26, 500, INK_SOFT)

    # ---- 胜负节奏 ----
    p.rule(1900)
    best, worst = rp.streaks()
    p.draw_text((M, 1956), "胜负的节奏", 29, 700, INK)
    p.grid([
        (str(best[0]), "连", "最长连胜", f"{best[1]:%m-%d}" if best[1] else "", BLUE),
        (str(rp.worst_streak()), "连", "最长连败", "", (226, 96, 88)),
        (f"{len(rp.by_day)}", "天", "有对局的日子", f"平均 {rp.agg['games']/max(1,len(rp.by_day)):.1f} 局/天", INK),
    ], top=2076, row_h=250, value_size=72)
    p.footer(rp.span)
    return p


def page_main_hero(rp: Report, n, total, data, F) -> Page:
    hid = rp.main_hero or max(rp.heroes.items(), key=lambda kv: len(kv[1]))[0]
    rs = rp.heroes[hid]
    d = rp.hero_detail(hid)
    icon = 190

    p = Page(n, total, "你的本命英雄", data, F)
    if data.hero_icon(hid):
        p.icon("hero", hid, (M, 430), icon)
    p.draw_text((M + 226, 512), rp.hero_name(hid), 70, 900, INK)
    p.draw_text((M + 228, 566), data.hero_meta(hid).get("title") or "", 28, 500, MUTED)

    # 该英雄 vs 你整体，一眼看出差多少
    diff = (d["win"] - rp.agg["win_rate"]) * 100
    p.draw_text((M + 228, 606), f"用它的胜率{gap_phrase(diff)}",
                24, 600, BLUE if diff >= 0 else (226, 96, 88))

    p.grid([
        (f"{d['win']*100:.1f}", "%", "胜率", f"{d['games']} 局", BLUE),
        (f"{d['kda']:.2f}", "", "KDA", "", BLUE),
        (f"{d['games']/rp.agg['games']*100:.0f}", "%", "占你的对局", f"{d['games']} / {rp.agg['games']}", INK),
    ], top=760, row_h=270, value_size=86)

    # ---- 最佳一局 ----
    b = d["best"]
    p.rule(1030)
    p.draw_text((M, 1086), "用它打得最好的一局", 29, 700, INK)
    p.draw_text((M, 1150), f"{b['at']:%Y 年 %m 月 %d 日}", 27, 500, MUTED)
    p.draw_text((M, 1230), f"{b['kills']} / {b['deaths']} / {b['assists']}", 54, 900,
                BLUE if b["win"] else (226, 96, 88))
    p.draw_text((M + 420, 1230), f"KDA {d['best_kda']:.1f}　{b['damage']/10000:.1f} 万伤害　"
                                 f"{'赢' if b['win'] else '输'}", 25, 500, INK_SOFT)

    # ---- 出装 ----
    p.rule(1300)
    p.draw_text((M, 1356), "用它时最常出", 29, 700, INK)
    for i, (iid, cnt) in enumerate(d["items"]):
        y = 1410 + i * 96
        p.icon("item", iid, (M, y), 70)
        p.draw_text((M + 88, y + 44), rp.item_name(iid), 27, 700, INK)
        p.draw_text((W - M, y + 44), f"{cnt} 局", 25, 700, MUTED, anchor="rs")

    # ---- 海克斯 ----
    p.rule(1710)
    p.draw_text((M, 1766), "用它时最常拿的海克斯", 29, 700, INK)
    for i, (aid, cnt) in enumerate(d["augments"]):
        y = 1820 + i * 100
        p.icon("augment", str(aid), (M, y), 72)
        p.draw_text((M + 90, y + 46), rp.aug_name(str(aid)), 27, 700, INK)
        p.draw_text((W - M, y + 46), f"{cnt} 次", 25, 700, BLUE, anchor="rs")

    p.draw_text((M, 2140), f"第一次用它：{d['first']:%Y 年 %m 月 %d 日}", 24, 500, MUTED_L)
    min_n = rp.agg.get("main_hero_min") or max(8, round(len(rp.rows) * 0.02))
    p.draw_text((M, 2196), f"怎么挑的：局数 ×（该英雄胜率 − 你整体胜率），且至少 {min_n} 局",
                22, 500, MUTED_L)
    p.footer(rp.span)
    return p


def page_pool(rp: Report, n, total, data, F) -> Page:
    p = Page(n, total, "英雄池", data, F)
    used = sorted(rp.heroes.items(), key=lambda kv: -len(kv[1]))
    top10 = sum(len(rs) for _, rs in used[:10]) / max(1, rp.agg["games"]) * 100
    once = [hid for hid, rs in used if len(rs) == 1]
    p.title([("你一共用过 ", INK), (f"{len(used)}", BLUE), (" 个英雄", INK)], y=456, size=70)
    p.draw_text((M, 540), f"最常用的 10 个只占 {top10:.1f}%，有 {len(once)} 个只用过一次",
                27, 500, INK_SOFT)

    size, gap = 96, 16
    for i, (hid, rs) in enumerate(used[:18]):
        x = M + (i % 9) * (size + gap)
        y = 600 + (i // 9) * (size + gap + 32)
        p.icon("hero", hid, (x, y), size)
        p.draw_text((x, y + size + 26), f"{len(rs)}", 22, 700, MUTED)

    # ---- 打法分布 ----
    p.rule(880)
    p.draw_text((M, 936), "你都在玩什么定位", 29, 700, INK)
    roles = rp.role_dist()
    mx = max((c for _, c, _ in roles), default=1)
    for i, (name, cnt, wr) in enumerate(roles[:6]):
        y = 990 + i * 78
        p.draw_text((M, y + 34), name, 27, 700, INK)
        w = 420 * (cnt / mx)
        p.d.rounded_rectangle([p.s(M + 130), p.s(y + 8), p.s(M + 130 + 420), p.s(y + 36)],
                              p.s(14), fill=(233, 239, 250))
        if w > 2:
            p.d.rounded_rectangle([p.s(M + 130), p.s(y + 8), p.s(M + 130 + w), p.s(y + 36)],
                                  p.s(14), fill=BLUE)
        p.draw_text((M + 580, y + 34), f"{cnt} 局", 24, 500, MUTED)
        p.draw_text((W - M, y + 36), f"{wr*100:.1f}%", 27, 800,
                    BLUE if wr >= 0.5 else (226, 96, 88), anchor="rs")

    # ---- 深度分档 ----
    p.rule(1480)
    p.draw_text((M, 1536), "英雄池有多深", 29, 700, INK)
    depth = rp.pool_depth()
    for i, (label, heroes, share) in enumerate(depth):
        y = 1590 + i * 76
        p.draw_text((M, y + 34), label, 27, 700, INK)
        p.draw_text((M + 220, y + 34), f"{heroes} 个英雄", 25, 500, MUTED)
        p.draw_text((W - M, y + 34), f"占 {share*100:.0f}% 的对局", 25, 700, BLUE, anchor="rs")

    # ---- 只用过一次的 ----
    p.rule(1910)
    p.draw_text((M, 1966), f"只用过一次的（{len(once)} 个）其中几个", 27, 700, INK)
    for i, hid in enumerate(once[:9]):
        p.icon("hero", hid, (M + i * 112, 2020), 96)
    p.footer(rp.span)
    return p


def page_best_worst(rp: Report, n, total, data, F, best=True) -> Page:
    rows = [(h, rs) for h, rs in rp.heroes.items() if len(rs) >= 10]
    floor = 10
    while len(rows) < 3 and floor > 5:
        floor -= 3
        rows = [(h, rs) for h, rs in rp.heroes.items() if len(rs) >= floor]
    rows.sort(key=lambda t: -(sum(r["win"] for r in t[1]) / len(t[1])) if best else
              (sum(r["win"] for r in t[1]) / len(t[1])))
    pick = rows[:4]

    p = Page(n, total, "胜率最高的英雄" if best else "胜率最低的英雄", data, F)
    p.title([("拿到它们，", INK), ("就是稳" if best else "有点难", BLUE)], y=456, size=70)
    p.draw_text((M, 540), f"只算打了 {floor} 局以上的英雄，样本太少的不算", 25, 500, MUTED_L)

    base_wr = rp.agg["win_rate"]
    total_g = total_w = 0
    for i, (hid, rs) in enumerate(pick):
        d = rp.hero_detail(hid)
        total_g += len(rs)
        total_w += sum(r["win"] for r in rs)
        y = 596 + i * 300
        p.icon("hero", hid, (M, y), 118)
        p.draw_text((M + 148, y + 52), rp.hero_name(hid), 40, 800, INK)
        p.draw_text((M + 148, y + 100), f"{len(rs)} 局 · KDA {d['kda']:.2f}", 24, 500, MUTED)
        # 招牌装备（前三件里最常出的两件）
        for j, (iid, _c) in enumerate(d["items"][:3]):
            p.icon("item", iid, (M + 148 + j * 62, y + 128), 54)
        wr = sum(r["win"] for r in rs) / len(rs)
        diff = (wr - base_wr) * 100
        p.draw_text((W - M, y + 56), f"{wr*100:.1f}%", 52, 900,
                    BLUE if best else (226, 96, 88), anchor="rs")
        p.draw_text((W - M, y + 104), gap_phrase(diff, ".0f"), 22, 500, MUTED, anchor="rs")

    # ---- 合计 ----
    p.rule(1810)
    if total_g:
        wr = total_w / total_g
        p.draw_text((M, 1866), f"这 {len(pick)} 个英雄陪你打了 {total_g} 局，赢了 {total_w} 局",
                    29, 700, INK)
        gap = (wr - base_wr) * 100
        p.draw_text((M, 1932), f"合计胜率 {wr*100:.1f}%，{gap_phrase(gap)}",
                    27, 500, MUTED)
    if best:
        p.draw_text((M, 2020), "下次抽到这几个，放心打。", 28, 600, BLUE)
    else:
        p.draw_text((M, 2020), "也不是不能打，就是得多留点神。", 28, 600, (226, 96, 88))
    p.footer(rp.span)
    return p


def page_trend(rp: Report, n, total, data, F) -> Page:
    """30 局滚动胜率曲线。"""
    curve = rp.rolling(30)
    p = Page(n, total, "你的走势", data, F)
    first = curve[0][1] if curve else 0
    last = curve[-1][1] if curve else 0
    delta = (last - first) * 100
    p.title([("胜率走势", INK), (f"{'+' if delta >= 0 else ''}{delta:.1f}", BLUE), (" 个百分点", INK)],
            y=498, size=64)
    p.draw_text((M, 560), f"从第 1 局看到第 {len(rp.rows)} 局，每 30 局取一次", 26, 500, MUTED_L)

    x0, x1 = M + 10, W - M - 30
    top_y, bot_y = 660, 1150
    lo, hi = 0.25, 0.75

    def ypos(v):
        return bot_y - (min(hi, max(lo, v)) - lo) / (hi - lo) * (bot_y - top_y)

    p.d.rectangle([p.s(x0), p.s(top_y), p.s(x1), p.s(bot_y)], outline=(226, 233, 245), width=max(1, round(p.s(2))))
    for frac in (0.25, 0.5, 0.75):
        yy = ypos(frac)
        p.d.rectangle([p.s(x0), p.s(yy), p.s(x1), p.s(yy + 1.4)], fill=(236, 241, 250))
        p.draw_text((x0 - 14, yy + 8), f"{frac*100:.0f}%", 22, 500, MUTED_L, anchor="rs")
    if len(curve) > 1:
        pts = []
        for idx, wr in curve:
            x = x0 + (idx / max(1, len(rp.rows))) * (x1 - x0)
            pts.append((p.s(x), p.s(ypos(wr))))
        p.d.line(pts, fill=BLUE, width=max(2, round(p.s(5))), joint="curve")
        p.d.ellipse([pts[-1][0] - p.s(9), pts[-1][1] - p.s(9), pts[-1][0] + p.s(9), pts[-1][1] + p.s(9)], fill=BLUE)

    # 横轴：开局与收尾的月份
    p.draw_text((x0, bot_y + 44), f"{rp.rows[0]['at']:%m 月}", 22, 500, MUTED_L)
    p.draw_text((x1, bot_y + 44), f"{rp.rows[-1]['at']:%m 月}", 22, 500, MUTED_L, anchor="rs")

    hi_pt = max(curve, key=lambda t: t[1]) if curve else None
    lo_pt = min(curve, key=lambda t: t[1]) if curve else None
    if hi_pt and lo_pt:
        p.grid([
            (f"{hi_pt[1]*100:.1f}", "%", "最高点", f"第 {hi_pt[0]} 局附近", BLUE),
            (f"{lo_pt[1]*100:.1f}", "%", "最低点", f"第 {lo_pt[0]} 局附近", (226, 96, 88)),
            (f"{rp.agg['win_rate']*100:.1f}", "%", "整体胜率", f"{rp.agg['games']} 局", INK),
        ], top=1330, row_h=300, value_size=80)

    # 后半年 vs 前半年
    rows = rp.rows
    half = len(rows) // 2
    a = sum(r["win"] for r in rows[:half]) / max(1, half)
    b = sum(r["win"] for r in rows[half:]) / max(1, len(rows) - half)
    p.rule(1740)
    trend = "越打越强" if b > a else "后劲有点不足" if b < a else "一直很稳"
    p.draw_text((M, 1800), f"前半程 {a*100:.1f}%　→　后半程 {b*100:.1f}%", 30, 700, INK)
    p.draw_text((M, 1866), f"这一年，你{trend}（{'+' if b >= a else ''}{(b-a)*100:.1f} 个点）",
                27, 500, MUTED)
    p.footer(rp.span)
    return p


def page_partners(rp: Report, n, total, data, F) -> Page:
    partners = rp.partners
    pt, pw, st, sw = rp.party_split()
    p = Page(n, total, "开黑搭子", data, F)

    if not partners:
        p.title([("你好像一直", INK), ("单排", BLUE)], y=456, size=70)
        p.draw_text((M, 600), "这一年没有同一个人和你同队过 3 次以上", 28, 500, MUTED)
    else:
        top = partners[0]
        p.title([("陪你最多的是 ", INK), (top[1].split("#")[0], BLUE)], y=456, size=62)
        p.draw_text((M, 548), f"同队 {top[2]} 局，一起赢了 {top[3]} 局（{top[3]/top[2]*100:.0f}%）",
                    27, 500, INK_SOFT)

        # 开黑 vs 单排
        if pt or st:
            p.rule(620)
            p.draw_text((M, 676), "开黑和单排，哪个更顺", 28, 700, INK)
            bar_y = 730
            mx = max((pw / max(1, pt)) if pt else 0, (sw / max(1, st)) if st else 0) or 1
            for i, (label, wr, cnt, col) in enumerate((
                    ("和人一起", (pw / max(1, pt)) if pt else 0, pt, BLUE),
                    ("自己一个人", (sw / max(1, st)) if st else 0, st, (176, 197, 240)))):
                yy = bar_y + i * 74
                p.draw_text((M, yy + 34), label, 26, 700, INK)
                w = 480 * (wr / mx)
                p.d.rounded_rectangle([p.s(M + 200), p.s(yy + 12), p.s(M + 200 + 480), p.s(yy + 42)],
                                      p.s(15), fill=(233, 239, 250))
                if w > 2:
                    p.d.rounded_rectangle([p.s(M + 200), p.s(yy + 12), p.s(M + 200 + w), p.s(yy + 42)],
                                          p.s(15), fill=col)
                p.draw_text((W - M, yy + 34), f"{wr*100:.1f}%　{cnt}场", 25, 700, INK, anchor="rs")

        p.rule(910)
        p.draw_text((M, 964), "今年遇到的搭子", 28, 700, INK)
        for i, (puuid, name, games, wins, hero) in enumerate(partners[:6]):
            y = 1016 + i * 142
            if hero:
                p.icon("hero", hero, (M, y), 86)
            p.draw_text((M + 108, y + 38), name or puuid[:10], 29, 700, INK)
            p.draw_text((M + 108, y + 78), f"同队 {games} 局", 22, 500, MUTED)
            wr = wins / games
            p.draw_text((W - M, y + 38), f"{wr*100:.0f}%", 33, 900,
                        BLUE if wr >= 0.5 else (226, 96, 88), anchor="rs")
            p.draw_text((W - M, y + 78), "一起时的胜率", 21, 500, MUTED, anchor="rs")

    p.footer(rp.span)
    return p


def page_specialty(rp: Report, n, total, data, F) -> Page:
    """海斗特产：自己 + 队友的非主流玩法，以及这个模式独有的东西。"""
    mine = rp.offtype_heroes(2)
    mates = rp.odd_mates(4)
    p = Page(n, total, "海斗特产", data, F)

    if mine:
        top = mine[0]
        p.title([(f"你玩过 {top['games']} 把 ", INK), (f"{top['dtype']} {rp.hero_name(top['hero'])}", BLUE)],
                y=462, size=60)
    else:
        p.title([("你的出装", INK), ("一直很正", BLUE)], y=462, size=68)

    y = 560
    for r in mine:
        p.icon("hero", r["hero"], (M, y), 86)
        p.draw_text((M + 112, y + 38), f"{r['dtype']} {rp.hero_name(r['hero'])}", 31, 800, INK)
        p.draw_text((M + 112, y + 78),
                    f"{r['games']} 把（一共 {r['total']} 把，主流是 {r['major']}）", 23, 500, MUTED)
        p.draw_text((W - M, y + 36), f"{r['win']*100:.0f}%", 33, 900, BLUE, anchor="rs")
        p.draw_text((W - M, y + 74), f"{r['games']} 把胜率", 21, 500, MUTED, anchor="rs")
        y += 122

    # ---- 队友的逆天出装 ----
    ty0 = max(y + 24, 800)
    p.rule(ty0)
    p.draw_text((M, ty0 + 56), "队友有多离谱", 29, 700, INK)
    ty = ty0 + 110
    if not mates:
        p.draw_text((M, ty + 40), "这一年队友都很正常，没遇到反着出装的", 26, 500, MUTED)
    for g in mates:
        p.icon("hero", g["hero"], (M, ty), 82)
        if g["kind"] == "offtype":
            head = f"{g['dtype']} {rp.hero_name(g['hero'])}"
            sub = f"大家都打 {g['base']}，他偏打 {g['dtype']}　·　遇到过 {g['count']} 次"
        else:
            head = f"裸装 {rp.hero_name(g['hero'])}"
            sub = f"一件成装都没出　·　遇到过 {g['count']} 次"
        p.draw_text((M + 108, ty + 36), head, 30, 800, INK)
        p.draw_text((M + 108, ty + 74), sub, 23, 500, MUTED)
        wr = g["wins"] / max(1, g["count"])
        p.draw_text((W - M, ty + 34), f"{wr*100:.0f}%", 31, 900,
                    (226, 96, 88) if wr < 0.5 else BLUE, anchor="rs")
        p.draw_text((W - M, ty + 70), "他们那边的胜率", 21, 500, MUTED, anchor="rs")
        ty += 128

    # ---- 海斗里才有的三件事 ----
    card_y = max(ty + 26, 1620)
    p.d.rounded_rectangle([p.s(M), p.s(card_y), p.s(W - M), p.s(card_y + 300)],
                          p.s(28), fill=(235, 241, 253))
    p.draw_text((M + 42, card_y + 58), "只有海斗能干的三件事", 26, 700, BLUE)
    keep, sell = rp.boot_choice()
    items = [
        (f"给魄罗喂了 {rp.snax_count()} 次零食", "饰品位就是它，不算装备"),
        (f"{sell} 局在最后把鞋子卖了，换第六件装备", f"另有 {keep} 局把鞋留到了最后"),
        (f"撞见 {rp.naked_mates()} 个队友一件成装都没出", "钱全用来买药了？"),
    ]
    for i, (main, note) in enumerate(items):
        yy = card_y + 118 + i * 62
        p.draw_text((M + 42, yy), f"· {main}", 25, 700, INK)
        p.draw_text((W - M - 42, yy), note, 20, 500, MUTED, anchor="rs")

    p.draw_text((M, card_y + 336), "流派按该局对英雄的魔法伤害 / 物理伤害占比判定；"
                                   "“大家打什么”取这批对局里该英雄的多数流派", 20, 500, MUTED_L)
    p.footer(rp.span)
    return p


def page_habits(rp: Report, n, total, data, F) -> Page:
    """趣味习惯：召唤师技能、雪球、海克斯数量、连杀。"""
    f_key, d_key = rp.flash_split()
    total_flash = max(1, f_key + d_key)
    snow = rp.snowball_games()
    s_on, s_on_wr, s_off, s_off_wr = rp.snowball_split()
    life = max((r.get("life") or 0 for r in rp.rows), default=0)
    triple = sum(r.get("triple") or 0 for r in rp.rows)
    double = sum(r.get("double") or 0 for r in rp.rows)
    spree = max((r.get("spree") or 0 for r in rp.rows), default=0)
    avg_min = rp.avg_min

    p = Page(n, total, "趣味习惯统计", data, F)
    p.title([("这一年，你的", INK), ("小习惯", BLUE)], y=460, size=72)

    # ---- 1. 召唤师技能 ----
    fav = "F" if f_key >= d_key else "D"
    p.draw_text((M, 552), f"闪现一直放在 {fav} 键（{max(f_key, d_key)} / {total_flash} 场）"
                          f"　·　{snow} 场带着雪球（{snow / max(1, rp.agg['games']) * 100:.0f}%）",
                28, 500, INK_SOFT)

    # ---- 2. 雪球胜率对比 ----
    p.rule(620)
    p.draw_text((M, 676), "带不带雪球，差别在哪", 29, 700, INK)
    bar_y, bar_w = 720, W - 2 * M - 210
    mx = max(s_on_wr or 0, s_off_wr or 0) or 1
    for i, (label, wr, cnt, col) in enumerate((
            ("带雪球", s_on_wr or 0, s_on, BLUE),
            ("不带雪球", s_off_wr or 0, s_off, (176, 197, 240)))):
        yy = bar_y + i * 74
        p.draw_text((M, yy + 34), label, 27, 700, INK)
        w = bar_w * (wr / mx)
        p.d.rounded_rectangle([p.s(M + 150), p.s(yy + 12), p.s(M + 150 + bar_w), p.s(yy + 44)],
                              p.s(16), fill=(233, 239, 250))
        if w > 2:
            p.d.rounded_rectangle([p.s(M + 150), p.s(yy + 12), p.s(M + 150 + w), p.s(yy + 44)],
                                  p.s(16), fill=col)
        p.draw_text((W - M, yy + 36), f"{wr * 100:.1f}%　{cnt}场", 26, 700, INK, anchor="rs")

    # ---- 3. 每局拿几个海克斯 ----
    p.rule(930)
    p.draw_text((M, 986), "每局拿到几个海克斯", 29, 700, INK)
    dist = rp.augment_count_dist()
    if dist:
        base_y, top_y = 1200, 1050
        mxv = max(c for _, c in dist) or 1
        bw = (W - 2 * M) / max(1, len(dist))
        for i, (k, c) in enumerate(dist):
            x = M + i * bw
            h = (base_y - top_y) * (c / mxv)
            peak = c == mxv
            p.d.rounded_rectangle([p.s(x + 12), p.s(base_y - h), p.s(x + bw - 12), p.s(base_y)],
                                  p.s(8), fill=BLUE if peak else (198, 214, 244))
            p.draw_text((x + bw / 2, base_y + 34), f"{k} 个", 24, 500, MUTED, anchor="ms")
            p.draw_text((x + bw / 2, base_y - h - 24), f"{c}局", 22, 700, INK_SOFT, anchor="ms")

    # ---- 4. 连杀与存活 ----
    p.rule(1330)
    p.draw_text((M, 1392), "连杀与存活", 29, 700, INK)
    p.grid([
        (f"{double}", "次", "双杀", "", INK),
        (f"{triple}", "次", "三杀", "", INK),
        (f"{rp.agg['quadrakills']}", "次", "四杀", "", INK),
        (f"{rp.agg['pentakills']}", "次", "五杀", "", BLUE),
    ], top=1480, cols=4, row_h=210, value_size=64)
    p.draw_text((M, 1790), f"一场最多连杀 {spree} 人　·　单局存活最久 {life // 60}:{life % 60:02d}"
                          f"　·　平均一局 {avg_min:.0f} 分钟", 26, 500, INK_SOFT)

    # ---- 5. 一句话点评（卡片） ----
    tips = []
    if (s_on_wr or 0) >= (s_off_wr or 0):
        tips.append("带雪球胜率更高，继续这么带")
    else:
        tips.append(f"不带雪球的胜率反而高 {(s_off_wr or 0) * 100 - (s_on_wr or 0) * 100:.1f} 个点")
    if snow / max(1, rp.agg['games']) >= 0.8:
        tips.append("几乎是坚定的雪球党")
    elif snow / max(1, rp.agg['games']) <= 0.3:
        tips.append("很少带雪球")
    if rp.agg["pentakills"] >= 10:
        tips.append("五杀是真的多")
    if avg_min < 15:
        tips.append("打得比别人快")

    card_y = 1860
    p.d.rounded_rectangle([p.s(M), p.s(card_y), p.s(W - M), p.s(card_y + 210)],
                          p.s(28), fill=(235, 241, 253))
    p.draw_text((M + 44, card_y + 66), "这一年的打法总结", 26, 700, BLUE)
    yy = card_y + 126
    for tip in tips[:3]:
        p.draw_text((M + 44, yy), f"·　{tip}", 27, 600, INK_SOFT)
        yy += 46

    p.footer(rp.span)
    return p


def page_augments(rp: Report, n, total, data, F) -> Page:
    total_cast = sum(len(v) for v in rp.augments.values())
    p = Page(n, total, "海克斯", data, F)
    p.title([("这一年你拿了 ", INK), (rst(total_cast), BLUE), (" 次海克斯", INK)], y=456, size=66)
    p.draw_text((M, 540), f"一共 {len(rp.augments)} 种。拿得最多的是：", 27, 500, INK_SOFT)

    top8 = sorted(rp.augments.items(), key=lambda kv: -len(kv[1]))[:8]
    for i, (aid, rs) in enumerate(top8):
        col = i % 2
        row = i // 2
        x = M + col * 570
        y = 600 + row * 118
        p.icon("augment", aid, (x, y), 80)
        p.draw_text((x + 92, y + 38), rp.aug_name(aid)[:9], 26, 700, INK)
        rar = (data.augments.get(aid) or {}).get("rarity")
        p.draw_text((x + 92, y + 74), RARITY_CN.get(rar, ""), 21, 500, MUTED)
        p.draw_text((x + 540, y + 38), f"{len(rs)} 次", 27, 900, BLUE, anchor="rs")
        p.draw_text((x + 540, y + 72), f"每 {rp.agg['games']/max(1,len(rs)):.0f} 局一次", 20, 500,
                    MUTED, anchor="rs")

    # ---- 收藏进度 ----
    p.rule(1100)
    p.draw_text((M, 1156), "海克斯图鉴进度", 29, 700, INK)
    have = len(rp.augments)
    pool = len(data.augments) or have
    ratio = min(1.0, have / max(1, pool))
    bar_y, bar_w = 1196, W - 2 * M
    p.d.rounded_rectangle([p.s(M), p.s(bar_y), p.s(M + bar_w), p.s(bar_y + 28)], p.s(14), fill=(233, 239, 250))
    if bar_w * ratio > 2:
        p.d.rounded_rectangle([p.s(M), p.s(bar_y), p.s(M + bar_w * ratio), p.s(bar_y + 28)],
                              p.s(14), fill=BLUE)
    p.draw_text((M, 1276), f"拿到过 {have} / {pool} 种（{ratio*100:.0f}%）", 27, 700, INK)
    miss = pool - have
    if miss > 0:
        p.draw_text((M, 1332), f"还有 {miss} 种这一年没抽到", 25, 500, MUTED)

    # ---- 稀有度构成 ----
    p.rule(1410)
    p.draw_text((M, 1466), "拿到的都是什么档位", 29, 700, INK)
    rar = rp.rarity_stats()
    tot = sum(c for _, c, _ in rar) or 1
    for i, (key, cnt, _wr) in enumerate(rar):
        y = 1524 + i * 92
        p.draw_text((M, y + 44), RARITY_CN.get(key, key), 29, 800, INK)
        w = 520 * (cnt / tot)
        p.d.rounded_rectangle([p.s(M + 150), p.s(y + 18), p.s(M + 150 + 520), p.s(y + 46)],
                              p.s(14), fill=(233, 239, 250))
        if w > 2:
            p.d.rounded_rectangle([p.s(M + 150), p.s(y + 18), p.s(M + 150 + w), p.s(y + 46)],
                                  p.s(14), fill=RARITY_COLOR.get(key, BLUE))
        p.draw_text((W - M, y + 46), f"{cnt} 次　{cnt/tot*100:.0f}%", 26, 700, INK, anchor="rs")

    # ---- 一局几个 ----------------
    p.rule(1830)
    dist = rp.augment_count_dist()
    mxv = max((c for _, c in dist), default=1)
    p.draw_text((M, 1886), f"一局最多拿到 {rp.max_augments()} 个", 27, 700, INK)
    base_y, top_y = 2100, 1960
    bw = (W - 2 * M) / max(1, len(dist))
    for i, (k, c) in enumerate(dist):
        x = M + i * bw
        h = (base_y - top_y) * (c / mxv)
        p.d.rounded_rectangle([p.s(x + 14), p.s(base_y - h), p.s(x + bw - 14), p.s(base_y)],
                              p.s(7), fill=BLUE if c == mxv else (198, 214, 244))
        p.draw_text((x + bw / 2, base_y + 30), f"{k}个", 21, 500, MUTED, anchor="ms")
        p.draw_text((x + bw / 2, base_y - h - 22), f"{c}", 20, 700, INK_SOFT, anchor="ms")
    p.footer(rp.span)
    return p


def page_augment_wr(rp: Report, n, total, data, F) -> Page:
    rows = [(aid, rs) for aid, rs in rp.augments.items() if len(rs) >= 15]
    if len(rows) < 3:
        # 新号 / 打得少：降门槛，再不行就把所有拿过的拿来排
        rows = [(aid, rs) for aid, rs in rp.augments.items() if len(rs) >= 5]
    if len(rows) < 2:
        rows = list(rp.augments.items())
    rows.sort(key=lambda kv: -sum(r["win"] for r in kv[1]) / len(kv[1]))

    p = Page(n, total, "海克斯胜率", data, F)
    if not rows:
        p.title([("这一年的海克斯", INK), ("还不够统计", BLUE)], y=456, size=60)
        p.draw_text((M, 580), "样本太少，多打几局再来看这个榜", 28, 500, MUTED)
        p.footer(rp.span)
        return p

    p.title([("拿到这几个，", INK), ("基本就赢了", BLUE)], y=456, size=72)
    threshold = 15 if len([1 for rs in rp.augments.values() if len(rs) >= 15]) >= 3 else 5
    p.draw_text((M, 540), f"只算拿过 {threshold} 次以上的（{len(rows)} 个），样本小的胜率不作数",
                26, 500, MUTED_L)

    # 左赢右输：两列并排，数量不够就不画右边
    p.draw_text((M, 586), "拿到就赢", 26, 700, BLUE)
    if len(rows) > 1:
        p.draw_text((COL_R, 586), "拿到就难", 26, 700, (226, 96, 88))
    for i in range(min(4, len(rows))):
        y = 620 + i * 112
        aid, rs = rows[i]
        wr = sum(r["win"] for r in rs) / len(rs)
        p.icon("augment", aid, (M, y), 78)
        p.draw_text((M + 96, y + 50), rp.aug_name(aid)[:7], 28, 700, INK)
        p.draw_text((M + 96, y + 88), f"{len(rs)} 局", 22, 500, MUTED)
        p.draw_text((COL_R - 16, y + 58), f"{wr*100:.1f}%", 34, 900, BLUE, anchor="rs")

        j = len(rows) - 1 - i
        if i < 3 and j > i:          # 右边还没和左边重叠
            aid2, rs2 = rows[j]
            wr2 = sum(r["win"] for r in rs2) / len(rs2)
            p.icon("augment", aid2, (COL_R, y), 78)
            p.draw_text((COL_R + 96, y + 50), rp.aug_name(aid2)[:7], 28, 700, INK)
            p.draw_text((COL_R + 96, y + 88), f"{len(rs2)} 局", 22, 500, MUTED)
            p.draw_text((W - M, y + 58), f"{wr2*100:.1f}%", 34, 900, (226, 96, 88), anchor="rs")

    # ---- 稀有度：拿到多少、胜率多少 ----
    p.rule(1110)
    p.draw_text((M, 1166), "金色 / 棱彩 / 白银，哪个真能带飞", 29, 700, INK)
    rar = rp.rarity_stats()
    total_rar = sum(c for _, c, _ in rar) or 1
    for i, (key, cnt, wr) in enumerate(rar):
        y = 1224 + i * 96
        p.draw_text((M, y + 44), RARITY_CN[key], 30, 800, INK)
        # 数量条
        w = 520 * (cnt / total_rar)
        p.d.rounded_rectangle([p.s(M + 150), p.s(y + 16), p.s(M + 150 + 520), p.s(y + 46)],
                              p.s(15), fill=(233, 239, 250))
        if w > 2:
            p.d.rounded_rectangle([p.s(M + 150), p.s(y + 16), p.s(M + 150 + w), p.s(y + 46)],
                                  p.s(15), fill=RARITY_COLOR[key])
        p.draw_text((M + 700, y + 44), f"{cnt} 次", 25, 500, MUTED)
        p.draw_text((W - M, y + 46), f"{wr*100:.1f}%", 34, 900,
                    BLUE if wr >= 0.5 else (226, 96, 88), anchor="rs")

    # ---- 每局拿几个 ----
    p.rule(1530)
    p.draw_text((M, 1586), "一局拿到几个海克斯", 29, 700, INK)
    dist = rp.augment_count_dist()
    if dist:
        base_y, top_y = 1800, 1650
        mxv = max(c for _, c in dist) or 1
        bw = (W - 2 * M) / max(1, len(dist))
        for i, (k, c) in enumerate(dist):
            x = M + i * bw
            h = (base_y - top_y) * (c / mxv)
            peak = c == mxv
            p.d.rounded_rectangle([p.s(x + 14), p.s(base_y - h), p.s(x + bw - 14), p.s(base_y)],
                                  p.s(8), fill=BLUE if peak else (198, 214, 244))
            p.draw_text((x + bw / 2, base_y + 34), f"{k}个", 23, 500, MUTED, anchor="ms")
            p.draw_text((x + bw / 2, base_y - h - 22), f"{c}", 22, 700, INK_SOFT, anchor="ms")

    p.draw_text((M, 1930), f"一共拿过 {len(rp.augments)} 种、{sum(len(v) for v in rp.augments.values())} 次"
                          f"　·　最多一局 {rp.max_augments()} 个", 26, 500, MUTED)
    p.footer(rp.span)
    return p


def page_hours(rp: Report, n, total, data, F) -> Page:
    p = Page(n, total, "你的作息", data, F)
    peak = rp.by_hour.most_common(1)[0][0] if rp.by_hour else 0
    p.title([("最常在 ", INK), (f"{peak} 点", BLUE), (" 打开游戏", INK)], y=470, size=76)
    mx = max(rp.by_hour.values(), default=1)
    base_y, top_y = 1000, 640
    for h in range(24):
        v = rp.by_hour.get(h, 0)
        hgt = (base_y - top_y) * (v / mx)
        x = M + h * ((W - 2 * M) / 24)
        w = (W - 2 * M) / 24 - 8
        color = BLUE if h == peak else (198, 214, 244)
        p.d.rounded_rectangle([p.s(x), p.s(base_y - hgt), p.s(x + w), p.s(base_y)], p.s(6), fill=color)
        if h % 3 == 0:
            p.draw_text((x + w / 2, base_y + 40), f"{h}", 24, 500, MUTED, anchor="ms")
    night = sum(v for h, v in rp.by_hour.items() if h < 5)
    p.draw_text((M, 1160), f"凌晨 0 点到 5 点之间，你打了 {night} 局", 34, 700, INK)
    late = max((r for r in rp.rows if r["at"].hour < 5), key=lambda r: r["at"], default=None)
    if late:
        p.draw_text((M, 1230), f"最晚的一次是 {late['at']:%m 月 %d 日} 凌晨 {late['at']:%H:%M}，"
                               f"用的是{rp.hero_name(late['champion'])}，"
                               f"{'还赢了' if late['win'] else '可惜输了'}", 30, 500, INK_SOFT)
    p.footer(rp.span)
    return p


def page_slots(rp: Report, n, total, data, F) -> Page:
    slots = [("清晨 5–11 点", range(5, 11)), ("午后 11–17 点", range(11, 17)),
             ("傍晚 17–20 点", range(17, 20)), ("晚上 20–24 点", range(20, 24)),
             ("深夜 0–5 点", range(0, 5))]
    rows = []
    for label, hours in slots:
        rs = [r for r in rp.rows if r["at"].hour in hours]
        if rs:
            rows.append((label, len(rs), sum(r["win"] for r in rs) / len(rs)))
    best = max(rows, key=lambda t: t[2]) if rows else ("—", 0, 0)
    p = Page(n, total, "什么时候最能赢", data, F)
    p.title([(best[0].split(" ")[0], BLUE), (" 的你最强", INK)], y=470, size=76)
    for i, (label, cnt, wr) in enumerate(rows):
        y = 660 + i * 118
        p.draw_text((M, y + 46), label, 32, 700, INK)
        p.d.rounded_rectangle([p.s(M + 250), p.s(y + 16), p.s(M + 250 + 560), p.s(y + 48)], p.s(16), fill=(233, 239, 250))
        p.d.rounded_rectangle([p.s(M + 250), p.s(y + 16), p.s(M + 250 + 560 * wr), p.s(y + 48)], p.s(16),
                              fill=BLUE if (label, cnt, wr) == best else (176, 197, 240))
        p.draw_text((W - M, y + 30), f"{wr*100:.1f}%", 34, 900, INK, anchor="rs")
        p.draw_text((W - M, y + 66), f"{cnt} 局", 24, 500, MUTED, anchor="rs")
    wd = {0: "周一", 1: "周二", 2: "周三", 3: "周四", 4: "周五", 5: "周六", 6: "周日"}
    wk = [(wd[k], len(v), sum(r["win"] for r in v) / len(v)) for k, v in sorted(rp.by_weekday.items()) if len(v) >= 10]
    if len(wk) >= 2:
        hi = max(wk, key=lambda t: t[2])
        lo = min(wk, key=lambda t: t[2])
        p.rule(1290)
        p.draw_text((M, 1350), f"{hi[0]} 胜率最高（{hi[2]*100:.1f}%），{lo[0]} 最低（{lo[2]*100:.1f}%）",
                    32, 700, INK)
    p.footer(rp.span)
    return p


def page_months(rp: Report, n, total, data, F) -> Page:
    p = Page(n, total, "最上头的月份", data, F)
    peak = rp.by_month.most_common(1)[0]
    (year, month), cnt = peak
    days_in = len({r["at"].date() for r in rp.rows if (r["at"].year, r["at"].month) == (year, month)})
    p.title([(f"{year} 年 {month} 月", BLUE), ("，你打了", INK)], y=470, size=76)
    p.draw_text((M, 590), f"{cnt} 局", 120, 900, BLUE)
    wr = sum(r["win"] for r in rp.rows if (r["at"].year, r["at"].month) == (year, month)) / cnt
    p.draw_text((M, 700), f"平均每天 {cnt/max(1,days_in):.1f} 局，这个月胜率 {wr*100:.1f}%", 32, 500, INK_SOFT)
    months = sorted(rp.by_month.items())
    mx = max(v for _, v in months) if months else 1
    base_y, top_y = 1260, 820
    for i, ((y_, m_), v) in enumerate(months):
        x = M + i * ((W - 2 * M) / max(1, len(months)))
        w = (W - 2 * M) / max(1, len(months)) - 14
        hgt = (base_y - top_y) * (v / mx)
        color = BLUE if (y_, m_) == (year, month) else (198, 214, 244)
        p.d.rounded_rectangle([p.s(x), p.s(base_y - hgt), p.s(x + w), p.s(base_y)], p.s(8), fill=color)
        p.draw_text((x + w / 2, base_y + 40), f"{m_}月", 22, 500, MUTED, anchor="ms")
        p.draw_text((x + w / 2, base_y - hgt - 24), str(v), 22, 700, INK_SOFT, anchor="ms")
    p.footer(rp.span)
    return p


def page_best_day(rp: Report, n, total, data, F) -> Page:
    day, cnt = rp.by_day.most_common(1)[0]
    rs = [r for r in rp.rows if r["at"].date() == day]
    wr = sum(r["win"] for r in rs) / len(rs)
    hours = sum(r["duration"] for r in rs) / 3600
    p = Page(n, total, "最疯狂的一天", data, F)
    p.draw_text((M, 452), f"{day:%Y 年 %m 月 %d 日}　{['周一','周二','周三','周四','周五','周六','周日'][day.weekday()]}",
                34, 700, INK_SOFT)
    p.title([("这一天你连打了", INK)], y=540, size=62)
    p.draw_text((M, 668), f"{cnt} 局", 122, 900, BLUE)
    p.draw_text((M, 764), f"那天胜率 {wr*100:.0f}%，加起来 {hours:.1f} 小时", 30, 500, INK_SOFT)

    # 开始 / 结束
    t0, t1 = rs[0]["at"], rs[-1]["at"]
    p.grid([
        (f"{t0:%H:%M}", "", "第一局开打", "", INK),
        (f"{t1:%H:%M}", "", "最后一局", "", INK),
        (f"{hours:.1f}", "小时", "在那天", f"平均一局 {sum(r['duration'] for r in rs)/len(rs)/60:.0f} 分钟", BLUE),
    ], top=840, row_h=250, value_size=66)

    # 那天的最佳 + 最惨
    best = max(rs, key=lambda r: r["kills"] + r["assists"])
    worst = max(rs, key=lambda r: r["deaths"])
    p.rule(1160)
    p.draw_text((M, 1214), "那天打得最好的一局", 27, 700, INK)
    p.icon("hero", best["champion"], (M, 1258), 96)
    p.draw_text((M + 120, 1300), rp.hero_name(best["champion"]), 32, 800, INK)
    p.draw_text((M + 120, 1344), f"{best['kills']} / {best['deaths']} / {best['assists']}", 26, 600, INK_SOFT)
    p.draw_text((W - M, 1300), "赢" if best["win"] else "输", 30, 800,
                BLUE if best["win"] else (226, 96, 88), anchor="rs")
    p.draw_text((W - M, 1344), f"{best['at']:%H:%M}", 22, 500, MUTED, anchor="rs")

    p.rule(1400)
    p.draw_text((M, 1454), f"那天死了 {worst['deaths']} 次的那局", 27, 700, INK)
    p.icon("hero", worst["champion"], (M, 1498), 96)
    p.draw_text((M + 120, 1540), rp.hero_name(worst["champion"]), 32, 800, INK)
    p.draw_text((M + 120, 1584), f"{worst['kills']} / {worst['deaths']} / {worst['assists']}", 26, 600, INK_SOFT)
    p.draw_text((W - M, 1540), f"{worst['at']:%H:%M}", 22, 500, MUTED, anchor="rs")

    # 那天用了哪些英雄
    seen, order = set(), []
    for r in rs:
        if r["champion"] not in seen:
            seen.add(r["champion"])
            order.append(r["champion"])
    p.rule(1660)
    p.draw_text((M, 1714), f"那天换了 {len(order)} 个英雄", 27, 700, INK)
    for i, hid in enumerate(order[:12]):
        p.icon("hero", hid, (M + (i % 12) * 92, 1760), 80)

    wins = sum(r["win"] for r in rs)
    p.draw_text((M, 1900), f"这一天你赢了 {wins} 局、输了 {cnt - wins} 局", 26, 500, INK_SOFT)
    p.draw_text((M, 1960), f"全年第 1 忙的一天是这天，第 2 忙的一天打了 "
                          f"{sorted(rp.by_day.values(), reverse=True)[1]} 局",
                24, 500, MUTED) if len(rp.by_day) > 1 else None
    p.footer(rp.span)
    return p


def page_streaks(rp: Report, n, total, data, F) -> Page:
    best, worst = rp.streaks()
    p = Page(n, total, "最长连胜", data, F)
    p.title([("最长连胜 ", INK), (str(best[0]), BLUE), (" 局", INK)], y=456, size=70)

    if best[1]:
        end = best[1]
        rs = [r for r in rp.rows if r["at"] <= end][-best[0]:]
        start = rs[0]["at"]
        # 连胜期间的数据
        kills = sum(r["kills"] for r in rs)
        deaths = sum(r["deaths"] for r in rs)
        assists = sum(r["assists"] for r in rs)
        kda = (kills + assists) / max(1, deaths)
        p.draw_text((M, 546), f"{start:%m 月 %d 日} 到 {end:%m 月 %d 日}，一路没输过",
                    26, 500, INK_SOFT)
        p.grid([
            (str(best[0]), "连", "连着赢", "", BLUE),
            (f"{kda:.2f}", "", "这波 KDA", f"{kills}/{deaths}/{assists}", INK),
            (str(len({r["champion"] for r in rs})), "个", "换了几个英雄", "", INK),
        ], top=620, row_h=250, value_size=72)

        p.rule(950)
        p.draw_text((M, 1004), "这一路你用了", 27, 700, INK)
        for i, r in enumerate(rs[:10]):
            x = M + (i % 5) * 224
            y = 1050 + (i // 5) * 220
            p.icon("hero", r["champion"], (x, y), 100)
            p.draw_text((x, y + 136), rp.hero_name(r["champion"]), 22, 500, MUTED)
            p.draw_text((x, y + 172), f"{r['kills']}/{r['deaths']}/{r['assists']}", 20, 600, INK_SOFT)

        p.rule(1530)
        p.draw_text((M, 1584), "连胜里用过的海克斯", 27, 700, INK)
        top_aug = Counter(a for r in rs for a in r["augments"]).most_common(4)
        for i, (aid, c) in enumerate(top_aug):
            y = 1636 + i * 92
            p.icon("augment", str(aid), (M, y), 68)
            p.draw_text((M + 86, y + 44), rp.aug_name(str(aid)), 26, 700, INK)
            p.draw_text((W - M, y + 44), f"{c} 次", 24, 700, BLUE, anchor="rs")

    p.rule(2010)
    p.draw_text((M, 2064), f"也有不顺的时候：最长连败 {worst[0]} 局"
                          + (f"（{worst[1]:%m 月 %d 日} 那阵）" if worst[1] else ""),
                28, 700, INK)
    p.draw_text((M, 2124), "输的时候别急着连开，歇一把往往就翻回来了", 24, 500, MUTED)
    p.footer(rp.span)
    return p


def page_prismatic(rp: Report, n, total, data, F) -> Page:
    total_a = sum(rp.rarity.values()) or 1
    multi = [r for r in rp.rows if sum(1 for a in r["augments"]
                                       if (data.augments.get(str(a)) or {}).get("rarity") == "prismatic") >= 2]
    most_prism = max((sum(1 for a in r["augments"]
                          if (data.augments.get(str(a)) or {}).get("rarity") == "prismatic")
                      for r in rp.rows), default=0)
    p = Page(n, total, "棱彩时刻", data, F)
    p.title([("一局两个以上", INK), ("棱彩", BLUE), ("的，有 ", INK), (str(len(multi)), BLUE), (" 局", INK)],
            y=456, size=58)

    if multi:
        wr = sum(r["win"] for r in multi) / len(multi)
        base = rp.agg["win_rate"]
        p.draw_text((M, 552), f"这些局胜率 {wr*100:.1f}%，{gap_phrase((wr-base)*100)}",
                    27, 500, INK_SOFT)

    # 稀有度构成
    for i, key in enumerate(("prismatic", "gold", "silver")):
        y = 640 + i * 108
        p.draw_text((M, y + 46), RARITY_CN[key], 32, 800, INK)
        p.d.rounded_rectangle([p.s(M + 160), p.s(y + 18), p.s(M + 160 + 560), p.s(y + 48)],
                              p.s(15), fill=(233, 239, 250))
        share = rp.rarity.get(key, 0) / total_a
        if 560 * share > 2:
            p.d.rounded_rectangle([p.s(M + 160), p.s(y + 18), p.s(M + 160 + 560 * share), p.s(y + 48)],
                                  p.s(15), fill=RARITY_COLOR[key])
        p.draw_text((W - M, y + 48), f"{share*100:.0f}%　{rp.rarity.get(key, 0)} 次", 26, 700, INK, anchor="rs")

    # 最欧的一局
    if most_prism:
        best_row = max(rp.rows, key=lambda r: (sum(1 for a in r["augments"]
                                                   if (data.augments.get(str(a)) or {}).get("rarity") == "prismatic"),
                                               r["win"]))
        p.rule(990)
        p.draw_text((M, 1044), f"最欧的一局：{most_prism} 个棱彩", 27, 700, INK)
        p.icon("hero", best_row["champion"], (M, 1090), 100)
        p.draw_text((M + 124, 1132), rp.hero_name(best_row["champion"]), 32, 800, INK)
        p.draw_text((M + 124, 1178), f"{best_row['at']:%m 月 %d 日}　"
                                     f"{best_row['kills']}/{best_row['deaths']}/{best_row['assists']}",
                    23, 500, MUTED)
        p.draw_text((W - M, 1132), "赢" if best_row["win"] else "输", 28, 800,
                    BLUE if best_row["win"] else (226, 96, 88), anchor="rs")
        # 那局的海克斯
        prism_ids = [a for a in best_row["augments"]
                     if (data.augments.get(str(a)) or {}).get("rarity") == "prismatic"]
        for j, aid in enumerate(prism_ids[:4]):
            p.icon("augment", str(aid), (M + 124 + j * 96, 1226), 80)

    # 棱彩跟谁最配：不只数个数，也要看拿棱彩的局赢没赢
    # 评分 = 棱彩局数 ×（棱彩局胜率 − 你整体胜率），至少 8 局棱彩局
    hero_prism = Counter()                       # 英雄 → 拿到棱彩的次数
    hero_pr_win = defaultdict(lambda: [0, 0])     # 英雄 → [棱彩局数, 胜场]
    for r in rp.rows:
        n_pr = sum(1 for a in r["augments"]
                   if (data.augments.get(str(a)) or {}).get("rarity") == "prismatic")
        if n_pr:
            hero_prism[r["champion"]] += n_pr
            hero_pr_win[r["champion"]][0] += 1
            hero_pr_win[r["champion"]][1] += int(r["win"])

    base = rp.agg["win_rate"]
    MIN_PR = 8
    pool = []
    for hid, (gpr, wpr) in hero_pr_win.items():
        wr_pr = wpr / max(1, gpr)
        pool.append((gpr * (wr_pr - base), hid, hero_prism[hid], gpr, wr_pr))
    pool = [s for s in pool if s[3] >= MIN_PR] or pool      # 局太少就放宽
    pool.sort(key=lambda s: -s[0])

    p.rule(1360)
    p.draw_text((M, 1414), "棱彩跟谁最配", 27, 700, INK)
    p.draw_text((M, 1456), f"拿棱彩的局里赢得多才算配（至少 {MIN_PR} 局棱彩局）", 20, 500, MUTED_L)
    for i, (_score, hid, cnt, gpr, wr_pr) in enumerate(pool[:4]):
        y = 1494 + i * 124
        p.icon("hero", hid, (M, y), 88)
        p.draw_text((M + 112, y + 30), rp.hero_name(hid), 29, 800, INK)
        p.draw_text((M + 112, y + 70), f"拿了 {cnt} 个棱彩 · {gpr} 局", 21, 500, MUTED)
        p.draw_text((W - M, y + 30), f"{wr_pr*100:.0f}%", 27, 900,
                    BLUE if wr_pr >= base else (226, 96, 88), anchor="rs")
        p.draw_text((W - M, y + 70), "棱彩局胜率", 20, 500, MUTED, anchor="rs")

    p.draw_text((M, 2040), f"一共拿到 {sum(rp.rarity.values()):,} 次海克斯，"
                          f"其中棱彩 {rp.rarity.get('prismatic', 0):,} 次", 24, 500, MUTED_L)
    p.footer(rp.span)
    return p


def page_records(rp: Report, n, total, data, F) -> Page:
    p = Page(n, total, "个人纪录", data, F)
    p.title([("这些单局数字，", INK), ("你还记得吗", BLUE)], y=456, size=66)
    recs = rp.records()
    # 两列排：14 项 → 7 行，每格 = 图标 + 项目 + 数值 + 出处
    col_w = (W - 2 * M) / 2
    row_h = 208
    for i, (label, value, note, hid) in enumerate(recs):
        col, row = i % 2, i // 2
        x = M + col * col_w
        y = 566 + row * row_h
        p.icon("hero", hid, (x, y), 86)
        p.draw_text((x + 100, y + 24), label, 22, 500, MUTED)
        p.draw_text((x + 100, y + 64), value, 40, 900, INK)
        p.draw_text((x + 100, y + 120), note, 20, 500, MUTED_L)
        if row < (len(recs) - 1) // 2:
            p.d.rectangle([p.s(x), p.s(y + 180), p.s(x + col_w - 36), p.s(y + 181)],
                          fill=(236, 241, 250))

    p.draw_text((M, 566 + 7 * row_h + 30),
                f"这 {len(recs)} 项里，你最想再来一次的是哪个？", 26, 500, MUTED)
    p.footer(rp.span)
    return p


def page_highlights(rp: Report, n, total, data, F) -> Page:
    p = Page(n, total, "高光", data, F)
    penta = [r for r in rp.rows if r["penta"]]
    quadra = sum(r["quadra"] for r in rp.rows)
    triple = sum(r.get("triple") or 0 for r in rp.rows)
    double = sum(r.get("double") or 0 for r in rp.rows)
    spree = max((r.get("spree") or 0 for r in rp.rows), default=0)

    p.title([("你拿到过 ", INK), (str(rp.agg["pentakills"]), BLUE), (" 次五杀", INK)], y=456, size=70)
    if penta:
        first, last = penta[0], penta[-1]
        p.draw_text((M, 548), f"第一次 {first['at']:%m 月 %d 日}（{rp.hero_name(first['champion'])}）"
                              f"，最近一次 {last['at']:%m 月 %d 日}（{rp.hero_name(last['champion'])}）",
                    25, 500, INK_SOFT)

    p.grid([
        (str(rp.agg["pentakills"]), "次", "五杀", "", BLUE),
        (str(quadra), "次", "四杀", "", INK),
        (str(triple), "次", "三杀", "", INK),
    ], top=620, row_h=250, value_size=72)

    # 五杀英雄墙（全部显示，最多两行 18 个；按五杀次数排）
    if penta:
        p.rule(940)
        penta_cnt = Counter()
        for r in penta:
            penta_cnt[r["champion"]] += r["penta"] or 1
        first_at = {}
        for r in penta:
            first_at.setdefault(r["champion"], r["at"])
        order = sorted(penta_cnt, key=lambda h: (-penta_cnt[h], first_at[h]))
        p.draw_text((M, 994), f"{len(penta_cnt)} 个英雄陪你拿过五杀", 27, 700, INK)
        for i, hid in enumerate(order[:18]):
            x = M + (i % 9) * 122
            y = 1046 + (i // 9) * 166
            p.icon("hero", hid, (x, y), 100)
            p.draw_text((x, y + 130), f"{penta_cnt[hid]} 次", 20, 500, MUTED)

    # 多杀总览
    p.rule(1450)
    p.draw_text((M, 1504), "连杀账本", 27, 700, INK)
    total_multi = double + triple + quadra + rp.agg["pentakills"]
    p.draw_text((M, 1560), f"双杀 {double}　·　三杀 {triple}　·　四杀 {quadra}　·　五杀 {rp.agg['pentakills']}",
                27, 600, INK)
    p.draw_text((M, 1620), f"一年下来 {total_multi} 次多杀，平均每 {rp.agg['games']/max(1,total_multi):.1f} 局一次",
                25, 500, MUTED)
    p.draw_text((M, 1682), f"单局最多连杀 {spree} 人", 25, 500, MUTED)

    # 五杀那天在玩什么
    if penta:
        p.rule(1770)
        p.draw_text((M, 1824), "五杀最多的月份", 27, 700, INK)
        months = Counter((r["at"].year, r["at"].month) for r in penta)
        (yy, mm), c = months.most_common(1)[0]
        p.draw_text((M, 1890), f"{yy} 年 {mm} 月　{c} 次五杀", 38, 900, BLUE)
    p.footer(rp.span)
    return p


def page_items(rp: Report, n, total, data, F) -> Page:
    p = Page(n, total, "装备", data, F)
    named = []
    for iid, cnt in rp.items.most_common(120):
        nm = str(data.item_meta(iid).get("name") or "")
        if nm and not nm.startswith("#"):
            named.append((iid, cnt, (data.item_meta(iid).get("price") or 0)))
    usable = [(iid, c) for iid, c, price in named if price >= 2000] or [(iid, c) for iid, c, _ in named]
    if not usable:
        usable = rp.items.most_common(5)
    top = usable[0]
    games = max(1, rp.agg["games"])

    p.title([("你最爱出的是 ", INK), (rp.item_name(top[0]), BLUE)], y=456, size=64)
    p.draw_text((M, 546), f"共出过 {len(named)} 种成装，它出现在 {top[1]} 局里"
                          f"（{top[1] / games * 100:.0f}% 的对局）", 27, 500, INK_SOFT)

    # ---- 1. Top 5 + 出现率进度条 ----
    for i, (iid, cnt) in enumerate(usable[:5]):
        y = 606 + i * 94
        p.icon("item", iid, (M, y), 70)
        p.draw_text((M + 88, y + 45), rp.item_name(iid), 28, 700, INK)
        w = 380 * (cnt / max(1, top[1]))
        p.d.rounded_rectangle([p.s(M + 330), p.s(y + 14), p.s(M + 330 + 380), p.s(y + 42)],
                              p.s(14), fill=(233, 239, 250))
        if w > 2:
            p.d.rounded_rectangle([p.s(M + 330), p.s(y + 14), p.s(M + 330 + w), p.s(y + 42)],
                                  p.s(14), fill=BLUE)
        p.draw_text((W - M, y + 43), f"{cnt}局　{cnt / games * 100:.0f}%", 23, 700, INK, anchor="rs")

    # ---- 2. 三件套 ----
    p.rule(1108)
    p.draw_text((M, 1164), "最常凑出来的三件套", 29, 700, INK)
    combos = rp.item_combos(3)
    if not combos:
        p.draw_text((M, 1228), "没有哪三件组合出现过两次以上", 26, 500, MUTED)
    for i, (ids, cnt) in enumerate(combos):
        y = 1214 + i * 116
        p.draw_text((M, y + 50), f"{i + 1}", 27, 900, MUTED_L)
        for j, iid in enumerate(ids[:3]):
            p.icon("item", iid, (M + 42 + j * 82, y), 70)
        names = " + ".join(rp.item_name(x) for x in ids[:3])   # 不截断，名字要完整
        # 名字长了就自动缩字号，不硬截
        fsz = 25
        while fsz > 17 and gen.tlen(p.d, names, p.F.get(fsz, 600)) > p.s(480):
            fsz -= 1
        p.draw_text((M + 310, y + 50), names, fsz, 600, INK)
        p.draw_text((W - M, y + 50), f"{cnt} 次", 27, 700, BLUE, anchor="rs")

    # ---- 3. 六神装 + 卖不卖鞋 ----
    p.rule(1610)
    dist = rp.item_count_dist()
    full = sum(c for k, c in dist if k >= 6)
    p.draw_text((M, 1666), f"{full} 局（{full / games * 100:.0f}%）把六个槽位出满", 29, 700, INK)

    base_y, top_y = 1850, 1730
    mxv = max((c for _, c in dist), default=1)
    bw = (W - 2 * M) / max(1, len(dist))
    for i, (k, c) in enumerate(dist):
        x = M + i * bw
        h = (base_y - top_y) * (c / mxv)
        p.d.rounded_rectangle([p.s(x + 12), p.s(base_y - h), p.s(x + bw - 12), p.s(base_y)],
                              p.s(7), fill=BLUE if k >= 6 else (198, 214, 244))
        p.draw_text((x + bw / 2, base_y + 30), f"{k}件", 21, 500, MUTED, anchor="ms")
        p.draw_text((x + bw / 2, base_y - h - 22), f"{c}", 20, 700, INK_SOFT, anchor="ms")

    # ---- 4. 留鞋还是卖鞋（海斗的经典抉择） ----
    keep, sell = rp.boot_choice()
    if keep + sell:
        card_y = 1950
        p.d.rounded_rectangle([p.s(M), p.s(card_y), p.s(W - M), p.s(card_y + 190)],
                              p.s(26), fill=(235, 241, 253))
        p.draw_text((M + 40, card_y + 54), "六神后，鞋留不留", 26, 700, BLUE)
        ratio = sell / max(1, keep + sell)
        bar_y, bar_w = card_y + 84, W - 2 * M - 80
        p.d.rounded_rectangle([p.s(M + 40), p.s(bar_y), p.s(M + 40 + bar_w), p.s(bar_y + 26)],
                              p.s(13), fill=(214, 224, 244))
        if bar_w * ratio > 2:
            p.d.rounded_rectangle([p.s(M + 40), p.s(bar_y), p.s(M + 40 + bar_w * ratio), p.s(bar_y + 26)],
                                  p.s(13), fill=BLUE)
        p.draw_text((M + 40, card_y + 152),
                    f"卖掉换第六件 {sell} 局（{ratio * 100:.0f}%）", 25, 700, INK)
        p.draw_text((W - M - 40, card_y + 152),
                    f"留着鞋 {keep} 局（{(1 - ratio) * 100:.0f}%）", 25, 500, MUTED, anchor="rs")

    p.draw_text((M, 2190), "饰品位固定是魄罗小吃，不计入装备数", 22, 500, MUTED_L)
    p.footer(rp.span)
    return p


def page_final(rp: Report, n, total, data, F, card: dict) -> Page:
    """年度档案：把这一年的里程碑、关键词、本命放在同一页。"""
    s = card["stats"]
    rows = rp.rows
    first, last = rows[0]["at"], rows[-1]["at"]
    day, day_cnt = rp.by_day.most_common(1)[0] if rp.by_day else (None, 0)
    best, worst = rp.streaks()
    penta = [r for r in rows if r["penta"]]
    partners = rp.partners
    hid = rp.main_hero or max(rp.heroes.items(), key=lambda kv: len(kv[1]))[0]

    p = Page(n, total, "年度档案", data, F)
    p.title([("这一年，关于", INK), ("你", BLUE), ("的一页", INK)], y=450, size=72)
    p.draw_text((M, 540), f"{first:%Y.%m.%d} — {last:%Y.%m.%d}　·　{first:%Y} 年",
                27, 500, MUTED)

    # ---- 三个大数字 ----
    p.rule(596)
    for i, (val, unit, label) in enumerate((
            (f"{s['games']:,}", "局", "海斗"),
            (f"{s['hours']}", "小时", "在嚎哭深渊"),
            (f"{s['win_rate'] * 100:.1f}", "%", "胜率"))):
        x = M + i * 380
        p.draw_text((x, 700), val, 82, 900, BLUE if i == 2 else INK)
        vw = gen.tlen(p.d, val, p.F.get(82, 900))
        gen.text(p.d, (p.s(x) + vw + p.s(8), p.s(700)), unit, p.F.get(28, 700), MUTED)
        p.draw_text((x, 752), label, 25, 500, MUTED)

    # ---- 里程碑 ----
    p.rule(800)
    p.draw_text((M, 858), "这一年的大事记", 29, 700, INK)
    miles = []
    if penta:
        miles.append(("第一次五杀", f"{penta[0]['at']:%m 月 %d 日}　{rp.hero_name(penta[0]['champion'])}", "好戏开始"))
    if day:
        miles.append(("最疯的一天", f"{day:%m 月 %d 日}　一天 {day_cnt} 局", f"那天胜率 "
                     f"{sum(r['win'] for r in rows if r['at'].date() == day) / day_cnt * 100:.0f}%"))
    if best[0]:
        miles.append(("最长连胜", f"{best[1]:%m 月 %d 日}　{best[0]} 连", "手气最顺的一段"))
    if partners:
        _pid, pname, pg, pw, _h = partners[0]
        miles.append(("开黑最多", f"{pname}　同队 {pg} 局", f"一起胜率 {pw / pg * 100:.0f}%"))
    if rp.augments:
        aid, rs = max(rp.augments.items(), key=lambda kv: len(kv[1]))
        miles.append(("最常用海克斯", f"{rp.aug_name(aid)}　{len(rs)} 次",
                      f"拿到时胜率 {sum(r['win'] for r in rs) / len(rs) * 100:.0f}%"))
    for i, (k, v, note) in enumerate(miles[:5]):
        y = 910 + i * 88
        p.draw_text((M, y + 34), k, 26, 700, MUTED)
        p.draw_text((M + 230, y + 34), v, 27, 700, INK)
        p.draw_text((W - M, y + 34), note, 23, 500, MUTED_L, anchor="rs")

    # ---- 关键词 ----
    p.rule(1380)
    p.draw_text((M, 1436), "这一年，你是", 29, 700, INK)
    tags = card.get("tags") or gen.derive_tags(card) or ["海斗常客"]
    x, y = M, 1486
    for tag in tags[:4]:
        w = gen.tlen(p.d, tag, p.F.get(29, 700)) + p.s(60)
        if x + w / p.scale > W - M:
            x, y = M, y + 88
        p.d.rounded_rectangle([p.s(x), p.s(y), p.s(x) + w, p.s(y + 68)], p.s(34), fill=BLUE)
        gen.text(p.d, (p.s(x) + w / 2, p.s(y + 42)), tag, p.F.get(29, 700), (255, 255, 255), anchor="ms")
        x += w / p.scale + 18

    # ---- 本命（卡片） ----
    card_y = 1626
    p.d.rounded_rectangle([p.s(M), p.s(card_y), p.s(W - M), p.s(card_y + 296)],
                          p.s(30), fill=(235, 241, 253))
    p.icon("hero", hid, (M + 36, card_y + 42), 212)
    hero_rs = rp.heroes[hid]
    p.draw_text((M + 290, card_y + 108), "本命英雄", 25, 700, BLUE)
    p.draw_text((M + 290, card_y + 178), rp.hero_name(hid), 52, 900, INK)
    p.draw_text((M + 290, card_y + 232), f"{len(hero_rs)} 局 · "
                                        f"胜率 {sum(r['win'] for r in hero_rs) / len(hero_rs) * 100:.0f}%",
                26, 500, MUTED)
    p.draw_text((W - M - 36, card_y + 120), f"{s['hours']} 小时", 30, 900, INK, anchor="rs")
    p.draw_text((W - M - 36, card_y + 156), "在嚎哭深渊", 22, 500, MUTED, anchor="rs")
    p.draw_text((W - M - 36, card_y + 216), f"{s['games']:,} 局", 30, 900, INK, anchor="rs")
    p.draw_text((W - M - 36, card_y + 252), "这一年", 22, 500, MUTED, anchor="rs")

    p.draw_text((M, 2000), "明年见。", 34, 700, BLUE)
    p.draw_text((M, 2066), f"这 {s['hours']} 小时，相当于 {s['hours'] / 24:.0f} 个整天。"
                          f"感谢这一年，下一局继续。", 26, 500, MUTED)
    p.draw_text((M, 2140), "数据：最近 1000 局海斗 · 来自英雄联盟客户端 · 仅供参考",
                22, 500, MUTED_L)
    p.footer(rp.span)
    return p


# ---------------------------------------------------------------- 主流程

def out_root() -> Path:
    """打包成 exe 后，输出放在 exe 旁边的 picture/；源码运行放 out/picture/。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "picture"
    return HERE / "out" / "picture"


def player_dir(base: Path, who: dict) -> Path:
    """picture 下面按「名字#编号」分文件夹，同名不同人也不会互相覆盖。"""
    name = f"{who.get('game_name') or '未知'}#{who.get('tag') or ''}"
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(". ") or "未知"
    # Windows 单个路径总长上限 260。名字太长时截断，否则保存会失败。
    if len(name) > 60:
        tag = f"#{who.get('tag')}" if who.get("tag") else ""
        keep = 60 - len(tag) - 3
        name = (name[:max(1, keep)] + "..." + tag) if tag else name[:60]
    return Path(base) / name


def build(puuid: str, who: dict, out: Path | None = None, width: int = W, limit: int = 4000,
          days: int | None = None, refresh: bool = False, log=print, progress=None) -> tuple[Path, int]:
    """拉数据 → 出 23 页 → 总览图。GUI 和命令行共用。

    days=None：不按天数过滤，直接用 SGP 给的最近 1000 局。
    报告的日期跨度取自实际数据，不会因为跨年而不准；
    限定天数反而会让「最近没怎么打」的用户拿到 0 局。
    """
    out = player_dir(out if out else out_root(), who)
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise R.LcuError(
            f"建不了输出目录：{out}\n\n"
            "可能是：\n"
            "· 程序放在没有写入权限的位置（如 C:\\Program Files）\n"
            "· 磁盘满了或路径太长\n\n"
            "建议把整个文件夹解压到桌面或 D 盘再试。", code="E15") from e

    def tick(pct: int, label: str = "") -> None:
        if progress:
            try:
                progress(max(0, min(100, int(pct))), label)
            except Exception:
                pass

    tick(4, "连接客户端")
    try:
        lcu = R.connect()
    except R.LcuError:
        lcu = None      # 客户端没开：用缓存的凭证继续
    R.LOG = log                      # 让数据层的进度也走同一个出口
    tick(8, "正在读取战绩…")

    def on_page(scanned: int) -> None:
        # 最多 1000 局，映射到 8 → 55
        tick(8 + min(47, scanned / 1000 * 47), f"已读取 {scanned} 局")

    games, base, scanned = R.fetch_sgp(lcu, puuid, days=days, max_games=limit,
                                       refresh=refresh, on_progress=on_page,
                                       on_stage=lambda msg: tick(8, msg))
    tick(58, "汇总数据")
    details = [R._to_detail(g) for g in games]
    if not details:
        if scanned == 0:
            # 一条对局都没返回：不是「没打海斗」，是根本没取到这个账号的战绩
            raise R.LcuError(
                "没取到这个号的战绩（扫了 0 局）。\n"
                "等半分钟或重开客户端再试；还不行把 ID 发出来。", code="E12")
        raise R.LcuError(
            f"扫了 {scanned} 局，里面没有海克斯大乱斗。\n"
            "（只算最近 1000 局里的海斗；打的是大乱斗/排位的话就是这样）",
            code="E13")
    agg = R.aggregate(details, puuid)
    data = gen.AramData(HERE / "data", HERE / "assets")
    card = R.build_card(agg, who, known_items=set(data._item_icons))
    rp = Report(agg, who, data)
    log(f"海斗 {agg['games']} 局 · {agg['hours']} 小时 · 胜率 {agg['win_rate']*100:.1f}%")
    tick(62, f"{agg['games']} 局，开始出图")

    scale = width / W
    F = gen.Fonts(scale)
    pages = [
        ("封面", lambda n, t: _cover(card, data, scale)),
        ("故事的开始", lambda n, t: page_start(rp, n, t, data, F)),
        ("总量", lambda n, t: page_totals(rp, n, t, data, F)),
        ("本命英雄", lambda n, t: page_main_hero(rp, n, t, data, F)),
        ("英雄池", lambda n, t: page_pool(rp, n, t, data, F)),
        ("海斗特产", lambda n, t: page_specialty(rp, n, t, data, F)),
        ("趣味习惯", lambda n, t: page_habits(rp, n, t, data, F)),
        ("胜率最高", lambda n, t: page_best_worst(rp, n, t, data, F, best=True)),
        ("胜率最低", lambda n, t: page_best_worst(rp, n, t, data, F, best=False)),
        ("走势", lambda n, t: page_trend(rp, n, t, data, F)),
        ("海克斯", lambda n, t: page_augments(rp, n, t, data, F)),
        ("海克斯胜率", lambda n, t: page_augment_wr(rp, n, t, data, F)),
        ("作息", lambda n, t: page_hours(rp, n, t, data, F)),
        ("时段胜率", lambda n, t: page_slots(rp, n, t, data, F)),
        ("月份", lambda n, t: page_months(rp, n, t, data, F)),
        ("最疯狂一天", lambda n, t: page_best_day(rp, n, t, data, F)),
        ("连胜", lambda n, t: page_streaks(rp, n, t, data, F)),
        ("棱彩", lambda n, t: page_prismatic(rp, n, t, data, F)),
        ("个人纪录", lambda n, t: page_records(rp, n, t, data, F)),
        ("高光", lambda n, t: page_highlights(rp, n, t, data, F)),
        ("开黑搭子", lambda n, t: page_partners(rp, n, t, data, F)),
        ("装备", lambda n, t: page_items(rp, n, t, data, F)),
        ("最后一页", lambda n, t: page_final(rp, n, t, data, F, card)),
    ]
    total = len(pages)
    files = []
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):          # 页数变了，旧页会残留
        try:
            old.unlink()
        except OSError:
            pass
    for i, (name, fn) in enumerate(pages, 1):
        img = fn(i, total)
        path = out / f"p{i:02d}-{name}.png"
        try:
            if isinstance(img, Image.Image):
                img.convert("RGB").save(path, quality=94)
            else:
                img.save(path)
        except OSError as e:
            raise R.LcuError(
                f"图片存不进去：{path.name}\n\n"
                "可能是磁盘满了、或目录没有写入权限。\n"
                f"（{e}）", code="E16") from e
        files.append(path)
        log(f"  {i:02d}/{total} {name}")
        tick(62 + 34 * i / total, f"{i}/{total} {name}")

    cols = 5
    thumb_w = 300
    thumb_h = round(thumb_w * H / W)
    rows = math.ceil(len(files) / cols)
    sheet = Image.new("RGB", (cols * (thumb_w + 24) + 24, rows * (thumb_h + 24) + 24), (255, 255, 255))
    for i, f in enumerate(files):
        im = Image.open(f).convert("RGB").resize((thumb_w, thumb_h), Image.LANCZOS)
        sheet.paste(im, (24 + (i % cols) * (thumb_w + 24), 24 + (i // cols) * (thumb_h + 24)))
    sheet.save(out / "00-总览.png", quality=92)
    tick(100, "完成")
    log(f"完成：{len(files)} 页 + 总览")
    return out, total


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="海斗年度总结 · 多页图片报告")
    ap.add_argument("--riot-id", help="名字#编号；不填就用客户端当前登录的账号")
    ap.add_argument("--days", type=int, default=None,
                    help="只统计最近 N 天（默认不限，直接用客户端给的最近 1000 局）")
    ap.add_argument("--limit", type=int, default=4000)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--width", type=int, default=W)
    a = ap.parse_args(argv)

    try:
        lcu = R.connect()
    except R.LcuError:
        lcu = None       # 客户端没开：用缓存凭证 + 缓存过的 ID
    if a.riot_id:
        who = R.resolve_riot_id(lcu, a.riot_id)
    elif lcu is not None:
        who = R.current_summoner(lcu)
    else:
        raise SystemExit("客户端没开，必须用 --riot-id 指定 ID（且这个 ID 以前查过）")
    print(f"账号：{who['game_name']}#{who['tag']}")
    out, total = build(who["puuid"], who, out=Path(a.out) if a.out else None, width=a.width,
                       limit=a.limit, days=a.days, refresh=a.refresh)
    print(f"输出目录：{out}")
    return 0


def _cover(card: dict, data: gen.AramData, scale: float):
    return gen.render(card, data, scale)


if __name__ == "__main__":
    sys.exit(main())
