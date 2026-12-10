"""Оконное приложение «Рукопись» (tkinter)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, colorchooser

import numpy as np
from PIL import Image, ImageTk, ImageDraw

from . import __version__
from .imgproc import ink_mask, load_pages, fill_polys
from .profile import Profile
from .render import Renderer, Settings, page_to_svg, page_to_image
from .segment import segment_page, auto_label, Piece
from .template import CHARSETS, DEFAULT_SETS, generate_template, import_template_scan
from .textio import read_text
from .vectorize import page_to_svg as vectorize_page
from . import ocr

if getattr(sys, "frozen", False):          # собранный .exe
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(os.path.expanduser("~"), ".rukopis.json")
IMG_TYPES = [("Изображения и PDF", "*.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp *.pdf"), ("Все файлы", "*.*")]
TEXT_TYPES = [("Текст", "*.txt *.docx *.pdf *.md *.rtf"), ("Все файлы", "*.*")]


def open_folder(path):
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


def fit_image(img: Image.Image, w: int, h: int) -> Image.Image:
    k = min(w / img.width, h / img.height)
    return img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Рукопись {__version__} — тетрадь ↔ SVG вашим почерком")
        self.geometry("1180x780")
        self.minsize(980, 640)
        self.cfg = self._load_cfg()
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        elif "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Big.TButton", padding=(10, 6))
        style.configure("Head.TLabel", font=("Segoe UI", 11, "bold"))

        self.profile_dir = tk.StringVar(value=self.cfg.get("profile", os.path.join(APP_DIR, "почерк")))
        self.profile = Profile(self.profile_dir.get())

        top = ttk.Frame(self, padding=(8, 6))
        top.pack(fill="x")
        ttk.Label(top, text="Папка почерка:").pack(side="left")
        ttk.Entry(top, textvariable=self.profile_dir, width=70).pack(side="left", padx=4)
        ttk.Button(top, text="Выбрать…", command=self.choose_profile).pack(side="left")
        ttk.Button(top, text="Открыть", command=lambda: open_folder(self.profile_dir.get())).pack(side="left", padx=4)
        self.status = tk.StringVar()
        ttk.Label(top, textvariable=self.status, foreground="#2a6").pack(side="right")

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        self.nb = nb
        self.tab_vec = VectorizeTab(nb, self)
        self.tab_ocr = RecognizeTab(nb, self)
        self.tab_hand = HandwritingTab(nb, self)
        self.tab_render = RenderTab(nb, self)
        nb.add(self.tab_hand, text="  1. Мой почерк  ")
        nb.add(self.tab_render, text="  2. Текст → Тетрадь (SVG)  ")
        nb.add(self.tab_ocr, text="  Распознать тетрадь  ")
        nb.add(self.tab_vec, text="  Тетрадь → SVG  ")
        self.update_status()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.report_callback_exception = self._on_error

    # ----------------------------------------------------------- общее
    def _load_cfg(self):
        try:
            with open(CONFIG, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def save_cfg(self):
        self.cfg["profile"] = self.profile_dir.get()
        try:
            with open(CONFIG, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    def on_close(self):
        self.tab_render.store_settings()
        self.save_cfg()
        self.destroy()

    def _on_error(self, exc, val, tb):
        traceback.print_exception(exc, val, tb)
        self.config(cursor="")
        messagebox.showerror("Ошибка", str(val))

    def api_key(self):
        """Ключ из поля программы; пусто — SDK возьмёт ANTHROPIC_API_KEY или `ant auth login`."""
        return self.tab_ocr.key.get().strip() or None

    def run_async(self, work, done, label="Работаю…"):
        """Долгая операция в фоне, чтобы окно не зависало. done(result, error)."""
        box = {}

        def target():
            try:
                box["r"] = work()
            except Exception as e:  # noqa: BLE001 — показываем пользователю
                box["e"] = e

        t = threading.Thread(target=target, daemon=True)
        t.start()
        old = self.status.get()
        self.status.set(label)
        self.config(cursor="watch")

        def poll():
            if t.is_alive():
                self.after(150, poll)
                return
            self.config(cursor="")
            self.status.set(old)
            done(box.get("r"), box.get("e"))

        poll()

    def busy(self, on=True):
        self.config(cursor="watch" if on else "")
        self.update_idletasks()

    def choose_profile(self):
        d = filedialog.askdirectory(title="Папка, где хранится почерк", initialdir=self.profile_dir.get())
        if d:
            self.profile_dir.set(d)
            self.profile = Profile(d)
            self.save_cfg()
            self.update_status()
            self.tab_hand.refresh()

    def update_status(self):
        st = self.profile.stats()
        singles = sum(1 for k in st if len(k) == 1)
        ligs = sum(1 for k in st if len(k) > 1)
        self.status.set(f"В почерке: {singles} символов, {ligs} слогов/связок, "
                        f"{sum(st.values())} образцов")


# =====================================================================
class HandwritingTab(ttk.Frame):
    def __init__(self, master, app: App):
        super().__init__(master, padding=8)
        self.app = app
        left = ttk.Frame(self)
        left.pack(side="left", fill="y")

        # --- шаг 1: шаблон
        box = ttk.LabelFrame(left, text=" Способ А: шаблон (самый точный) ", padding=8)
        box.pack(fill="x")
        ttk.Label(box, text="1) Распечатайте листы, 2) напишите каждую букву\n"
                            "своей рукой, 3) сфотографируйте и загрузите.",
                  justify="left").pack(anchor="w")
        self.sets = {}
        for name in CHARSETS:
            v = tk.BooleanVar(value=name in DEFAULT_SETS)
            self.sets[name] = v
            ttk.Checkbutton(box, text=name, variable=v).pack(anchor="w")
        row = ttk.Frame(box)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text="Вариантов каждой буквы:").pack(side="left")
        self.variants = tk.IntVar(value=3)
        ttk.Spinbox(row, from_=1, to=8, textvariable=self.variants, width=4).pack(side="left", padx=4)
        ttk.Label(box, text="Доп. слоги/связки через пробел (необязательно):").pack(anchor="w")
        self.extra = tk.StringVar(value="")
        ttk.Entry(box, textvariable=self.extra, width=38).pack(fill="x")
        ttk.Button(box, text="Создать шаблон для печати…", style="Big.TButton",
                   command=self.make_template).pack(fill="x", pady=(6, 2))
        ttk.Button(box, text="Загрузить заполненные листы…", style="Big.TButton",
                   command=self.import_scans).pack(fill="x", pady=2)
        self.sens = tk.DoubleVar(value=0.5)
        r2 = ttk.Frame(box)
        r2.pack(fill="x")
        ttk.Label(r2, text="Чувствительность:").pack(side="left")
        ttk.Scale(r2, from_=0.0, to=1.0, variable=self.sens).pack(side="left", fill="x", expand=True)

        box2 = ttk.LabelFrame(left, text=" Способ Б: скопировать из тетради ", padding=8)
        box2.pack(fill="x", pady=8)
        ttk.Label(box2, text="Загрузите фото страницы тетради, подпишите\n"
                             "буквы/слоги — они станут вашим почерком.\n"
                             "Можно впечатать текст страницы — подпишет сам.",
                  justify="left").pack(anchor="w")
        ttk.Button(box2, text="Разметить страницу тетради…", style="Big.TButton",
                   command=self.open_labeler).pack(fill="x", pady=(6, 0))

        self.log = tk.Text(left, height=8, width=44, wrap="word", font=("Consolas", 9))
        self.log.pack(fill="both", expand=True)

        # --- справа: что уже есть
        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))
        ttk.Label(right, text="Символы в почерке (щёлкните — покажет образцы)",
                  style="Head.TLabel").pack(anchor="w")
        mid = ttk.Frame(right)
        mid.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(mid, columns=("n", "src"), show="tree headings", height=18)
        self.tree.heading("#0", text="Символ")
        self.tree.heading("n", text="Образцов")
        self.tree.heading("src", text="Откуда")
        self.tree.column("#0", width=90)
        self.tree.column("n", width=80, anchor="center")
        self.tree.column("src", width=140)
        sb = ttk.Scrollbar(mid, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="y")
        sb.pack(side="left", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show_variants())
        pv = ttk.Frame(mid)
        pv.pack(side="left", fill="both", expand=True, padx=8)
        self.canvas = tk.Canvas(pv, bg="white", highlightthickness=1, highlightbackground="#ccc")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Button-1>", self.on_variant_click)
        bb = ttk.Frame(pv)
        bb.pack(fill="x", pady=4)
        ttk.Button(bb, text="Удалить выбранный образец", command=self.delete_variant).pack(side="left")
        ttk.Button(bb, text="Удалить символ целиком", command=self.delete_key).pack(side="left", padx=4)
        self.missing_lbl = ttk.Label(right, text="", foreground="#b33", wraplength=700, justify="left")
        self.missing_lbl.pack(anchor="w", pady=4)
        self.sel_variant = None
        self._var_boxes = []
        self.refresh()

    def say(self, msg):
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.update_idletasks()

    def chars(self):
        return "".join(CHARSETS[n] for n, v in self.sets.items() if v.get())

    def refresh(self):
        p = self.app.profile
        self.tree.delete(*self.tree.get_children())
        for k in sorted(p.glyphs, key=lambda k: (len(k) > 1, k)):
            srcs = sorted({g.src.split(" ")[0] for g in p.glyphs[k]})
            self.tree.insert("", "end", iid="k:" + k, text=k, values=(len(p.glyphs[k]), ", ".join(srcs)))
        want = self.chars()
        miss = [c for c in want if c not in p.glyphs]
        if p.glyphs:
            self.missing_lbl.config(text=("Не хватает: " + " ".join(miss)) if miss else "Все выбранные символы есть ✔")
        else:
            self.missing_lbl.config(text="Почерк пока пустой. Начните со способа А или Б слева.")
        self.app.update_status()

    def selected_key(self):
        sel = self.tree.selection()
        return sel[0][2:] if sel else None

    def show_variants(self):
        k = self.selected_key()
        self.canvas.delete("all")
        self._var_boxes = []
        self.sel_variant = None
        if not k:
            return
        glyphs = self.app.profile.glyphs.get(k, [])
        cw = max(self.canvas.winfo_width(), 400)
        cell = 150
        sc = 42  # px на высоту строчной
        x, y = 10, 10
        self._imgs = []
        for i, g in enumerate(glyphs):
            (mnx, mny), (mxx, mxy) = g.bbox()
            w = max(cell, int(g.w * sc) + 40)
            if x + w > cw:
                x, y = 10, y + cell + 10
            m = np.zeros((cell, w), np.uint8)
            base = int(cell * 0.66)
            fill_polys(m, g.polys, scale=sc, offset=(20, base))
            arr = 255 - m
            img = Image.fromarray(arr).convert("RGB")
            d = ImageDraw.Draw(img)
            d.line([0, base, w, base], fill=(150, 190, 240))
            d.line([0, base - sc, w, base - sc], fill=(220, 230, 245))
            tkimg = ImageTk.PhotoImage(img)
            self._imgs.append(tkimg)
            self.canvas.create_image(x, y, image=tkimg, anchor="nw")
            self.canvas.create_rectangle(x, y, x + w, y + cell, outline="#ddd", tags=f"box{i}")
            self.canvas.create_text(x + 4, y + 4, text=f"{i + 1} · {g.src}", anchor="nw", fill="#999",
                                    font=("Segoe UI", 8))
            self._var_boxes.append((x, y, x + w, y + cell))
            x += w + 10

    def on_variant_click(self, e):
        for i, (x0, y0, x1, y1) in enumerate(self._var_boxes):
            self.canvas.itemconfig(f"box{i}", outline="#ddd", width=1)
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                self.sel_variant = i
        if self.sel_variant is not None:
            self.canvas.itemconfig(f"box{self.sel_variant}", outline="#e33", width=3)

    def delete_variant(self):
        k = self.selected_key()
        if k is None or self.sel_variant is None:
            messagebox.showinfo("Удаление", "Выберите символ слева и щёлкните по образцу.")
            return
        self.app.profile.remove(k, self.sel_variant)
        self.app.profile.save()
        self.refresh()
        if k in self.app.profile.glyphs:
            self.tree.selection_set("k:" + k)

    def delete_key(self):
        k = self.selected_key()
        if k and messagebox.askyesno("Удаление", f"Удалить все образцы «{k}»?"):
            self.app.profile.remove(k)
            self.app.profile.save()
            self.refresh()

    def make_template(self):
        chars = self.chars()
        extra = self.extra.get().split()
        if not chars and not extra:
            messagebox.showwarning("Шаблон", "Отметьте хотя бы один набор символов.")
            return
        out = filedialog.askdirectory(title="Куда сохранить листы для печати")
        if not out:
            return
        self.app.busy()
        try:
            paths = generate_template(self.app.profile.folder, out, chars, self.variants.get(), extra)
        finally:
            self.app.busy(False)
        self.say(f"Создано листов: {len(paths) - 1}. Печатайте PDF в масштабе 100% (A4).")
        open_folder(out)

    def import_scans(self):
        files = filedialog.askopenfilenames(title="Фото/сканы заполненных листов", filetypes=IMG_TYPES)
        if not files:
            return
        self.app.busy()
        total = 0
        try:
            for f in files:
                try:
                    total += import_template_scan(f, self.app.profile, self.sens.get(), log=self.say)
                except Exception as e:
                    self.say(f"{os.path.basename(f)}: ОШИБКА — {e}")
            self.app.profile.save()
        finally:
            self.app.busy(False)
        self.say(f"Добавлено образцов: {total}")
        self.refresh()

    def open_labeler(self):
        f = filedialog.askopenfilename(title="Фото страницы тетради", filetypes=IMG_TYPES)
        if f:
            Labeler(self.app, f, on_done=self.refresh)


# =====================================================================
class Labeler(tk.Toplevel):
    """Окно разметки страницы тетради: кусочки -> подписи -> почерк."""

    def __init__(self, app: App, path: str, on_done=None):
        super().__init__(app)
        self.app = app
        self.on_done = on_done
        self.title("Разметка тетради — " + os.path.basename(path))
        self.geometry("1200x800")
        self.img = load_pages(path)[0]
        self.selected: list[int] = []
        self.zoom = 1.0

        bar = ttk.Frame(self, padding=6)
        bar.pack(fill="x")
        ttk.Label(bar, text="Подпись:").pack(side="left")
        self.label_var = tk.StringVar()
        ent = ttk.Entry(bar, textvariable=self.label_var, width=14, font=("Segoe UI", 12))
        ent.pack(side="left", padx=4)
        ent.bind("<Return>", lambda e: self.apply_label())
        self.entry = ent
        ttk.Button(bar, text="Подписать (Enter)", command=self.apply_label).pack(side="left")
        ttk.Button(bar, text="Очистить подпись", command=lambda: self.apply_label("")).pack(side="left", padx=4)
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=6)
        ttk.Label(bar, text="Чувств.:").pack(side="left")
        self.sens = tk.DoubleVar(value=0.5)
        ttk.Scale(bar, from_=0, to=1, variable=self.sens, length=100).pack(side="left")
        self.rm_lines = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="убрать клетку", variable=self.rm_lines).pack(side="left")
        ttk.Button(bar, text="Пересчитать", command=self.resegment).pack(side="left", padx=4)
        ttk.Button(bar, text="−", width=3, command=lambda: self.set_zoom(self.zoom / 1.25)).pack(side="left")
        ttk.Button(bar, text="+", width=3, command=lambda: self.set_zoom(self.zoom * 1.25)).pack(side="left")
        ttk.Button(bar, text="Сохранить в почерк ✔", style="Big.TButton",
                   command=self.commit).pack(side="right")

        body = ttk.PanedWindow(self, orient="horizontal")
        body.pack(fill="both", expand=True)
        cf = ttk.Frame(body)
        self.canvas = tk.Canvas(cf, bg="#888")
        xs = ttk.Scrollbar(cf, orient="horizontal", command=self.canvas.xview)
        ys = ttk.Scrollbar(cf, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=xs.set, yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        xs.pack(side="bottom", fill="x")
        self.canvas.pack(fill="both", expand=True)
        body.add(cf, weight=4)
        side = ttk.Frame(body, padding=6)
        body.add(side, weight=1)
        ttk.Label(side, text="Текст этой страницы (для авто-подписи):", wraplength=260).pack(anchor="w")
        self.text = tk.Text(side, height=14, width=34, wrap="word", font=("Segoe UI", 10))
        self.text.pack(fill="both", expand=True)
        ttk.Button(side, text="Распознать текст (ИИ Claude)", command=self.recognize).pack(fill="x", pady=(4, 0))
        ttk.Button(side, text="Подписать по тексту", command=self.autolabel).pack(fill="x", pady=4)
        self.info = ttk.Label(side, text="", wraplength=260, justify="left")
        self.info.pack(anchor="w", pady=4)
        ttk.Label(side, justify="left", wraplength=260, foreground="#555", text=(
            "Щелчок — выбрать кусочек, Shift+щелчок — добавить к выбору "
            "(например, «ы» из двух частей или слитный слог «ост»). Впишите, что "
            "там написано, и нажмите Enter. Подписывайте и целые слоги — с ними "
            "текст выглядит естественнее. Неудачные кусочки просто не подписывайте."
        )).pack(anchor="w")

        self.canvas.bind("<Button-1>", lambda e: self.on_click(e, False))
        self.canvas.bind("<Shift-Button-1>", lambda e: self.on_click(e, True))
        self.canvas.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.canvas.bind("<Button-4>", lambda e: self.canvas.yview_scroll(-1, "units"))
        self.canvas.bind("<Button-5>", lambda e: self.canvas.yview_scroll(1, "units"))
        self.after(50, self.resegment)

    def resegment(self):
        self.app.busy()
        try:
            self.seg = segment_page(self.img, self.sens.get(), self.rm_lines.get())
        finally:
            self.app.busy(False)
        self.selected = []
        if self.zoom == 1.0:
            cw = max(self.canvas.winfo_width(), 800)
            self.zoom = min(1.0, cw / self.img.shape[1])
        self.redraw(rebuild=True)
        self.info.config(text=f"Строк: {len(self.seg.lines)}, кусочков: {len(self.seg.pieces)}")

    def set_zoom(self, z):
        self.zoom = max(0.1, min(4.0, z))
        self.redraw(rebuild=True)

    def redraw(self, rebuild=False):
        z = self.zoom
        if rebuild:
            rgb = self.img[:, :, ::-1]
            im = Image.fromarray(rgb)
            # подсветим найденные чернила, чтобы было видно, что попало в почерк
            m = Image.fromarray(self.seg.mask).convert("L")
            tint = Image.new("RGB", im.size, (20, 60, 220))
            im = Image.composite(tint, im.convert("RGB"), m.point(lambda v: 110 if v else 0))
            im = im.resize((max(1, int(im.width * z)), max(1, int(im.height * z))), Image.LANCZOS)
            self._tk = ImageTk.PhotoImage(im)
            self.canvas.delete("all")
            self.canvas.create_image(0, 0, image=self._tk, anchor="nw", tags="bg")
            self.canvas.configure(scrollregion=(0, 0, im.width, im.height))
        self.canvas.delete("ov")
        for ln in self.seg.lines:
            self.canvas.create_line(0, ln.baseline * z, self.img.shape[1] * z, ln.baseline * z,
                                    fill="#3c3", dash=(4, 4), tags="ov")
        for i, p in enumerate(self.seg.pieces):
            sel = i in self.selected
            col = "#e22" if sel else ("#1a1" if p.label else "#f90")
            self.canvas.create_rectangle(p.x0 * z, p.y0 * z, p.x1 * z, p.y1 * z, outline=col,
                                         width=3 if sel else 1, tags="ov")
            if p.label:
                self.canvas.create_text(p.x0 * z + 1, p.y0 * z - 2, text=p.label, anchor="sw",
                                        fill="#060", font=("Segoe UI", max(8, int(12 * min(1.5, z + 0.3))), "bold"),
                                        tags="ov")

    def piece_at(self, x, y):
        best = None
        for i, p in enumerate(self.seg.pieces):
            if p.x0 - 2 <= x <= p.x1 + 2 and p.y0 - 2 <= y <= p.y1 + 2:
                area = (p.x1 - p.x0) * (p.y1 - p.y0)
                if best is None or area < best[0]:
                    best = (area, i)
        return None if best is None else best[1]

    def on_click(self, e, add):
        x = self.canvas.canvasx(e.x) / self.zoom
        y = self.canvas.canvasy(e.y) / self.zoom
        i = self.piece_at(x, y)
        if i is None:
            if not add:
                self.selected = []
        elif add:
            if i in self.selected:
                self.selected.remove(i)
            else:
                self.selected.append(i)
        else:
            self.selected = [i]
            self.label_var.set(self.seg.pieces[i].label)
        self.redraw()
        self.entry.focus_set()
        self.entry.select_range(0, "end")

    def apply_label(self, text=None):
        text = self.label_var.get().strip() if text is None else text
        if not self.selected:
            return
        if len(self.selected) > 1:
            # объединяем выбранные кусочки в один
            ps = [self.seg.pieces[i] for i in self.selected]
            merged = Piece(min(p.x0 for p in ps), min(p.y0 for p in ps), max(p.x1 for p in ps),
                           max(p.y1 for p in ps), ps[0].line, [c for p in ps for c in p.comp_ids], text)
            for i in sorted(self.selected, reverse=True):
                del self.seg.pieces[i]
            self.seg.pieces.append(merged)
            self.seg.pieces.sort(key=lambda p: (p.line, p.x0))
            nxt = None
        else:
            i = self.selected[0]
            self.seg.pieces[i].label = text
            order = sorted(range(len(self.seg.pieces)), key=lambda j: (self.seg.pieces[j].line, self.seg.pieces[j].x0))
            pos = order.index(i)
            nxt = order[pos + 1] if pos + 1 < len(order) else None
        # переходим к следующему кусочку — удобно подписывать подряд
        self.selected = [nxt] if nxt is not None else []
        self.label_var.set(self.seg.pieces[nxt].label if nxt is not None else "")
        self.redraw()
        self.entry.select_range(0, "end")

    def recognize(self):
        crops = ocr.crop_lines(self.seg)
        if not crops:
            messagebox.showinfo("Распознавание", "На странице не найдено строк.", parent=self)
            return
        key = self.app.api_key()

        def done(lines, err):
            if err:
                messagebox.showerror("Распознавание", str(err), parent=self)
                return
            self.text.delete("1.0", "end")
            self.text.insert("1.0", "\n".join(lines))
            self.autolabel()

        self.info.config(text=f"Распознаю {len(crops)} строк…")
        self.app.run_async(lambda: ocr.recognize_lines(crops, key), done, "Распознаю строки…")

    def autolabel(self):
        msg = auto_label(self.seg, self.text.get("1.0", "end"))
        self.info.config(text=msg)
        self.redraw()

    def commit(self):
        n = 0
        for i, p in enumerate(self.seg.pieces):
            if p.label:
                g = self.seg.make_glyph([i], src="тетрадь")
                if g is not None:
                    self.app.profile.add(p.label, g)
                    n += 1
        if not n:
            messagebox.showinfo("Почерк", "Нет подписанных кусочков.", parent=self)
            return
        self.app.profile.save()
        if self.on_done:
            self.on_done()
        messagebox.showinfo("Почерк", f"Добавлено образцов: {n}", parent=self)
        for p in self.seg.pieces:
            p.label = ""
        self.redraw()


# =====================================================================
class RenderTab(ttk.Frame):
    FIELDS = [
        # (атрибут, подпись, тип, параметры)
        ("paper", "Бумага", "combo", ["клетка", "линейка", "чистый"]),
        ("page_w", "Ширина листа, мм", "float", (60, 400)),
        ("page_h", "Высота листа, мм", "float", (60, 500)),
        ("line_cells", "Строка через N клеток", "int", (1, 4)),
        ("ruling", "Шаг линейки, мм", "float", (5, 15)),
        ("margin_side", "Поля", "combo", ["справа", "слева", "нет"]),
        ("margin_w", "Ширина полей, мм", "float", (0, 60)),
        ("xheight", "Высота строчных, мм", "float", (1.0, 10.0)),
        ("letter_spacing", "Между буквами", "float", (-0.3, 1.0)),
        ("word_spacing", "Между словами", "float", (0.3, 3.0)),
        ("slant", "Доп. наклон, °", "float", (-30, 30)),
        ("messiness", "Небрежность (0–2)", "float", (0, 2)),
        ("ligatures", "Брать слоги из тетради (0–1)", "float", (0, 1)),
        ("indent", "Красная строка, мм", "float", (0, 40)),
        ("top", "Отступ сверху, мм", "float", (0, 60)),
        ("seed", "Вариант (число)", "int", (0, 999999)),
    ]

    def __init__(self, master, app: App):
        super().__init__(master, padding=8)
        self.app = app
        self.pages = []
        self.page_i = 0
        st = Settings(**{k: v for k, v in app.cfg.get("render", {}).items() if k in Settings.__dataclass_fields__})

        left = ttk.Frame(self)
        left.pack(side="left", fill="y")
        tb = ttk.Frame(left)
        tb.pack(fill="x")
        ttk.Label(tb, text="Текст:", style="Head.TLabel").pack(side="left")
        ttk.Button(tb, text="Открыть файл (txt, docx, pdf)…", command=self.open_text).pack(side="right")
        self.text = tk.Text(left, width=48, height=9, wrap="word", font=("Segoe UI", 10), undo=True)
        self.text.pack(fill="both", expand=False, pady=4)
        self.text.insert("1.0", app.cfg.get("last_text", "Классная работа.\nВставьте сюда свой текст или откройте файл."))

        form = ttk.LabelFrame(left, text=" Настройки тетради ", padding=6)
        form.pack(fill="x")
        self.vars = {}
        for r, (attr, label, kind, opt) in enumerate(self.FIELDS):
            ttk.Label(form, text=label).grid(row=r // 2, column=(r % 2) * 2, sticky="w", padx=(0, 4), pady=1)
            val = getattr(st, attr)
            if kind == "combo":
                v = tk.StringVar(value=val)
                w = ttk.Combobox(form, textvariable=v, values=opt, width=9, state="readonly")
            else:
                v = tk.StringVar(value=str(val))
                w = ttk.Spinbox(form, textvariable=v, from_=opt[0], to=opt[1],
                                increment=1 if kind == "int" else 0.05 if opt[1] <= 3 else 0.5, width=9)
            w.grid(row=r // 2, column=(r % 2) * 2 + 1, sticky="w", pady=1, padx=(0, 10))
            self.vars[attr] = (v, kind)
        r = len(self.FIELDS) // 2 + 1
        self.ink = tk.StringVar(value=st.ink)
        self.ink_btn = tk.Button(form, text="Цвет чернил", bg=st.ink, fg="white", command=self.pick_ink)
        self.ink_btn.grid(row=r, column=0, sticky="w", pady=4)
        self.draw_paper = tk.BooleanVar(value=st.draw_paper)
        ttk.Checkbutton(form, text="Рисовать клетку/линии в SVG", variable=self.draw_paper).grid(
            row=r, column=1, columnspan=3, sticky="w")

        out = ttk.LabelFrame(left, text=" Сохранение ", padding=6)
        out.pack(fill="x", pady=6)
        self.save_png = tk.BooleanVar(value=False)
        self.save_pdf = tk.BooleanVar(value=False)
        ttk.Checkbutton(out, text="ещё PNG (300 dpi)", variable=self.save_png).pack(side="left")
        ttk.Checkbutton(out, text="ещё PDF для печати", variable=self.save_pdf).pack(side="left", padx=6)
        bb = ttk.Frame(left)
        bb.pack(fill="x")
        ttk.Button(bb, text="Предпросмотр", style="Big.TButton", command=self.preview).pack(side="left", fill="x", expand=True)
        ttk.Button(bb, text="Другой вариант", style="Big.TButton", command=self.reroll).pack(side="left", padx=4)
        ttk.Button(bb, text="Сохранить SVG…", style="Big.TButton", command=self.save).pack(side="left", fill="x", expand=True)
        self.warn = ttk.Label(left, text="", foreground="#b33", wraplength=420, justify="left")
        self.warn.pack(anchor="w", pady=4)

        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))
        nav = ttk.Frame(right)
        nav.pack(fill="x")
        ttk.Button(nav, text="◀", width=3, command=lambda: self.goto(self.page_i - 1)).pack(side="left")
        self.page_lbl = ttk.Label(nav, text="—")
        self.page_lbl.pack(side="left", padx=6)
        ttk.Button(nav, text="▶", width=3, command=lambda: self.goto(self.page_i + 1)).pack(side="left")
        self.canvas = tk.Canvas(right, bg="#bbb", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, pady=4)
        self.canvas.bind("<Configure>", lambda e: self.show_page())

    def pick_ink(self):
        c = colorchooser.askcolor(self.ink.get(), title="Цвет чернил")[1]
        if c:
            self.ink.set(c)
            self.ink_btn.config(bg=c)

    def settings(self) -> Settings:
        kw = {}
        for attr, (v, kind) in self.vars.items():
            s = v.get().replace(",", ".")
            try:
                kw[attr] = int(float(s)) if kind == "int" else float(s) if kind == "float" else s
            except ValueError:
                raise ValueError(f"Неверное значение: {attr} = {s}")
        kw["ink"] = self.ink.get()
        kw["draw_paper"] = self.draw_paper.get()
        return Settings(**kw)

    def store_settings(self):
        try:
            self.app.cfg["render"] = self.settings().to_dict()
        except Exception:
            pass
        self.app.cfg["last_text"] = self.text.get("1.0", "end-1c")[:20000]

    def open_text(self):
        f = filedialog.askopenfilename(title="Файл с текстом", filetypes=TEXT_TYPES)
        if f:
            t = read_text(f)
            self.text.delete("1.0", "end")
            self.text.insert("1.0", t)

    def build(self):
        prof = self.app.profile
        if not prof.glyphs:
            raise ValueError("Почерк пустой — сначала заполните вкладку «Мой почерк».")
        text = self.text.get("1.0", "end-1c")
        r = Renderer(prof, self.settings())
        self.app.busy()
        try:
            self.pages = r.render(text)
        finally:
            self.app.busy(False)
        if r.missing:
            self.warn.config(text="Нет в почерке (оставлены пробелы): " + " ".join(sorted(r.missing)) +
                                  "\nДобавьте их через шаблон или разметку тетради.")
        else:
            self.warn.config(text="")
        self.store_settings()

    def preview(self):
        self.build()
        self.page_i = 0
        self.show_page()

    def reroll(self):
        v, _ = self.vars["seed"]
        try:
            v.set(str(int(float(v.get())) + 1))
        except ValueError:
            v.set("1")
        self.preview()

    def goto(self, i):
        if self.pages:
            self.page_i = max(0, min(len(self.pages) - 1, i))
            self.show_page()

    def show_page(self):
        if not self.pages:
            return
        cw, ch = max(self.canvas.winfo_width(), 100), max(self.canvas.winfo_height(), 100)
        s = self.pages[0].settings
        ppm = min((cw - 20) / s.page_w, (ch - 20) / s.page_h) * 1.0
        img = page_to_image(self.pages[self.page_i], px_per_mm=max(1.0, ppm), draw_paper=True)
        self._tk = ImageTk.PhotoImage(img)
        self.canvas.delete("all")
        self.canvas.create_image(cw // 2, ch // 2, image=self._tk)
        self.page_lbl.config(text=f"Страница {self.page_i + 1} из {len(self.pages)}")

    def save(self):
        if not self.pages:
            self.build()
        out = filedialog.askdirectory(title="Папка для SVG-страниц")
        if not out:
            return
        self.app.busy()
        try:
            imgs = []
            for i, pg in enumerate(self.pages, 1):
                with open(os.path.join(out, f"страница_{i:03d}.svg"), "w", encoding="utf-8") as f:
                    f.write(page_to_svg(pg))
                if self.save_png.get() or self.save_pdf.get():
                    im = page_to_image(pg, px_per_mm=300 / 25.4)
                    imgs.append(im)
                    if self.save_png.get():
                        im.save(os.path.join(out, f"страница_{i:03d}.png"), dpi=(300, 300))
            if self.save_pdf.get() and imgs:
                imgs[0].save(os.path.join(out, "тетрадь.pdf"), save_all=True, append_images=imgs[1:], resolution=300)
        finally:
            self.app.busy(False)
        messagebox.showinfo("Готово", f"Сохранено страниц: {len(self.pages)}\n{out}")
        open_folder(out)


# =====================================================================
class VectorizeTab(ttk.Frame):
    def __init__(self, master, app: App):
        super().__init__(master, padding=8)
        self.app = app
        left = ttk.Frame(self)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="Фото или сканы страниц тетради:", style="Head.TLabel").pack(anchor="w")
        self.files = tk.Listbox(left, width=50, height=12, selectmode="extended")
        self.files.pack(fill="x", pady=4)
        self.files.bind("<<ListboxSelect>>", lambda e: self.preview())
        bb = ttk.Frame(left)
        bb.pack(fill="x")
        ttk.Button(bb, text="Добавить…", command=self.add).pack(side="left")
        ttk.Button(bb, text="Убрать", command=self.remove).pack(side="left", padx=4)
        opt = ttk.LabelFrame(left, text=" Настройки ", padding=6)
        opt.pack(fill="x", pady=8)
        self.sens = tk.DoubleVar(value=0.5)
        ttk.Label(opt, text="Чувствительность (светлые штрихи ↔ меньше мусора):").pack(anchor="w")
        ttk.Scale(opt, from_=0, to=1, variable=self.sens, command=lambda e: None).pack(fill="x")
        self.rm = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="Убрать клетку / линейку / поля", variable=self.rm).pack(anchor="w")
        self.color_mode = tk.StringVar(value="original")
        ttk.Radiobutton(opt, text="Цвет чернил как на фото", value="original", variable=self.color_mode).pack(anchor="w")
        r = ttk.Frame(opt)
        r.pack(anchor="w")
        ttk.Radiobutton(r, text="Один цвет:", value="fixed", variable=self.color_mode).pack(side="left")
        self.color = tk.StringVar(value="#1b2a80")
        self.cbtn = tk.Button(r, text="  ", bg=self.color.get(), width=3, command=self.pick)
        self.cbtn.pack(side="left", padx=4)
        self.bg = tk.BooleanVar(value=False)
        ttk.Checkbutton(opt, text="Белый фон в SVG", variable=self.bg).pack(anchor="w")
        ttk.Button(left, text="Обновить предпросмотр", command=self.preview).pack(fill="x")
        ttk.Button(left, text="Преобразовать в SVG…", style="Big.TButton", command=self.run).pack(fill="x", pady=6)
        ttk.Label(left, wraplength=360, foreground="#555", justify="left", text=(
            "Каждая страница превращается в векторный SVG: только рукописный текст, "
            "без клетки и теней. Его можно масштабировать без потери качества, "
            "открывать в Inkscape/Illustrator/Figma.")).pack(anchor="w")
        self.canvas = tk.Canvas(self, bg="#bbb", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True, padx=(10, 0))

    def pick(self):
        c = colorchooser.askcolor(self.color.get())[1]
        if c:
            self.color.set(c)
            self.cbtn.config(bg=c)
            self.color_mode.set("fixed")

    def add(self):
        for f in filedialog.askopenfilenames(title="Страницы тетради", filetypes=IMG_TYPES):
            self.files.insert("end", f)
        if self.files.size():
            self.files.selection_clear(0, "end")
            self.files.selection_set(self.files.size() - 1)
            self.preview()

    def remove(self):
        for i in reversed(self.files.curselection()):
            self.files.delete(i)

    def preview(self):
        sel = self.files.curselection() or ((0,) if self.files.size() else ())
        if not sel:
            return
        self.app.busy()
        try:
            img = load_pages(self.files.get(sel[0]))[0]
            k = 1600 / max(img.shape[:2])
            if k < 1:
                import cv2
                img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
            m = ink_mask(img, self.sens.get(), self.rm.get(), min_area=max(5, img.size // 900000))
        finally:
            self.app.busy(False)
        rgb = np.full(img.shape, 255, np.uint8)
        if self.color_mode.get() == "original":
            rgb[m > 0] = img[m > 0][:, ::-1]
        else:
            c = self.color.get().lstrip("#")
            rgb[m > 0] = (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
        im = Image.fromarray(rgb)
        cw, ch = max(self.canvas.winfo_width(), 200), max(self.canvas.winfo_height(), 200)
        im = fit_image(im, cw - 10, ch - 10)
        self._tk = ImageTk.PhotoImage(im)
        self.canvas.delete("all")
        self.canvas.create_image(cw // 2, ch // 2, image=self._tk)

    def run(self):
        files = list(self.files.get(0, "end"))
        if not files:
            messagebox.showinfo("SVG", "Добавьте фото страниц.")
            return
        out = filedialog.askdirectory(title="Папка для SVG")
        if not out:
            return
        self.app.busy()
        n = 0
        try:
            for f in files:
                base = os.path.splitext(os.path.basename(f))[0]
                pages = load_pages(f)
                for pi, img in enumerate(pages, 1):
                    svg = vectorize_page(img, self.sens.get(), self.rm.get(), self.color_mode.get(),
                                         self.color.get(), self.bg.get())
                    name = base + (f"_{pi:03d}" if len(pages) > 1 else "") + ".svg"
                    with open(os.path.join(out, name), "w", encoding="utf-8") as fh:
                        fh.write(svg)
                    n += 1
        finally:
            self.app.busy(False)
        messagebox.showinfo("Готово", f"Создано SVG: {n}\n{out}")
        open_folder(out)


# =====================================================================
class RecognizeTab(ttk.Frame):
    """Фото тетради -> текст (ИИ Claude) -> правка -> переписать своим почерком."""

    def __init__(self, master, app: App):
        super().__init__(master, padding=8)
        self.app = app
        left = ttk.Frame(self)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="Страницы тетради (по порядку):", style="Head.TLabel").pack(anchor="w")
        self.files = tk.Listbox(left, width=46, height=10, selectmode="extended")
        self.files.pack(fill="x", pady=4)
        bb = ttk.Frame(left)
        bb.pack(fill="x")
        ttk.Button(bb, text="Добавить…", command=self.add).pack(side="left")
        ttk.Button(bb, text="Убрать", command=self.remove).pack(side="left", padx=4)
        ttk.Button(bb, text="▲", width=3, command=lambda: self.move(-1)).pack(side="left")
        ttk.Button(bb, text="▼", width=3, command=lambda: self.move(1)).pack(side="left", padx=2)

        acc = ttk.LabelFrame(left, text=" Доступ к ИИ (Claude API) ", padding=6)
        acc.pack(fill="x", pady=8)
        ttk.Label(acc, text="Ключ API (можно оставить пустым, если задан\n"
                            "ANTHROPIC_API_KEY или выполнен `ant auth login`):",
                  justify="left").pack(anchor="w")
        self.key = tk.StringVar(value=app.cfg.get("api_key", ""))
        ttk.Entry(acc, textvariable=self.key, show="•", width=44).pack(fill="x", pady=2)
        self.remember = tk.BooleanVar(value=bool(app.cfg.get("api_key")))
        ttk.Checkbutton(acc, text="Запомнить ключ на этом компьютере", variable=self.remember,
                        command=self.store_key).pack(anchor="w")
        ttk.Label(acc, foreground="#555", wraplength=330, justify="left", text=(
            "Фото страниц отправляются в Anthropic для распознавания. "
            "Запросы платные (по тарифам Claude API).")).pack(anchor="w", pady=(4, 0))

        ttk.Button(left, text="Распознать текст", style="Big.TButton",
                   command=self.run).pack(fill="x", pady=(4, 2))
        self.progress = ttk.Label(left, text="", foreground="#2a6", wraplength=330)
        self.progress.pack(anchor="w")

        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))
        ttk.Label(right, text="Распознанный текст (можно править):", style="Head.TLabel").pack(anchor="w")
        self.text = tk.Text(right, wrap="word", font=("Segoe UI", 11), undo=True)
        self.text.pack(fill="both", expand=True, pady=4)
        rb = ttk.Frame(right)
        rb.pack(fill="x")
        ttk.Button(rb, text="Переписать моим почерком →", style="Big.TButton",
                   command=self.to_render).pack(side="left")
        ttk.Button(rb, text="Сохранить текст…", command=self.save).pack(side="left", padx=6)
        ttk.Label(right, foreground="#555", wraplength=640, justify="left", text=(
            "[?] — слово, которое ИИ не смог разобрать. Перед переписыванием "
            "проверьте текст: распознавание почерка не бывает идеальным.")).pack(anchor="w", pady=4)

    def store_key(self):
        if self.remember.get() and self.key.get().strip():
            self.app.cfg["api_key"] = self.key.get().strip()
        else:
            self.app.cfg.pop("api_key", None)
        self.app.save_cfg()

    def add(self):
        for f in filedialog.askopenfilenames(title="Фото страниц тетради", filetypes=IMG_TYPES):
            self.files.insert("end", f)

    def remove(self):
        for i in reversed(self.files.curselection()):
            self.files.delete(i)

    def move(self, d):
        sel = self.files.curselection()
        if len(sel) != 1:
            return
        i, j = sel[0], sel[0] + d
        if 0 <= j < self.files.size():
            v = self.files.get(i)
            self.files.delete(i)
            self.files.insert(j, v)
            self.files.selection_set(j)

    def run(self):
        files = list(self.files.get(0, "end"))
        if not files:
            messagebox.showinfo("Распознавание", "Добавьте фото страниц.")
            return
        if self.remember.get():
            self.store_key()
        key = self.app.api_key()
        self.text.delete("1.0", "end")

        self._prog = "Распознаю…"
        self._running = True

        def work():
            parts = []
            for fi, f in enumerate(files, 1):
                pages = load_pages(f)
                for pi, img in enumerate(pages, 1):
                    self._prog = f"Распознаю: файл {fi}/{len(files)}, стр. {pi}/{len(pages)}…"
                    parts.append(ocr.recognize_page(img, key))
            return parts

        def tick():  # фоновый поток только пишет строку, окно обновляем отсюда
            if self._running:
                self.progress.config(text=self._prog)
                self.after(200, tick)

        tick()

        def done(parts, err):
            self._running = False
            if parts:
                self.text.insert("1.0", "\n\n".join(parts))
            if err:
                self.progress.config(text="")
                messagebox.showerror("Распознавание", str(err))
            else:
                self.progress.config(text=f"Готово: страниц {len(parts)}.")

        self.app.run_async(work, done, "Распознаю тетрадь…")

    def to_render(self):
        t = self.text.get("1.0", "end-1c").strip()
        if not t:
            return
        rt = self.app.tab_render
        rt.text.delete("1.0", "end")
        rt.text.insert("1.0", t)
        self.app.nb.select(rt)
        rt.preview()

    def save(self):
        f = filedialog.asksaveasfilename(title="Сохранить текст", defaultextension=".txt",
                                         filetypes=[("Текст", "*.txt"), ("Word", "*.docx")])
        if not f:
            return
        t = self.text.get("1.0", "end-1c")
        if f.lower().endswith(".docx"):
            import docx
            d = docx.Document()
            for line in t.split("\n"):
                d.add_paragraph(line)
            d.save(f)
        else:
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(t)


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
