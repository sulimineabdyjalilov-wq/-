"""Разбор страницы чужой/своей тетради на строки и кусочки (буквы, слоги).

Кусочки потом подписываются (вручную или по тексту страницы) и
добавляются в почерк — так программа «копирует» почерк из тетради.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import numpy as np
import cv2

from .imgproc import ink_mask
from .profile import glyph_from_mask


@dataclass
class Piece:
    x0: int
    y0: int
    x1: int
    y1: int
    line: int
    comp_ids: list = field(default_factory=list)
    label: str = ""


@dataclass
class Line:
    y0: int
    y1: int
    baseline: float
    xheight: float


@dataclass
class PageSegmentation:
    image: np.ndarray
    mask: np.ndarray
    labels: np.ndarray            # карта компонент связности
    lines: list
    pieces: list

    def piece_mask(self, idxs):
        """Маска объединения кусочков (в их общей рамке) + рамка."""
        ps = [self.pieces[i] for i in idxs]
        x0, y0 = min(p.x0 for p in ps), min(p.y0 for p in ps)
        x1, y1 = max(p.x1 for p in ps), max(p.y1 for p in ps)
        ids = [c for p in ps for c in p.comp_ids]
        sub = self.labels[y0:y1, x0:x1]
        m = (np.isin(sub, ids) * 255).astype(np.uint8)
        return m, (x0, y0, x1, y1)

    def make_glyph(self, idxs, src="тетрадь"):
        m, (x0, y0, x1, y1) = self.piece_mask(idxs)
        line = self.lines[self.pieces[idxs[0]].line]
        return glyph_from_mask(m, baseline_y=line.baseline - y0,
                               xheight_px=line.xheight, src=src)


def segment_page(img: np.ndarray, sensitivity: float = 0.5,
                 remove_lines: bool = True) -> PageSegmentation:
    mask = ink_mask(img, sensitivity=sensitivity, remove_lines=remove_lines,
                    min_area=max(10, img.shape[0] * img.shape[1] // 400000))
    n, lab, st, cen = cv2.connectedComponentsWithStats(mask, connectivity=8)
    comps = [dict(id=i, x=st[i, 0], y=st[i, 1], w=st[i, 2], h=st[i, 3],
                  a=st[i, 4], cy=st[i, 1] + st[i, 3] / 2) for i in range(1, n)]
    if not comps:
        return PageSegmentation(img, mask, lab, [], [])
    med_h = float(np.median([c["h"] for c in comps if c["a"] > 20] or [10]))

    # --- строки: полосы по горизонтальному профилю «основных» компонент
    main = [c for c in comps if c["h"] >= med_h * 0.45]
    H = mask.shape[0]
    prof = np.zeros(H, np.float32)
    for c in main:   # ядро буквы — средняя половина высоты, меньше слипания строк
        prof[int(c["y"] + c["h"] * 0.25):int(c["y"] + c["h"] * 0.75) + 1] += c["w"]
    k = max(3, int(med_h * 0.3)) | 1
    prof = np.convolve(prof, np.ones(k) / k, mode="same")
    on = prof > prof.max() * 0.06 if prof.max() > 0 else prof > 0
    bands = []
    y = 0
    while y < H:
        if on[y]:
            y2 = y
            while y2 < H and on[y2]:
                y2 += 1
            bands.append([y, y2])
            y = y2
        else:
            y += 1
    # слишком высокие полосы (строки слиплись) режем по минимумам профиля
    split = []
    for y0b, y1b in bands:
        stack = [(y0b, y1b)]
        while stack:
            u, v = stack.pop()
            if v - u > med_h * 2.6:
                lo, hi = u + int(med_h * 0.8), v - int(med_h * 0.8)
                if hi > lo:
                    m = lo + int(np.argmin(prof[lo:hi]))
                    stack += [(u, m), (m, v)]
                    continue
            split.append((u, v))
    bands = sorted(split)
    rows: list[list[dict]] = [[] for _ in bands]

    def band_of(cy):
        best, bd = 0, 1e9
        for i, (u, v) in enumerate(bands):
            d = 0 if u <= cy < v else min(abs(cy - u), abs(cy - v))
            if d < bd:
                best, bd = i, d
        return best

    for c in main:
        if bands:
            rows[band_of(c["cy"])].append(c)
    # мелочь (точки, запятые, «ё», «й») — к строке, где есть буква над/под ней
    for c in comps:
        if c["h"] >= med_h * 0.45 or not bands:
            continue
        cands = [i for i, r in enumerate(rows) if any(
            q["x"] <= c["x"] + c["w"] and c["x"] <= q["x"] + q["w"] and abs(q["cy"] - c["cy"]) < med_h * 1.5
            for q in r)]
        if cands:
            i = min(cands, key=lambda i: min(abs(q["cy"] - c["cy"]) for q in rows[i]))
        else:
            i = band_of(c["cy"])
        rows[i].append(c)
    rows = [r for r in rows if r]

    lines, pieces = [], []
    for li, r in enumerate(rows):
        y0 = min(c["y"] for c in r)
        y1 = max(c["y"] + c["h"] for c in r)
        x0 = min(c["x"] for c in r)
        x1 = max(c["x"] + c["w"] for c in r)
        band = np.isin(lab[y0:y1, x0:x1], [c["id"] for c in r])
        base, xh = _core_zone(band, y0, med_h)
        lines.append(Line(y0, y1, base, xh))
        # кусочки: компоненты, перекрывающиеся по x, сливаем (й, ё, i)
        r = sorted(r, key=lambda c: c["x"])
        groups: list[list[dict]] = []
        for c in r:
            merged = False
            for g in groups[-3:]:
                gx0 = min(q["x"] for q in g)
                gx1 = max(q["x"] + q["w"] for q in g)
                ov = min(gx1, c["x"] + c["w"]) - max(gx0, c["x"])
                if ov > 0.5 * min(c["w"], gx1 - gx0):
                    g.append(c)
                    merged = True
                    break
            if not merged:
                groups.append([c])
        for g in groups:
            pieces.append(Piece(min(q["x"] for q in g), min(q["y"] for q in g),
                                max(q["x"] + q["w"] for q in g), max(q["y"] + q["h"] for q in g),
                                li, [q["id"] for q in g]))
    return PageSegmentation(img, mask, lab, lines, pieces)


def _core_zone(band: np.ndarray, y_off: int, med_h: float):
    """Базовая линия и высота строчных по горизонтальному профилю строки."""
    prof = band.sum(1).astype(np.float32)
    if prof.max() <= 0:
        return y_off + band.shape[0], med_h
    k = max(1, int(med_h * 0.15)) | 1
    prof = np.convolve(prof, np.ones(k) / k, mode="same")
    core = np.nonzero(prof >= prof.max() * 0.45)[0]
    top, bot = core.min(), core.max()
    xh = max(bot - top, med_h * 0.3)
    return y_off + bot + 1, float(xh)


def _split_word(widths, n):
    """Делит n букв слова между кусочками с ширинами widths (по порядку).

    Возвращает число букв на каждый кусочек (0 — обрывок буквы, без подписи),
    так чтобы ширина кусочка была пропорциональна числу букв.
    """
    m = len(widths)
    if m == n:
        return [1] * m
    a = sum(widths) / max(n, 1)
    INF = float("inf")
    # dp[j][k] — лучшая стоимость для первых j кусочков и k букв
    dp = [[INF] * (n + 1) for _ in range(m + 1)]
    back = [[0] * (n + 1) for _ in range(m + 1)]
    dp[0][0] = 0.0
    for j in range(1, m + 1):
        w = widths[j - 1]
        for k in range(n + 1):
            for c in range(0, min(k, 6) + 1):
                prev = dp[j - 1][k - c]
                if prev == INF:
                    continue
                cost = (w - c * a) ** 2 + (a * a * 0.6 if c == 0 else 0)
                if prev + cost < dp[j][k]:
                    dp[j][k] = prev + cost
                    back[j][k] = c
    if dp[m][n] == INF:
        return None
    out, k = [], n
    for j in range(m, 0, -1):
        c = back[j][k]
        out.append(c)
        k -= c
    return out[::-1]


def _label_line(seg, idxs, line_text):
    """Подписывает кусочки одной строки. True — если число слов совпало."""
    words = line_text.split()
    for i in idxs:
        seg.pieces[i].label = ""
    if not idxs or not words:
        return not idxs and not words
    ps = [seg.pieces[i] for i in idxs]
    if len(ps) >= len(words):
        gaps = [(ps[j + 1].x0 - ps[j].x1, j) for j in range(len(ps) - 1)]
        cuts = sorted(j for _, j in sorted(gaps, reverse=True)[:len(words) - 1])
        groups, start = [], 0
        for c in cuts:
            groups.append(list(range(start, c + 1)))
            start = c + 1
        groups.append(list(range(start, len(ps))))
        ok = True
        for g, word in zip(groups, words):
            counts = _split_word([max(1, ps[j].x1 - ps[j].x0) for j in g], len(word))
            if counts is None:
                ok = False
                continue
            pos = 0
            for j, c in zip(g, counts):
                seg.pieces[idxs[j]].label = word[pos:pos + c]
                pos += c
        return ok
    chars = [c for c in line_text if not c.isspace()]
    for i, ch in zip(idxs, chars):
        seg.pieces[i].label = ch
    return False


def auto_label(seg: PageSegmentation, text: str) -> str:
    """Подписывает кусочки по тексту страницы.

    Если непустых строк текста столько же, сколько строк на фото, —
    подписывает построчно: строку делит на слова по промежуткам, а буквы
    слова распределяет по ширине кусочков (слипшиеся буквы получают слог,
    например «ня»). Возвращает сообщение о результате.
    """
    text_lines = [t for t in text.splitlines() if t.strip()]
    by_line = {}
    for i, p in enumerate(seg.pieces):
        by_line.setdefault(p.line, []).append(i)
    for v in by_line.values():
        v.sort(key=lambda i: seg.pieces[i].x0)
    if text_lines and len(text_lines) == len(seg.lines):
        bad = [li + 1 for li, t in enumerate(text_lines)
               if not _label_line(seg, by_line.get(li, []), t)]
        if bad:
            return (f"Подписано построчно. Проверьте строки {', '.join(map(str, bad))}: "
                    f"там не совпало число слов.")
        return (f"Подписано построчно ({len(seg.lines)} строк). Слипшиеся буквы подписаны "
                f"слогами — проверьте подписи и сохраните.")
    chars = [c for c in text if not c.isspace()]
    order = sorted(range(len(seg.pieces)), key=lambda i: (seg.pieces[i].line, seg.pieces[i].x0))
    for i, ch in zip(order, chars):
        seg.pieces[i].label = ch
    msg = (f"Строк в тексте {len(text_lines)}, на фото {len(seg.lines)} — подписано подряд. "
           f"Разбейте текст по строкам как на фото, чтобы подписать точнее.")
    return msg if len(chars) != len(order) else f"Подписано {len(order)} кусочков."
