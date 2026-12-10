"""Текст -> страницы тетради в SVG (и PNG/PDF), почерком из профиля."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field, asdict
import numpy as np
import cv2
from PIL import Image

from .imgproc import polys_to_path, fill_polys
from .profile import Profile

FALLBACK = {"ё": "е", "Ё": "Е", "«": '"', "»": '"', "“": '"', "”": '"', "„": '"',
            "—": "–", "–": "-", "‑": "-", "’": "'", "‘": "'", "…": "...", "№": "N",
            "\t": " "}


@dataclass
class Settings:
    page_w: float = 165.0          # мм (школьная тетрадь ~165x205)
    page_h: float = 205.0
    paper: str = "клетка"          # клетка | линейка | чистый
    cell: float = 5.0              # размер клетки, мм
    ruling: float = 8.0            # шаг линейки, мм
    line_cells: int = 2            # строка каждые N клеток
    margin_side: str = "справа"    # справа | слева | нет
    margin_w: float = 20.0         # расстояние от края до красной линии полей
    top: float = 10.0
    bottom: float = 8.0
    pad: float = 4.0               # отступ от края без полей
    xheight: float = 3.0           # высота строчных букв, мм
    letter_spacing: float = 0.15   # между буквами (в долях высоты строчных)
    word_spacing: float = 1.0      # между словами (в долях высоты строчных)
    slant: float = 0.0             # доп. наклон, градусы (+ вправо)
    messiness: float = 1.0         # «живость»: 0 — ровно, 2 — небрежно
    ligatures: float = 0.9         # вероятность брать слоги/связки из тетради
    indent: float = 10.0           # красная строка, мм
    ink: str = "#1b2a80"
    draw_paper: bool = True
    seed: int = 0

    def to_dict(self):
        return asdict(self)


@dataclass
class Inst:
    polys: list
    opacity: float


@dataclass
class Page:
    settings: Settings
    items: list = field(default_factory=list)   # список Inst


class Renderer:
    def __init__(self, profile: Profile, settings: Settings):
        self.p = profile
        self.s = settings
        self.rng = random.Random(settings.seed or None)
        self.missing: set[str] = set()
        self._last: dict[str, int] = {}
        self.maxlen = profile.max_key_len()

    # ------------------------------------------------------------ глифы
    def _pick(self, key):
        lst = self.p.glyphs[key]
        if len(lst) == 1:
            return lst[0]
        last = self._last.get(key, -1)
        i = self.rng.randrange(len(lst))
        if i == last:
            i = (i + 1 + self.rng.randrange(len(lst) - 1)) % len(lst)
        self._last[key] = i
        return lst[i]

    def _word_glyphs(self, word: str):
        out, i = [], 0
        while i < len(word):
            got = None
            if self.s.ligatures > 0:
                for L in range(min(self.maxlen, len(word) - i), 1, -1):
                    k = word[i:i + L]
                    if k in self.p.glyphs and self.rng.random() < self.s.ligatures:
                        got = k
                        break
            if got is None:
                ch = word[i]
                k = ch if ch in self.p.glyphs else FALLBACK.get(ch)
                if k and all(c in self.p.glyphs for c in k) and k not in self.p.glyphs and len(k) > 1:
                    for c in k:
                        out.append(self._pick(c))
                    i += 1
                    continue
                if not k or k not in self.p.glyphs:
                    self.missing.add(ch)
                    out.append(None)
                    i += 1
                    continue
                got = k
                i += 1
            else:
                i += len(got)
            out.append(self._pick(got))
        return out

    def _jit(self, sigma):
        return self.rng.gauss(0, sigma * self.s.messiness)

    def _word_width(self, glyphs, sizes):
        s = self.s
        w = 0.0
        for g, k in zip(glyphs, sizes):
            gw = g.w if g is not None else 0.6
            w += gw * s.xheight * k + s.letter_spacing * s.xheight
        return max(0.0, w - s.letter_spacing * s.xheight)

    # ------------------------------------------------------------ строки
    def _baselines(self):
        s = self.s
        if s.paper == "клетка":
            step = s.cell * max(1, s.line_cells)
            y = math.ceil((s.top + s.xheight * 1.6) / s.cell) * s.cell
        elif s.paper == "линейка":
            step = s.ruling
            y = math.ceil((s.top + s.xheight * 1.6) / s.ruling) * s.ruling
        else:
            step = s.xheight * 3.2
            y = s.top + s.xheight * 1.8
        ys = []
        while y <= s.page_h - s.bottom - s.xheight * 0.6:
            ys.append(y)
            y += step
        return ys

    def _x_range(self):
        s = self.s
        if s.margin_side == "справа":
            return s.pad, s.page_w - s.margin_w - 2.0
        if s.margin_side == "слева":
            return s.margin_w + 2.0, s.page_w - s.pad
        return s.pad, s.page_w - s.pad

    # ------------------------------------------------------------ вёрстка
    def render(self, text: str) -> list[Page]:
        s = self.s
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        paragraphs = text.split("\n")
        baselines = self._baselines()
        if not baselines:
            raise ValueError("На странице не помещается ни одной строки — проверьте поля.")
        xl, xr = self._x_range()
        pages = [Page(s)]
        li = 0
        line_state = None

        def new_line():
            nonlocal li, line_state
            if li >= len(baselines):
                pages.append(Page(s))
                li = 0
            y = baselines[li]
            li += 1
            line_state = dict(y=y, slope=self._jit(0.006), amp=abs(self._jit(0.07)) * s.xheight,
                              period=self.rng.uniform(35, 80), ph=self.rng.uniform(0, 6.28),
                              x0=xl + abs(self._jit(0.4)))
            return line_state

        for para in paragraphs:
            words = para.split()
            if not words:
                if line_state is not None:
                    new_line()          # пустая строка = пропуск строки
                    line_state["x"] = xl
                continue
            st = new_line()
            x = st["x0"] + s.indent
            for word in words:
                glyphs = self._word_glyphs(word)
                sizes = [1 + self._jit(0.035) for _ in glyphs]
                ww = self._word_width(glyphs, sizes)
                if x + ww > xr and x > st["x0"] + s.indent + 0.1 and x > st["x0"] + 0.1:
                    st = new_line()
                    x = st["x0"]
                if ww > xr - st["x0"]:
                    # очень длинное слово — переносим побуквенно
                    for g, k in zip(glyphs, sizes):
                        gw = (g.w if g else 0.6) * s.xheight * k
                        if x + gw > xr:
                            st = new_line()
                            x = st["x0"]
                        x = self._place(pages[-1], st, [g], [k], x)
                else:
                    x = self._place(pages[-1], st, glyphs, sizes, x)
                x += s.word_spacing * s.xheight * (1 + self._jit(0.15))
        return pages

    def _place(self, page, st, glyphs, sizes, x):
        s = self.s
        opacity = min(1.0, max(0.75, 0.94 + self._jit(0.03)))
        wdy = self._jit(0.05) * s.xheight
        polys_all = []
        for g, k in zip(glyphs, sizes):
            if g is None:
                x += 0.6 * s.xheight + s.letter_spacing * s.xheight
                continue
            sc = s.xheight * k
            ang = math.radians(self._jit(1.2))
            sh = math.tan(math.radians(s.slant + self._jit(1.0)))
            dx = x - st["x0"]
            y = (st["y"] + st["slope"] * dx + st["amp"] * math.sin(dx / st["period"] * 6.283 + st["ph"])
                 + wdy + self._jit(0.03) * s.xheight)
            ca, sa = math.cos(ang), math.sin(ang)
            for p in g.polys:
                px = p[:, 0] * sc
                py = p[:, 1] * sc
                px = px - py * sh
                rx = px * ca - py * sa
                ry = px * sa + py * ca
                polys_all.append(np.stack([rx + x, ry + y], 1).astype(np.float32))
            x += g.w * sc + s.letter_spacing * s.xheight * (1 + self._jit(0.25))
        if polys_all:
            page.items.append(Inst(polys_all, opacity))
        return x


# ---------------------------------------------------------------- вывод
def _paper_lines(s: Settings):
    """Линии бумаги: список (x0,y0,x1,y1,цвет,толщина_мм)."""
    lines = []
    blue = "#9db8de"
    if s.paper == "клетка":
        x = s.cell
        while x < s.page_w:
            lines.append((x, 0, x, s.page_h, blue, 0.12))
            x += s.cell
        y = s.cell
        while y < s.page_h:
            lines.append((0, y, s.page_w, y, blue, 0.12))
            y += s.cell
    elif s.paper == "линейка":
        y = math.ceil((s.top + s.xheight * 1.6) / s.ruling) * s.ruling
        while y < s.page_h - 2:
            lines.append((0, y, s.page_w, y, blue, 0.15))
            y += s.ruling
    if s.margin_side == "справа":
        mx = s.page_w - s.margin_w
        lines.append((mx, 0, mx, s.page_h, "#e2585b", 0.25))
    elif s.margin_side == "слева":
        lines.append((s.margin_w, 0, s.margin_w, s.page_h, "#e2585b", 0.25))
    return lines


def page_to_svg(page: Page, draw_paper: bool | None = None) -> str:
    s = page.settings
    paper = s.draw_paper if draw_paper is None else draw_paper
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{s.page_w}mm" height="{s.page_h}mm" '
         f'viewBox="0 0 {s.page_w} {s.page_h}">']
    if paper:
        o.append('<g id="paper">')
        o.append(f'<rect width="{s.page_w}" height="{s.page_h}" fill="#fdfdfb"/>')
        for x0, y0, x1, y1, c, w in _paper_lines(s):
            o.append(f'<line x1="{x0:.2f}" y1="{y0:.2f}" x2="{x1:.2f}" y2="{y1:.2f}" '
                     f'stroke="{c}" stroke-width="{w}"/>')
        o.append("</g>")
    o.append(f'<g id="ink" fill="{s.ink}" fill-rule="evenodd">')
    for it in page.items:
        o.append(f'<path fill-opacity="{it.opacity:.2f}" d="{polys_to_path(it.polys, prec=3)}"/>')
    o.append("</g></svg>")
    return "\n".join(o)


def page_to_image(page: Page, px_per_mm: float = 6.0, draw_paper: bool | None = None) -> Image.Image:
    s = page.settings
    paper = s.draw_paper if draw_paper is None else draw_paper
    W, H = int(round(s.page_w * px_per_mm)), int(round(s.page_h * px_per_mm))
    img = np.full((H, W, 3), (251, 253, 253) if paper else (255, 255, 255), np.uint8)
    if paper:
        for x0, y0, x1, y1, c, w in _paper_lines(s):
            r, g, b = int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)
            cv2.line(img, (int(x0 * px_per_mm), int(y0 * px_per_mm)),
                     (int(x1 * px_per_mm), int(y1 * px_per_mm)), (b, g, r),
                     max(1, int(round(w * px_per_mm))), cv2.LINE_AA)
    ink = s.ink.lstrip("#")
    col = np.array([int(ink[4:6], 16), int(ink[2:4], 16), int(ink[0:2], 16)], np.float32)
    for it in page.items:
        # рисуем каждое слово только в его рамке — в десятки раз быстрее
        allp = np.concatenate(it.polys) * px_per_mm
        x0, y0 = np.floor(allp.min(0)).astype(int) - 2
        x1, y1 = np.ceil(allp.max(0)).astype(int) + 2
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(W, x1), min(H, y1)
        if x1 <= x0 or y1 <= y0:
            continue
        m = np.zeros((y1 - y0, x1 - x0), np.uint8)
        fill_polys(m, it.polys, scale=px_per_mm, offset=(-x0, -y0))
        a = (m.astype(np.float32) / 255.0 * it.opacity)[..., None]
        reg = img[y0:y1, x0:x1]
        img[y0:y1, x0:x1] = (reg * (1 - a) + col * a).astype(np.uint8)
    return Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
