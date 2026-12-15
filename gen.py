"""AramHex 年度总结卡片生成器。

把「逐局战报」聚合成的一张竖版分享卡，输出 PNG。

    python gen.py                        # 用 sample_stats.json 出图
    python gen.py --stats mine.json --out out/my.png

设计稿按 1284 × 2436 写，--width 可以整体等比缩放（发微信建议 1080 宽）。

数据来源上的分工（重要）：
  - 本文件只负责「聚合数字 → 排版成卡」，不认识任何对局接口。
  - 图标、英雄/装备/海克斯名字、稀有度、胜率基线，全部从 aramhex 开源仓库的
    lolhex/data/ 里读（locally 已内置 34MB 资产）。
  - 玩家自己的逐局战报不在开源仓库里，必须由 --stats 传进来。
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from branding import BRAND, CREDIT, CREDIT_IN_IMAGES, CREDIT_SIZE_IN_IMAGE

# ---------------------------------------------------------------- 画布与配色

W, H = 1284, 2436
M = 72                      # 正文左右边距
CARD_X0, CARD_X1 = 58, 1226  # 数据卡比正文略宽

INK = (21, 28, 46)          # 主文字
INK_SOFT = (57, 67, 90)     # 副文字
MUTED = (138, 147, 168)     # 说明文字
MUTED_LIGHT = (169, 178, 199)
MUTED_SUB = (169, 178, 199)
BLUE = (59, 110, 240)       # 品牌蓝
LINE = (220, 228, 246)
BG_TOP = (238, 242, 251)
BG_BOTTOM = (248, 250, 254)

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\msyhl.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]


# ---------------------------------------------------------------- 文字工具

class Fonts:
    """可变字体按 wght 取字重；普通 ttc 只有一套字重，多回退到粗体文件。"""

    def __init__(self, scale: float):
        self.scale = scale
        self._cache: dict[tuple[int, int], ImageFont.FreeTypeFont] = {}
        self.regular = next((p for p in FONT_CANDIDATES if Path(p).is_file()), None)
        bold = r"C:\Windows\Fonts\msyhbd.ttc"
        self.bold_path = bold if (Path(bold).is_file() and self.regular and "VF" not in self.regular) else self.regular
        # 找不到中文字体不直接崩（英文系统/精简系统上很常见），
        # 用 PIL 自带字体先跑，中文会变方块，但至少不会报错退出。
        self.fallback = self.regular is None

    def get(self, size: float, weight: int = 400) -> ImageFont.FreeTypeFont:
        px = max(6, round(size * self.scale))
        key = (px, weight)
        if key not in self._cache:
            if self.fallback:
                f = ImageFont.load_default()
            else:
                path = self.regular if weight < 600 else self.bold_path
                f = ImageFont.truetype(path, px)
                if "VF" in path:                      # Noto Sans SC 可变字体
                    try:
                        f.set_variation_by_axes([weight])
                    except Exception:
                        pass
            self._cache[key] = f
        return self._cache[key]


def tlen(draw: ImageDraw.ImageDraw, text: str, font) -> float:
    return draw.textlength(text, font=font)


def text(draw, xy, s, font, fill, anchor="ls", tracking=0.0):
    """tracking>0 时按字加字距（标题、页眉用）。"""
    if not s:
        return
    if not tracking:
        draw.text(xy, s, font=font, fill=fill, anchor=anchor)
        return
    total = tlen(draw, s, font) + tracking * (len(s) - 1)
    x = xy[0] - (total if anchor[0] == "r" else total / 2 if anchor[0] == "m" else 0)
    for ch in s:
        draw.text((x, xy[1]), ch, font=font, fill=fill, anchor="l" + anchor[1])
        x += tlen(draw, ch, font) + tracking


def fit(draw, s, make_font, max_w, weight=800, start=176, floor=60):
    """把一行字缩到 max_w 以内。"""
    size = start
    while size > floor:
        f = make_font(size, weight)
        if tlen(draw, s, f) <= max_w:
            return f
        size -= 4
    return make_font(floor, weight)


# ---------------------------------------------------------------- aramhex 资产

class AramData:
    """只读 aramhex 开源仓库的 lolhex/data/，找不到就降级（没有图标也能出图）。"""

    def __init__(self, data_dir: Path, cache_dir: Path):
        self.dir = data_dir
        self.cache = Path(os.environ.get("ARAMHEX_IMG_CACHE") or cache_dir)
        self.cache.mkdir(parents=True, exist_ok=True)
        self._aug_cache: dict[str, Image.Image | None] = {}
        self.heroes = self._json("bundled/heroes.json", {})
        self.augments = self._json("bundled/augments.json", {})
        self.static = self._json("static_bundled.json", {})
        self._hero_icons = (self._json("hero_icons.json", {}) or {}).get("icons", {})
        self._client_icons = (self._json("client_icons.json", {}) or {}).get("icons", {})
        self._item_icons = ((self._json("item_icons.json", {}) or {}).get("icons", {}) or {}).get("item", {})
        self._item_extra = self._json("item_names_extra.json", {}) or {}

    def _json(self, rel, default):
        p = self.dir / rel
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return default

    # -- 元数据

    def hero_meta(self, hid: str) -> dict:
        meta = dict(self.static.get("heroes", {}).get(str(hid)) or {})
        meta.update({k: v for k, v in (self.heroes.get(str(hid)) or {}).items() if k not in meta})
        return meta

    def item_meta(self, iid: str) -> dict:
        meta = dict(self.static.get("items", {}).get(str(iid)) or {})
        extra = self._item_extra.get(str(iid))
        if extra and not str(meta.get("name") or "").strip():
            meta["name"] = extra          # 腾讯表里没有的（如魔切、魄罗小吃）
        return meta

    def augment_meta(self, aid: str) -> dict:
        meta = dict(self.static.get("augments", {}).get(str(aid)) or {})
        meta.update(self.augments.get(str(aid)) or {})
        return meta

    # -- 图标（返回 RGBA 或 None）

    def _b64(self, blob) -> Image.Image | None:
        try:
            return Image.open(io.BytesIO(base64.b64decode(blob))).convert("RGBA")
        except Exception:
            return None

    def hero_icon(self, hid: str) -> Image.Image | None:
        alias = self.hero_meta(hid).get("alias")
        if alias and alias in self._hero_icons:      # 120px，优先
            return self._b64(self._hero_icons[alias])
        if str(hid) in self._client_icons:           # 64px，备用
            return self._b64(self._client_icons[str(hid)])
        return None

    def item_icon(self, iid: str) -> Image.Image | None:
        if str(iid) in self._item_icons:
            return self._b64(self._item_icons[str(iid)])
        return None

    def augment_icon(self, aid: str) -> Image.Image | None:
        """海克斯图标。

        优先用内置的彩色大图 `data/augment_icons/{id}.png`（Riot CommunityDragon，256×256）；
        没有才退回腾讯的 `_small` 符文小图（白色线稿，放在浅色背景上几乎看不见）。
        """
        key = str(aid)
        if key in self._aug_cache:
            return self._aug_cache[key]
        pic = None
        p = self.dir / "augment_icons" / f"{key}.png"
        if p.is_file():
            try:
                pic = Image.open(p).convert("RGBA")
            except Exception:
                pic = None
        if pic is None:
            pic = self._augment_icon_remote(key)
        self._aug_cache[key] = pic
        return pic

    def _augment_icon_remote(self, aid: str) -> Image.Image | None:
        """兜底：按 static_bundled.json 里的官方地址取一次并缓存。"""
        url = self.augment_meta(aid).get("icon")
        if not url:
            return None
        cached = self.cache / f"augment-{aid}.png"
        if not cached.is_file():
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "aramhex-annual/1"})
                with urllib.request.urlopen(req, timeout=12) as r:
                    cached.write_bytes(r.read())
            except Exception:
                return None
        try:
            return Image.open(cached).convert("RGBA")
        except Exception:
            return None


# ---------------------------------------------------------------- 图像工具

def cover(img: Image.Image, size: int) -> Image.Image:
    """等比裁成正方形（居中）。"""
    w, h = img.size
    side = min(w, h)
    img = img.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
    return img.resize((size, size), Image.LANCZOS)


def cover_to(img: Image.Image, width: int, height: int) -> Image.Image:
    """等比铺满 width×height（居中裁切），用于封面整幅出血。"""
    src_w, src_h = img.size
    k = max(width / src_w, height / src_h)
    span_w, span_h = round(src_w * k), round(src_h * k)
    img = img.resize((span_w, span_h), Image.LANCZOS)
    left, top = (span_w - width) // 2, (span_h - height) // 2
    return img.crop((left, top, left + width, top + height))


def rounded_square(img: Image.Image, size: int, radius: int) -> Image.Image:
    out = cover(img, size)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius, fill=255)
    out.putalpha(mask)
    return out


def circled(img: Image.Image, size: int, ring: tuple[int, int, int] = (198, 160, 82), ring_w: int = 4) -> Image.Image:
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    inner = cover(img, size - ring_w * 2)
    mask = Image.new("L", inner.size, 0)
    ImageDraw.Draw(mask).ellipse([0, 0, inner.size[0] - 1, inner.size[1] - 1], fill=255)
    inner.putalpha(mask)
    out.alpha_composite(inner, (ring_w, ring_w))
    ImageDraw.Draw(out).ellipse([0, 0, size - 1, size - 1], outline=ring, width=ring_w)
    return out


def placeholder(size: int, label: str, font, radius: int | None = None) -> Image.Image:
    out = Image.new("RGBA", (size, size), (226, 232, 246, 255))
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    if radius is None:
        d.ellipse([0, 0, size - 1, size - 1], fill=255)
    else:
        d.rounded_rectangle([0, 0, size - 1, size - 1], radius, fill=255)
    out.putalpha(mask)
    ImageDraw.Draw(out).text((size / 2, size / 2), (label or "?")[:1], font=font, fill=(150, 160, 182, 255), anchor="mm")
    return out


def vgradient(size, top, bottom) -> Image.Image:
    g = Image.new("RGB", (1, size[1]))
    d = ImageDraw.Draw(g)
    for y in range(size[1]):
        t = y / max(1, size[1] - 1)
        d.point((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)))
    return g.resize(size, Image.BILINEAR)


def soft_shadow(canvas, box, radius, spread=26, alpha=30, dy=14):
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(
        [box[0], box[1] + dy, box[2], box[3] + dy], radius, fill=(23, 43, 99, alpha))
    canvas.alpha_composite(layer.filter(ImageFilter.GaussianBlur(spread)))


# ---------------------------------------------------------------- 文案推导

def derive_archetype(card: dict) -> str:
    """给玩家一个称号。

    看两类指标：
      1. 相对同局其他人的（伤害/承伤/治疗/参团/死亡）
      2. 行为特征（五杀、连胜、英雄池、越打越强、深夜、开黑……）
    每个称号算一个「突出度」（>=1 才算数），取最高的；都不突出就是均衡型选手。
    """
    s = card.get("stats") or {}
    rel = card.get("relative") or {}
    games = max(1, s.get("games") or 0)

    def up(v):        # 只取正数：不如别人的那项不参与该称号
        return max(0.0, v)

    # 每个称号带一个最小局数门槛，避免「打了 1 局就说你英雄池深」这类笑话
    scores = {
        # ---- 相对同局的强度 ----
        "输出型射手":       (up(rel.get("damage_vs_lobby", 0)) / 0.08, 5),
        "前排铁壁":         (up(rel.get("damage_taken_vs_lobby", 0)) / 0.10, 5),
        "团队奶妈":         (up(rel.get("healing_vs_lobby", 0)) / 0.15, 5),
        "团战发动机":       (up(rel.get("kill_participation_vs_lobby", 0)) / 0.10, 5),
        "保命大师":         (up(-rel.get("deaths_vs_lobby", 0)) / 0.06, 5),
        "亡命之徒":         (up(rel.get("deaths_vs_lobby", 0)) / 0.08, 5),
        # ---- 行为特征 ----
        "五杀收割机":       ((s.get("pentakills") or 0) / games / 0.012, 30),
        "连胜之王":         ((s.get("longest_streak") or 0) / 10, 10),
        "英雄池深不见底":   ((s.get("champions_used") or 0) / games / 0.13, 30),
        "越打越强":         (up((s.get("second_half_win_rate") or 0)
                                 - (s.get("first_half_win_rate") or 0)) / 0.04, 20),
        "常胜将军":         (up((s.get("win_rate") or 0) - 0.52) / 0.03, 20),
        "深夜战神":         ((s.get("late_night_games") or 0) / games / 0.12, 20),
        "开黑专业户":       ((s.get("party_share") or 0) / 0.7, 20),
        "单英雄专精":       ((s.get("main_hero_share") or 0) / 0.20, 20),
        "KDA 之王":         (up((s.get("kda") or 0) - 4.0) / 0.8, 10),
    }
    # 局数不够的称号直接评为 0 分
    scored = {k: (v if games >= need else 0.0) for k, (v, need) in scores.items()}
    name, score = max(scored.items(), key=lambda kv: kv[1])
    return name if score >= 1.0 else "均衡型选手"


def derive_subtitle(rel: dict) -> str:
    parts = []
    dmg = rel.get("damage_vs_lobby", 0)
    deaths = rel.get("deaths_vs_lobby", 0)
    taken = rel.get("damage_taken_vs_lobby", 0)
    heal = rel.get("healing_vs_lobby", 0)
    if abs(dmg) >= 0.02:
        parts.append(f"{'多' if dmg > 0 else '少'}打 {abs(dmg) * 100:.0f}% 伤害")
    if abs(deaths) >= 0.02:
        parts.append(f"{'多' if deaths > 0 else '少'}死 {abs(deaths) * 100:.0f}%")
    if len(parts) < 2 and abs(taken) >= 0.02:
        parts.append(f"{'多' if taken > 0 else '少'}扛 {abs(taken) * 100:.0f}% 伤害")
    if len(parts) < 2 and abs(heal) >= 0.02:
        parts.append(f"{'多' if heal > 0 else '少'}奶 {abs(heal) * 100:.0f}%")
    return ("比同局的人" + "、".join(parts)) if parts else "这一年，你把大乱斗玩明白了"


def derive_tags(card: dict) -> list[str]:
    """优先级从高到低，最多 4 个；数据不够的特征自动跳过。"""
    s, rel = card["stats"], card.get("relative") or {}
    pool: list[tuple[str, bool]] = [
        ("五杀收割机", (s.get("pentakills") or 0) >= 10),
        ("英雄池深不见底", (s.get("champions_used") or 0) / max(1, s.get("games", 1)) >= 0.09),
        ("越打越强", (s.get("second_half_win_rate") or 0) - (s.get("first_half_win_rate") or 0) >= 0.02),
        ("有固定开黑搭子", (s.get("duo_share") or 0) >= 0.4),
        ("稳如老狗", (s.get("win_rate") or 0) >= 0.55),
        ("团战发动机", rel.get("kill_participation_vs_lobby", 0) >= 0.10),
        ("保命大师", rel.get("deaths_vs_lobby", 0) <= -0.12),
        ("铁血前排", rel.get("damage_taken_vs_lobby", 0) >= 0.15),
        ("隐形输出", rel.get("damage_vs_lobby", 0) <= -0.10),
        ("深夜战神", (s.get("late_night_games") or 0) >= 40),
    ]
    tags = [t for t, ok in pool if ok][:4]
    return tags or ["海斗常客"]


# ---------------------------------------------------------------- 主渲染

def render(card: dict, data: AramData, scale: float = 1.0) -> Image.Image:
    w, h = round(W * scale), round(H * scale)
    F = Fonts(scale)
    img = vgradient((w, h), BG_TOP, BG_BOTTOM).convert("RGBA")
    d = ImageDraw.Draw(img)

    def S(v):        # 设计稿坐标 → 实际像素
        return v * scale

    # ---- 顶部氛围层：本命英雄头像放大、模糊、淡化，当作封面底图（整幅出血）
    hero_hid = next((x["id"] for x in card.get("highlights", []) if x.get("kind") == "hero"), None)
    splash = data.hero_icon(hero_hid) if hero_hid else None
    if splash is not None:
        veil = round(S(1020))
        big = cover_to(splash, w, veil).filter(ImageFilter.GaussianBlur(S(9)))
        # 先蒙一层白再铺，保持参考图那种“淡彩”、不用白块盖掉
        big = Image.alpha_composite(big, Image.new("RGBA", big.size, (255, 255, 255, 122)))
        # 先做 1px 宽的竖向渐变再拉伸，别逐像素往整幅图上点
        ramp = Image.new("L", (1, veil), 0)
        top, span = S(360), max(1.0, S(640))
        for y in range(veil):
            t = min(1.0, max(0.0, (y - top) / span))
            ramp.putpixel((0, y), round(255 * (1 - t) ** 1.35 * 0.42))
        layer = Image.new("RGBA", (w, veil), (0, 0, 0, 0))
        layer.paste(big, (0, 0))
        layer.putalpha(ramp.resize((w, veil), Image.BILINEAR))
        img.alpha_composite(layer, (0, 0))

    # ---- 装饰：右下淡蓝圆环（先画，内容盖在上面）
    d = ImageDraw.Draw(img)
    d.ellipse([S(W - 560), S(1900), S(W + 320), S(2780)], fill=(237, 243, 253))
    d.ellipse([S(W - 500), S(1960), S(W + 260), S(2720)], fill=(244, 248, 254))

    season = card.get("season") or {}
    player = card.get("player") or {}
    s = card.get("stats") or {}
    hl = card.get("highlights") or []

    # ---- 页眉
    if season.get("page"):
        text(d, (S(M), S(74)), season["page"], F.get(28, 500), MUTED_LIGHT, tracking=S(1))

    # ---- 赛季行 + 分隔线
    y = S(852)
    text(d, (S(M), y), season.get("label", ""), F.get(33, 700), (36, 59, 107), tracking=S(0.5))
    if s.get("games"):
        text(d, (S(W - M), y), f"{s['games']:,} 局总结", F.get(33, 700), BLUE, anchor="rs")
    d.rectangle([S(M), y + S(28), S(W - M), y + S(30)], fill=LINE)

    # ---- 玩家名（太长就缩字号，不能画出图外）----
    y = S(1010)
    name = player.get("name", "") or ""
    name_font = fit(d, name, F.get, S(W - M * 2), weight=700, start=46, floor=24)
    text(d, (S(M), y), name, name_font, INK)

    # ---- 称号（自动缩放到版心宽度）
    arche = player.get("archetype") or derive_archetype(card)
    big_font = fit(d, arche, F.get, S(W - M * 2), weight=900, start=176, floor=88)
    text(d, (S(M - 4), S(1216)), arche, big_font, BLUE)

    # ---- 副标题
    subtitle = player.get("subtitle") or derive_subtitle(card.get("relative") or {})
    text(d, (S(M), S(1300)), subtitle, F.get(37, 500), INK_SOFT)

    # ---- 数据卡
    top, bottom = S(1362), S(1846)
    soft_shadow(img, (S(CARD_X0), top, S(CARD_X1), bottom), S(40))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([S(CARD_X0), top, S(CARD_X1), bottom], S(40), fill=(255, 255, 255))

    cells = [
        (f"{s.get('games', 0):,}", "局", f"{s.get('hours', 0):.0f} 小时", BLUE),
        (f"{(s.get('win_rate') or 0) * 100:.1f}", "%",
         f"赢 {s.get('wins', 0):,} 局" if s.get("wins") is not None else "", BLUE),
        (f"{s['mmr']:,}", "", f"{s.get('tier', '')} · 前 {(s.get('top_percentile') or 0) * 100:.0f}%", BLUE)
        if s.get("mmr") is not None else
        (f"{s.get('champions_used', 0)}", "个", "用过的英雄", BLUE),
        (f"{(s.get('kda') or 0):.2f}", "",
         f"{s.get('kills', 0):g}/{s.get('deaths', 0):g}/{s.get('assists', 0):g}", INK),
        (f"{s.get('pentakills', 0)}", "次", f"四杀 {s.get('quadrakills', 0)} 次", INK),
        (f"{s.get('longest_streak', 0)}", "连", f"{s.get('longest_streak_date', '')}", INK),
    ]
    labels = ["对局", "胜率", "隐藏分" if s.get("mmr") is not None else "英雄池", "KDA", "五杀", "最长连胜"]
    col_w = (CARD_X1 - CARD_X0) / 3
    row_h = (1846 - 1362) / 2
    for i, (label, (val, unit, sub, color)) in enumerate(zip(labels, cells)):
        cx = CARD_X0 + col_w * (i % 3)
        cy = 1362 + row_h * (i // 3)
        px, py = S(cx + 36), S(cy)
        text(d, (px, py + S(52)), label, F.get(29, 500), MUTED)
        vf = F.get(66, 800)
        text(d, (px, py + S(140)), val, vf, color)
        if unit:
            text(d, (px + tlen(d, val, vf) + S(10), py + S(140)), unit, F.get(30, 700), color)
        if sub:
            text(d, (px, py + S(196)), sub, F.get(27, 500), MUTED_LIGHT)
    d = ImageDraw.Draw(img)
    for i in (1, 2):
        d.rectangle([S(CARD_X0 + col_w * i), top + S(40), S(CARD_X0 + col_w * i) + max(1, S(1.4)),
                     bottom - S(40)], fill=LINE)
    d.rectangle([S(CARD_X0 + 36), S(1362 + row_h), S(CARD_X1 - 36), S(1362 + row_h) + max(1, S(1.4))], fill=LINE)

    # ---- 三个高光（本命 / 装备 / 最常拿）
    hy = S(1896)
    icon_size = round(S(96))
    col_w = (W - M * 2) / 3
    for i, item in enumerate(hl[:3]):
        x = S(M + col_w * i)
        kind = item.get("kind")
        if kind == "hero":
            art = data.hero_icon(item["id"])
            pic = rounded_square(art, icon_size, round(S(26))) if art else placeholder(icon_size, item.get("name", "?"), F.get(40, 700), round(S(26)))
            name = item.get("name") or data.hero_meta(item["id"]).get("name") or ""
        elif kind == "item":
            art = data.item_icon(item["id"])
            pic = rounded_square(art, icon_size, round(S(26))) if art else placeholder(icon_size, item.get("name", "?"), F.get(40, 700), round(S(26)))
            name = item.get("name") or data.item_meta(item["id"]).get("name") or ""
        else:
            art = data.augment_icon(item["id"])
            pic = circled(art, icon_size, ring_w=max(2, round(S(4)))) if art else placeholder(icon_size, item.get("name", "?"), F.get(40, 700))
            name = item.get("name") or data.augment_meta(item["id"]).get("name") or ""
        img.alpha_composite(pic, (round(x), round(hy)))
        tx = x + S(118)
        text(d, (tx, hy + S(28)), item.get("label", ""), F.get(26, 500), MUTED)
        text(d, (tx, hy + S(66), ), name, F.get(35, 700), INK)
        text(d, (tx, hy + S(108)), item.get("detail", ""), F.get(26, 500), MUTED)

    # ---- 标签
    tags = card.get("tags") or derive_tags(card)
    ty, tx = S(2072), S(M)
    pill_f = F.get(31, 700)
    for tag in tags[:4]:
        pw = tlen(d, tag, pill_f) + S(70)
        if tx + pw > S(W - M):
            tx, ty = S(M), ty + S(94)
        d.rounded_rectangle([tx, ty, tx + pw, ty + S(74)], S(37), fill=BLUE)
        text(d, (tx + pw / 2, ty + S(46)), tag, pill_f, (255, 255, 255), anchor="ms")
        tx += pw + S(20)

    # ---- 页脚
    fy = S(2352)
    brand = season.get("brand") or BRAND
    text(d, (S(M), fy), brand, F.get(33, 900), INK, tracking=S(6))
    bx = S(M) + tlen(d, brand, F.get(33, 900)) + S(6) * (len(brand) - 1)
    text(d, (bx + S(30), fy), f"{season.get('range', '')} · {season.get('mode', '')}", F.get(29, 500), MUTED)
    if CREDIT and CREDIT_IN_IMAGES:
        # 弱化处理：和小字同色、不加粗、右对齐，看到就行不抢戏
        text(d, (S(W - M), fy), CREDIT, F.get(CREDIT_SIZE_IN_IMAGE, 500), MUTED, anchor="rs")

    return img.convert("RGB")


def _below_mask(w, h, y_from) -> Image.Image:
    """装饰圆只出现在这个高度以下，别把标签压住。"""
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rectangle([0, y_from, w, h], fill=255)
    return m


def main(argv=None) -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="AramHex 年度总结卡片生成器")
    ap.add_argument("--stats", default=str(here / "sample_stats.json"))
    ap.add_argument("--data", default=str(here / "data"),
                    help="aramhex 的 lolhex/data 目录（默认用本工程内置的那份）")
    ap.add_argument("--out", default=str(here / "out" / "annual-2026.png"))
    ap.add_argument("--width", type=int, default=W, help="输出宽度，默认 1284")
    args = ap.parse_args(argv)

    card = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    data = AramData(Path(args.data), here / "assets")
    scale = args.width / W
    img = render(card, data, scale)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    print(f"已生成 {out}  {img.width}×{img.height}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
