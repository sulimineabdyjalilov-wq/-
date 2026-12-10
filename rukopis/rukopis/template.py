"""Шаблон для обучения почерку.

1. generate_template(): печатные листы A4 с клеточками; в каждой клеточке
   подписан символ, который надо написать своей рукой.
2. Заполненные листы фотографируете/сканируете.
3. import_template_scan(): программа сама находит метки по углам,
   выравнивает лист, определяет номер страницы и вырезает каждый символ.
"""
from __future__ import annotations

import json
import os
import numpy as np
import cv2
from PIL import Image, ImageDraw

from .fonts import get_font
from .imgproc import ink_mask, load_pages
from .profile import Profile, glyph_from_mask

LAYOUT_FILE = "template_layout.json"

PX = 12                     # пикселей на мм при раскладке/выравнивании
PAGE_W, PAGE_H = 210, 297   # A4, мм
MARK = 7                    # сторона угловой метки, мм
MARKS = [(8, 8), (195, 8), (8, 282), (195, 282)]   # левые верхние углы меток
BIT_X0, BIT_STEP, BIT_Y, BIT_SIZE, NBITS = 40, 8, 9.5, 4, 8
COLS, ROWS = 7, 10
GRID_X0, GRID_Y0, CELL_W, CELL_H = 21, 22, 24, 25.5
LABEL_H = 5.0               # полоса с подписью сверху клетки
BASELINE = 17.5             # базовая линия от верха клетки, мм
XHEIGHT = 6.0               # высота строчной буквы-подсказки, мм
GUIDE = (192, 210, 235)     # цвет направляющих (светлый — не попадёт в почерк)

RU_LOWER = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"
RU_UPPER = RU_LOWER.upper()
EN_LOWER = "abcdefghijklmnopqrstuvwxyz"
EN_UPPER = EN_LOWER.upper()
DIGITS = "0123456789"
PUNCT = ".,:;!?-–—()«»\"'/+=%№*<>"

CHARSETS = {
    "Русские строчные": RU_LOWER,
    "Русские заглавные": RU_UPPER,
    "Цифры": DIGITS,
    "Знаки препинания": PUNCT,
    "Латинские строчные": EN_LOWER,
    "Латинские заглавные": EN_UPPER,
}
DEFAULT_SETS = ["Русские строчные", "Русские заглавные", "Цифры", "Знаки препинания"]
CHECK_BITS = (6, 1), (7, 0)   # биты-проверка ориентации листа


def cell_rect(i: int):
    """Клетка i на странице -> (x, y) левого верхнего угла в мм."""
    r, c = divmod(i, COLS)
    return GRID_X0 + c * CELL_W, GRID_Y0 + r * CELL_H


def make_layout(chars: str, variants: int, extra: list[str] | None = None) -> dict:
    items = []
    for ch in chars:
        items += [ch] * variants
    for lig in extra or []:
        items += [lig] * variants
    per = COLS * ROWS
    pages = [items[i:i + per] for i in range(0, len(items), per)]
    if len(pages) > 63:
        raise ValueError("Слишком много символов для шаблона")
    return {"version": 1, "variants": variants, "pages": pages}


def generate_template(profile_dir: str, out_dir: str, chars: str, variants: int = 3,
                      extra: list[str] | None = None, dpi: int = 300) -> list[str]:
    """Создаёт листы шаблона (PNG + общий PDF). Возвращает пути к файлам."""
    layout = make_layout(chars, variants, extra)
    os.makedirs(profile_dir, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(profile_dir, LAYOUT_FILE), "w", encoding="utf-8") as f:
        json.dump(layout, f, ensure_ascii=False, indent=1)

    s = dpi / 25.4
    font = get_font(int(3.6 * s))
    small = get_font(int(3.0 * s))
    images, paths = [], []
    for pi, cells in enumerate(layout["pages"]):
        im = Image.new("RGB", (round(PAGE_W * s), round(PAGE_H * s)), "white")
        d = ImageDraw.Draw(im)
        R = lambda x0, y0, x1, y1: [x0 * s, y0 * s, x1 * s, y1 * s]
        for (mx, my) in MARKS:
            d.rectangle(R(mx, my, mx + MARK, my + MARK), fill="black")
        bits = _page_bits(pi)
        for b in range(NBITS):
            x = BIT_X0 + b * BIT_STEP
            box = R(x, BIT_Y, x + BIT_SIZE, BIT_Y + BIT_SIZE)
            if bits[b]:
                d.rectangle(box, fill="black")
            else:
                d.rectangle(box, outline=(150, 150, 150), width=max(1, int(0.2 * s)))
        d.text((112 * s, 9 * s), f"Шаблон почерка · лист {pi + 1} из {len(layout['pages'])}",
               fill=(110, 110, 110), font=small)
        d.text((21 * s, 279.5 * s),
               "Пишите обычной ручкой, как в тетради. Буква стоит на сплошной линии; "
               "пунктир — высота строчных.", fill=(130, 130, 130), font=small)
        for ci, ch in enumerate(cells):
            x, y = cell_rect(ci)
            d.rectangle(R(x, y, x + CELL_W, y + CELL_H), outline=GUIDE, width=max(1, int(0.25 * s)))
            d.line(R(x + 1, y + BASELINE, x + CELL_W - 1, y + BASELINE), fill=GUIDE, width=max(1, int(0.3 * s)))
            _dashed(d, R(x + 1, y + BASELINE - XHEIGHT, x + CELL_W - 1, y + BASELINE - XHEIGHT), GUIDE, s)
            label = {" ": "␣"}.get(ch, ch)
            d.text(((x + 1.2) * s, (y + 0.5) * s), label, fill=(150, 150, 150), font=font)
        p = os.path.join(out_dir, f"шаблон_лист_{pi + 1:02d}.png")
        im.save(p, dpi=(dpi, dpi))
        images.append(im)
        paths.append(p)
    pdf = os.path.join(out_dir, "шаблон_почерка.pdf")
    images[0].save(pdf, save_all=True, append_images=images[1:], resolution=dpi)
    paths.insert(0, pdf)
    return paths


def _dashed(d, box, color, s):
    x0, y0, x1, _ = box
    step = 1.5 * s
    x = x0
    while x < x1:
        d.line([x, y0, min(x + step * 0.6, x1), y0], fill=color, width=max(1, int(0.25 * s)))
        x += step


def _page_bits(page_index: int):
    bits = [(page_index >> b) & 1 for b in range(6)] + [0, 0]
    for b, v in CHECK_BITS:
        bits[b] = v
    return bits


# ------------------------------------------------------------------ импорт
def _find_marks(img: np.ndarray):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    h, w = gray.shape
    # метки — самое тёмное на листе: порог между ними и бумагой
    paper = float(np.percentile(gray, 90))
    dark = float(np.percentile(gray, 0.3))
    bw = ((gray < dark + (paper - dark) * 0.45) * 255).astype(np.uint8)
    cnts, _ = cv2.findContours(bw, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    cands = []
    for c in cnts:
        area = cv2.contourArea(c)
        if area < (min(h, w) * 0.012) ** 2:
            continue
        x, y, bw_, bh = cv2.boundingRect(c)
        if x <= 1 or y <= 1 or x + bw_ >= w - 1 or y + bh >= h - 1:
            continue
        if not 0.6 < bw_ / bh < 1.6:
            continue
        hull = cv2.contourArea(cv2.convexHull(c))
        if hull == 0 or area / hull < 0.85 or area / (bw_ * bh) < 0.7:
            continue
        m = cv2.moments(c)
        cands.append((area, m["m10"] / m["m00"], m["m01"] / m["m00"]))
    if len(cands) < 4:
        raise ValueError("Не найдены 4 чёрные метки по углам листа. "
                         "Сфотографируйте лист целиком, без сильных теней.")
    cands.sort(reverse=True)
    big = [c for c in cands if c[0] >= cands[0][0] * 0.35]
    corners = [(0, 0), (w, 0), (0, h), (w, h)]
    pts = []
    for cx, cy in corners:
        best = min(big, key=lambda c: (c[1] - cx) ** 2 + (c[2] - cy) ** 2)
        pts.append((best[1], best[2]))
    if len({p for p in pts}) < 4:
        raise ValueError("Метки по углам определились неоднозначно — переснимите лист.")
    return np.float32(pts)


def _warp(img, pts):
    dst = np.float32([((mx + MARK / 2) * PX, (my + MARK / 2) * PX) for mx, my in MARKS])
    M = cv2.getPerspectiveTransform(pts, dst)
    return cv2.warpPerspective(img, M, (PAGE_W * PX, PAGE_H * PX),
                               flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255))


def _read_bits(warped):
    gray = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
    bits = []
    for b in range(NBITS):
        x = BIT_X0 + b * BIT_STEP
        inner = gray[int((BIT_Y + 1) * PX):int((BIT_Y + BIT_SIZE - 1) * PX),
                     int((x + 1) * PX):int((x + BIT_SIZE - 1) * PX)]
        bits.append(1 if inner.mean() < 128 else 0)
    return bits


def import_template_scan(path: str, profile: Profile, sensitivity: float = 0.5,
                         page_override: int | None = None, log=print) -> int:
    """Импортирует заполненный лист(ы). Возвращает число добавленных глифов."""
    lp = os.path.join(profile.folder, LAYOUT_FILE)
    if not os.path.exists(lp):
        raise FileNotFoundError("В папке почерка нет template_layout.json — "
                                "сначала создайте шаблон в этой же папке.")
    with open(lp, encoding="utf-8") as f:
        layout = json.load(f)
    added = 0
    for img in load_pages(path):
        pts = _find_marks(img)
        warped = None
        page = None
        for attempt in range(2):
            warped = _warp(img, pts)
            bits = _read_bits(warped)
            if all(bits[b] == v for b, v in CHECK_BITS):
                page = sum(bits[b] << b for b in range(6))
                break
            pts = pts[[3, 2, 1, 0]]   # лист перевёрнут на 180°
        if page_override is not None:
            page = page_override
        if page is None:
            raise ValueError("Не удалось прочитать номер листа. Укажите его вручную.")
        if page >= len(layout["pages"]):
            raise ValueError(f"Лист {page + 1} не из этого шаблона.")
        mask = ink_mask(warped, sensitivity=sensitivity, min_area=int(0.15 * PX * PX))
        n = 0
        for ci, ch in enumerate(layout["pages"][page]):
            x, y = cell_rect(ci)
            x0, x1 = int((x + 1.2) * PX), int((x + CELL_W - 1.2) * PX)
            y0, y1 = int((y + LABEL_H) * PX), int((y + CELL_H - 0.8) * PX)
            cell = mask[y0:y1, x0:x1].copy()
            cell = _drop_edge_noise(cell)
            if cv2.countNonZero(cell) < PX * PX * 0.3:
                continue
            g = glyph_from_mask(cell, baseline_y=(y + BASELINE) * PX - y0,
                                xheight_px=XHEIGHT * PX, src=f"шаблон л.{page + 1}")
            if g is not None:
                profile.add(ch, g)
                n += 1
        log(f"{os.path.basename(path)}: лист {page + 1}, символов: {n}")
        added += n
    return added


def _drop_edge_noise(cell):
    """Убирает мелкие кусочки, касающиеся края клетки (рамка, соседи)."""
    n, lab, st, _ = cv2.connectedComponentsWithStats(cell, connectivity=8)
    h, w = cell.shape
    for i in range(1, n):
        x, y, bw, bh, a = st[i]
        touches = x <= 1 or y <= 1 or x + bw >= w - 1 or y + bh >= h - 1
        if touches and a < PX * PX * 1.5:
            cell[lab == i] = 0
    return cell
