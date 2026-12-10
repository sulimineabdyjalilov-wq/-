"""Профиль почерка: набор глифов (несколько вариантов на каждый символ).

Координаты глифа: единица = высота строчной буквы (x-height),
базовая линия y = 0, ось y вниз (выносные элементы вверх — отрицательные y),
x = 0 — левый край чернил. Ключ может быть и несколькими буквами
(«ост», «ть») — лигатуры из настоящей тетради делают текст естественнее.
"""
from __future__ import annotations

import json
import os
import shutil
import numpy as np

from .imgproc import mask_to_polys

GLYPHS_FILE = "glyphs.json"


class Glyph:
    __slots__ = ("polys", "w", "src")

    def __init__(self, polys, w, src=""):
        self.polys = [np.asarray(p, dtype=np.float32) for p in polys]
        self.w = float(w)
        self.src = src

    def to_json(self):
        return {"w": round(self.w, 4), "src": self.src,
                "polys": [np.round(p, 4).tolist() for p in self.polys]}

    @classmethod
    def from_json(cls, d):
        return cls(d["polys"], d["w"], d.get("src", ""))

    def bbox(self):
        allp = np.concatenate(self.polys) if self.polys else np.zeros((1, 2))
        return allp.min(0), allp.max(0)


def glyph_from_mask(mask: np.ndarray, baseline_y: float, xheight_px: float,
                    src: str = "", upscale: int = 2) -> Glyph | None:
    """Вырезанная маска одного символа -> Glyph в нормированных координатах."""
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    x0, x1 = xs.min(), xs.max() + 1
    polys = mask_to_polys(mask, upscale=upscale)
    if not polys:
        return None
    s = 1.0 / float(xheight_px)
    norm = [np.stack([(p[:, 0] - x0) * s, (p[:, 1] - baseline_y) * s], 1) for p in polys]
    return Glyph(norm, (x1 - x0) * s, src)


class Profile:
    """Папка с почерком: glyphs.json (+ template_layout.json от шаблона)."""

    def __init__(self, folder: str):
        self.folder = folder
        self.glyphs: dict[str, list[Glyph]] = {}
        os.makedirs(folder, exist_ok=True)
        self.load()

    @property
    def path(self):
        return os.path.join(self.folder, GLYPHS_FILE)

    def load(self):
        self.glyphs = {}
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            for k, lst in data.get("glyphs", {}).items():
                self.glyphs[k] = [Glyph.from_json(g) for g in lst]

    def save(self):
        tmp = self.path + ".tmp"
        data = {"version": 1, "glyphs": {k: [g.to_json() for g in v]
                                         for k, v in sorted(self.glyphs.items()) if v}}
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        if os.path.exists(self.path):
            shutil.copyfile(self.path, self.path + ".bak")
        os.replace(tmp, self.path)

    def add(self, key: str, glyph: Glyph):
        if key and glyph is not None:
            self.glyphs.setdefault(key, []).append(glyph)

    def remove(self, key: str, index: int | None = None):
        if key not in self.glyphs:
            return
        if index is None:
            del self.glyphs[key]
        else:
            del self.glyphs[key][index]
            if not self.glyphs[key]:
                del self.glyphs[key]

    def keys_by_length(self):
        return sorted(self.glyphs, key=len, reverse=True)

    def max_key_len(self):
        return max((len(k) for k in self.glyphs), default=1)

    def missing(self, text: str) -> list[str]:
        have = {k for k in self.glyphs if len(k) == 1}
        return sorted({c for c in text if not c.isspace() and c not in have})

    def stats(self):
        return {k: len(v) for k, v in self.glyphs.items()}
