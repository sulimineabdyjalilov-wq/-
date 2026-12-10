"""«Мой бюджет» — программа учёта личных финансов для ПК.

Запуск:  python budget.py
Данные хранятся в файле budget.db рядом с программой.
"""
import os
import sys
import tkinter as tk
from datetime import date
from tkinter import messagebox, ttk

from db import Budget, BudgetError

MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль",
          "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
KIND_LABEL = {"income": "Доход", "expense": "Расход"}
COLORS = ["#4C78A8", "#F58518", "#54A24B", "#E45756", "#72B7B2", "#EECA3B",
          "#B279A2", "#FF9DA6", "#9D755D", "#BAB0AC", "#2F4B7C", "#A05195"]
GREEN, RED, AMBER = "#2E7D32", "#C62828", "#EF8F00"


def money(x):
    return f"{x:,.2f}".replace(",", " ").replace(".", ",")


def parse_amount(text):
    text = text.strip().replace(" ", "").replace(",", ".")
    try:
        return float(text)
    except ValueError:
        raise BudgetError("Введите сумму числом, например 1500 или 99,90.") from None


def data_path():
    base = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
    return os.path.join(base, "budget.db")


# ====================================================================
class App(tk.Tk):
    def __init__(self, db_path=None):
        super().__init__()
        self.title("Мой бюджет")
        self.geometry("1080x680")
        self.minsize(900, 560)
        self.db = Budget(db_path or data_path())
        today = date.today()
        self.year, self.month = today.year, today.month

        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Treeview", rowheight=26)
        style.configure("Big.TLabel", font=("Segoe UI", 13, "bold"))
        style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"))

        self._build_header()
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.tabs = [TransactionsTab(self), AccountsTab(self), LimitsTab(self),
                     StatsTab(self), SettingsTab(self)]
        for t in self.tabs:
            self.nb.add(t, text=t.TITLE)
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self.refresh())
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.refresh()

    def _build_header(self):
        bar = ttk.Frame(self, padding=8)
        bar.pack(fill="x")
        ttk.Button(bar, text="◀", width=3, command=lambda: self.shift_month(-1)).pack(side="left")
        self.month_lbl = ttk.Label(bar, style="Big.TLabel", width=16, anchor="center")
        self.month_lbl.pack(side="left", padx=4)
        ttk.Button(bar, text="▶", width=3, command=lambda: self.shift_month(1)).pack(side="left")
        ttk.Button(bar, text="Сегодня", command=self.go_today).pack(side="left", padx=8)
        self.summary_lbl = ttk.Label(self, font=("Segoe UI", 11), padding=(10, 0, 10, 6))
        self.summary_lbl.pack(fill="x")

    def shift_month(self, d):
        m = self.month - 1 + d
        self.year += m // 12
        self.month = m % 12 + 1
        self.refresh()

    def go_today(self):
        t = date.today()
        self.year, self.month = t.year, t.month
        self.refresh()

    def refresh(self):
        self.month_lbl.config(text=f"{MONTHS[self.month - 1]} {self.year}")
        inc, exp = self.db.month_summary(self.year, self.month)
        total = sum(a["balance_base"] for a in self.db.accounts())
        cur = self.db.base_currency()
        self.summary_lbl.config(
            text=f"Доходы: {money(inc)}     Расходы: {money(exp)}     "
                 f"Итог месяца: {money(inc - exp)}     Всего на счетах: {money(total)} {cur}")
        current = self.nb.nametowidget(self.nb.select())
        current.refresh()

    def error(self, e):
        messagebox.showerror("Ошибка", str(e), parent=self)

    def _on_close(self):
        self.db.close()
        self.destroy()


# ====================================================================
class Tab(ttk.Frame):
    TITLE = ""

    def __init__(self, app):
        super().__init__(app.nb, padding=8)
        self.app = app
        self.db = app.db

    def refresh(self):
        pass

    def make_tree(self, parent, columns, widths, anchors=None):
        frame = ttk.Frame(parent)
        tree = ttk.Treeview(frame, columns=[c for c, _ in columns], show="headings", selectmode="browse")
        for (key, title), w in zip(columns, widths):
            tree.heading(key, text=title)
            tree.column(key, width=w, anchor=(anchors or {}).get(key, "w"), stretch=key == columns[-1][0])
        sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tree.tag_configure("income", foreground=GREEN)
        tree.tag_configure("expense", foreground=RED)
        return frame, tree


# ====================================================================
class TransactionsTab(Tab):
    TITLE = "  Операции  "

    def __init__(self, app):
        super().__init__(app)
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 6))
        ttk.Button(top, text="+ Расход", style="Accent.TButton",
                   command=lambda: self.edit(None, "expense")).pack(side="left")
        ttk.Button(top, text="+ Доход", style="Accent.TButton",
                   command=lambda: self.edit(None, "income")).pack(side="left", padx=6)
        ttk.Button(top, text="Изменить", command=self.edit_selected).pack(side="left", padx=(18, 0))
        ttk.Button(top, text="Удалить", command=self.delete_selected).pack(side="left", padx=6)

        ttk.Label(top, text="Счёт:").pack(side="left", padx=(24, 4))
        self.acc_filter = ttk.Combobox(top, state="readonly", width=18)
        self.acc_filter.pack(side="left")
        self.acc_filter.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Label(top, text="Тип:").pack(side="left", padx=(12, 4))
        self.kind_filter = ttk.Combobox(top, state="readonly", width=10, values=["Все", "Расходы", "Доходы"])
        self.kind_filter.current(0)
        self.kind_filter.pack(side="left")
        self.kind_filter.bind("<<ComboboxSelected>>", lambda e: self.refresh())

        cols = [("date", "Дата"), ("kind", "Тип"), ("category", "Категория"), ("account", "Счёт"),
                ("amount", "Сумма"), ("note", "Комментарий")]
        frame, self.tree = self.make_tree(self, cols, [100, 80, 160, 150, 140, 300], {"amount": "e"})
        frame.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda e: self.edit_selected())
        self.tree.bind("<Delete>", lambda e: self.delete_selected())
        self.empty = ttk.Label(self, foreground="#777",
                               text="В этом месяце операций нет. Нажмите «+ Расход» или «+ Доход».")

    def refresh(self):
        accs = self.db.accounts()
        self._accs = {"Все счета": None, **{a["name"]: a["id"] for a in accs}}
        cur = self.acc_filter.get() or "Все счета"
        self.acc_filter["values"] = list(self._accs)
        self.acc_filter.set(cur if cur in self._accs else "Все счета")
        kind = {"Расходы": "expense", "Доходы": "income"}.get(self.kind_filter.get())

        self.tree.delete(*self.tree.get_children())
        rows = self.db.transactions(self.app.year, self.app.month, self._accs[self.acc_filter.get()], kind)
        for r in rows:
            sign = "+" if r["kind"] == "income" else "−"
            self.tree.insert("", "end", iid=str(r["id"]), tags=(r["kind"],), values=(
                r["date"], KIND_LABEL[r["kind"]], r["category"], r["account"],
                f"{sign}{money(r['amount'])} {r['currency']}", r["note"]))
        if rows:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.5, anchor="center")

    def selected_id(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def edit_selected(self):
        tx_id = self.selected_id()
        if tx_id is None:
            messagebox.showinfo("Операции", "Выберите операцию в списке.", parent=self)
            return
        self.edit(tx_id)

    def delete_selected(self):
        tx_id = self.selected_id()
        if tx_id and messagebox.askyesno("Удаление", "Удалить выбранную операцию?", parent=self):
            self.db.delete_transaction(tx_id)
            self.app.refresh()

    def edit(self, tx_id, kind="expense"):
        if not self.db.accounts():
            self.app.error("Сначала создайте счёт на вкладке «Счета».")
            return
        tx = None
        if tx_id:
            tx = next(r for r in self.db.transactions() if r["id"] == tx_id)
            kind = tx["kind"]
        TransactionDialog(self.app, kind, tx)


class TransactionDialog(tk.Toplevel):
    def __init__(self, app, kind, tx=None):
        super().__init__(app)
        self.app, self.db, self.tx = app, app.db, tx
        self.title(("Изменить " if tx else "Новый ") + ("доход" if kind == "income" else "расход"))
        self.resizable(False, False)
        self.transient(app)
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both")

        self.kind = tk.StringVar(value=kind)
        kf = ttk.Frame(f)
        kf.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        ttk.Radiobutton(kf, text="Расход", value="expense", variable=self.kind,
                        command=self._fill_categories).pack(side="left")
        ttk.Radiobutton(kf, text="Доход", value="income", variable=self.kind,
                        command=self._fill_categories).pack(side="left", padx=12)

        self.accs = {f"{a['name']} ({a['currency']})": a for a in self.db.accounts()}
        self.vars = {}
        fields = [("Дата (ГГГГ-ММ-ДД)", "date"), ("Сумма", "amount"), ("Счёт", "account"),
                  ("Категория", "category"), ("Комментарий", "note")]
        for i, (label, key) in enumerate(fields, start=1):
            ttk.Label(f, text=label).grid(row=i, column=0, sticky="w", pady=4, padx=(0, 10))
            if key in ("account", "category"):
                w = ttk.Combobox(f, state="readonly", width=30)
            else:
                w = ttk.Entry(f, width=33)
            w.grid(row=i, column=1, sticky="we", pady=4)
            self.vars[key] = w
        self.vars["account"]["values"] = list(self.accs)

        if tx:
            self.vars["date"].insert(0, tx["date"])
            self.vars["amount"].insert(0, f"{tx['amount']:g}".replace(".", ","))
            self.vars["note"].insert(0, tx["note"])
            self.vars["account"].set(next(k for k, a in self.accs.items() if a["id"] == tx["account_id"]))
        else:
            today = date.today()
            d = today if (today.year, today.month) == (app.year, app.month) else date(app.year, app.month, 1)
            self.vars["date"].insert(0, d.isoformat())
            base = self.db.base_currency()
            self.vars["account"].set(next((k for k, a in self.accs.items() if a["currency"] == base),
                                          next(iter(self.accs))))
        self._fill_categories(tx["category_id"] if tx else None)

        bf = ttk.Frame(f)
        bf.grid(row=len(fields) + 1, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(bf, text="Отмена", command=self.destroy).pack(side="right")
        ttk.Button(bf, text="Сохранить", style="Accent.TButton", command=self.save).pack(side="right", padx=6)
        self.bind("<Return>", lambda e: self.save())
        self.bind("<Escape>", lambda e: self.destroy())
        self.vars["amount"].focus_set()
        self.grab_set()

    def _fill_categories(self, select_id=None):
        self.cats = {c["name"]: c for c in self.db.categories(self.kind.get())}
        box = self.vars["category"]
        box["values"] = list(self.cats)
        name = next((n for n, c in self.cats.items() if c["id"] == select_id), None)
        if name:
            box.set(name)
        elif self.cats:
            box.current(0)
        else:
            box.set("")

    def save(self):
        try:
            amount = parse_amount(self.vars["amount"].get())
            day = self.vars["date"].get().strip()
            acc = self.accs[self.vars["account"].get()]
            cat_name = self.vars["category"].get()
            if cat_name not in self.cats:
                raise BudgetError("Выберите категорию (их можно добавить на вкладке «Настройки»).")
            cat = self.cats[cat_name]
            kind = self.kind.get()
            Budget._check_tx(day, amount)

            if kind == "expense" and cat["limit"] > 0:
                y, m = int(day[:4]), int(day[5:7])
                extra = amount * acc["rate"]
                if self.tx and self.tx["category_id"] == cat["id"] and self.tx["date"][:7] == day[:7]:
                    extra -= self.tx["amount"] * self.tx["rate"]
                spent, limit = self.db.limit_status(cat["id"], y, m, extra)
                if spent > limit:
                    cur = self.db.base_currency()
                    if not messagebox.askyesno(
                            "Превышение лимита",
                            f"Лимит по категории «{cat['name']}»: {money(limit)} {cur}.\n"
                            f"После этой операции будет потрачено {money(spent)} {cur} "
                            f"(перерасход {money(spent - limit)} {cur}).\n\nВсё равно сохранить?",
                            icon="warning", parent=self):
                        return

            args = (day, kind, acc["id"], cat["id"], amount, self.vars["note"].get())
            if self.tx:
                self.db.update_transaction(self.tx["id"], *args)
            else:
                self.db.add_transaction(*args)
        except BudgetError as e:
            messagebox.showerror("Ошибка", str(e), parent=self)
            return
        self.destroy()
        self.app.refresh()


# ====================================================================
class AccountsTab(Tab):
    TITLE = "  Счета  "

    def __init__(self, app):
        super().__init__(app)
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 6))
        ttk.Button(top, text="+ Новый счёт", style="Accent.TButton", command=lambda: self.edit(None)).pack(side="left")
        ttk.Button(top, text="Изменить", command=self.edit_selected).pack(side="left", padx=6)
        ttk.Button(top, text="Удалить", command=self.delete_selected).pack(side="left")
        cols = [("name", "Счёт"), ("currency", "Валюта"), ("initial", "Начальный остаток"),
                ("balance", "Баланс"), ("base", "В базовой валюте")]
        frame, self.tree = self.make_tree(self, cols, [220, 80, 160, 160, 180],
                                          {"initial": "e", "balance": "e", "base": "e"})
        frame.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda e: self.edit_selected())
        self.total = ttk.Label(self, style="Big.TLabel")
        self.total.pack(anchor="e", pady=(8, 0))

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        base = self.db.base_currency()
        self._rows = {}
        for a in self.db.accounts():
            self._rows[str(a["id"])] = a
            self.tree.insert("", "end", iid=str(a["id"]), values=(
                a["name"], a["currency"], money(a["initial"]), money(a["balance"]),
                f"{money(a['balance_base'])} {base}"))
        total = sum(a["balance_base"] for a in self._rows.values())
        self.total.config(text=f"Всего: {money(total)} {base}")

    def edit_selected(self):
        sel = self.tree.selection()
        if sel:
            self.edit(self._rows[sel[0]])

    def delete_selected(self):
        sel = self.tree.selection()
        if sel and messagebox.askyesno("Удаление", "Удалить выбранный счёт?", parent=self):
            try:
                self.db.delete_account(int(sel[0]))
            except BudgetError as e:
                self.app.error(e)
            self.app.refresh()

    def edit(self, acc):
        fields = [("name", "Название", acc["name"] if acc else ""),
                  ("initial", "Начальный остаток", f"{acc['initial']:g}" if acc else "0")]
        if not acc:
            fields.insert(1, ("currency", "Валюта", [c["code"] for c in self.db.currencies()]))

        def save(v):
            initial = parse_amount(v["initial"])
            if acc:
                self.db.update_account(acc["id"], v["name"], initial)
            else:
                self.db.add_account(v["name"], v["currency"], initial)
        FormDialog(self.app, "Изменить счёт" if acc else "Новый счёт", fields, save)


# ====================================================================
class LimitsTab(Tab):
    TITLE = "  Лимиты  "

    def __init__(self, app):
        super().__init__(app)
        ttk.Label(self, foreground="#555",
                  text="Месячные лимиты по категориям расходов. Задать лимит: двойной щелчок по строке "
                       "или вкладка «Настройки».").pack(anchor="w", pady=(0, 6))
        self.canvas = tk.Canvas(self, background="white", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.refresh())
        self.canvas.bind("<Double-1>", self._on_double)
        self._rows = []

    def refresh(self):
        c = self.canvas
        c.delete("all")
        w = max(c.winfo_width(), 600)
        cur = self.db.base_currency()
        rows = self.db.totals_by_category(self.app.year, self.app.month, "expense")
        rows = sorted(rows, key=lambda r: (r["limit"] == 0, -(r["spent"] / r["limit"] if r["limit"] else r["spent"])))
        self._rows = []
        y = 16
        bar_x, bar_w = 200, w - 200 - 260
        for r in rows:
            spent, limit = r["spent"], r["limit"]
            c.create_text(16, y + 11, text=r["name"], anchor="w", font=("Segoe UI", 11))
            c.create_rectangle(bar_x, y, bar_x + bar_w, y + 22, fill="#EEEEEE", outline="")
            if limit > 0:
                ratio = spent / limit
                color = GREEN if ratio < 0.8 else AMBER if ratio <= 1 else RED
                c.create_rectangle(bar_x, y, bar_x + bar_w * min(ratio, 1), y + 22, fill=color, outline="")
                c.create_text(bar_x + bar_w / 2, y + 11, text=f"{ratio * 100:.0f}%",
                              font=("Segoe UI", 9, "bold"), fill="#222")
                left = limit - spent
                txt = (f"{money(spent)} из {money(limit)} {cur}\n"
                       + (f"осталось {money(left)}" if left >= 0 else f"перерасход {money(-left)}"))
                c.create_text(bar_x + bar_w + 14, y + 11, text=txt, anchor="w",
                              font=("Segoe UI", 9), fill=RED if left < 0 else "#333")
            else:
                c.create_text(bar_x + bar_w / 2, y + 11, text="лимит не задан", fill="#888", font=("Segoe UI", 9))
                c.create_text(bar_x + bar_w + 14, y + 11, text=f"{money(spent)} {cur}", anchor="w",
                              font=("Segoe UI", 9))
            self._rows.append((y, y + 34, r))
            y += 42
        c.configure(scrollregion=(0, 0, w, y))

    def _on_double(self, e):
        for y0, y1, r in self._rows:
            if y0 <= e.y <= y1:
                def save(v):
                    self.db.update_category(r["id"], r["name"], parse_amount(v["limit"] or "0"))
                FormDialog(self.app, f"Лимит: {r['name']}",
                           [("limit", f"Лимит в месяц, {self.db.base_currency()} (0 = без лимита)",
                             f"{r['limit']:g}")], save)
                return


# ====================================================================
class StatsTab(Tab):
    TITLE = "  Статистика  "

    def __init__(self, app):
        super().__init__(app)
        top = ttk.Frame(self)
        top.pack(fill="x")
        self.kind = tk.StringVar(value="expense")
        ttk.Radiobutton(top, text="Расходы по категориям", value="expense", variable=self.kind,
                        command=self.refresh).pack(side="left")
        ttk.Radiobutton(top, text="Доходы по категориям", value="income", variable=self.kind,
                        command=self.refresh).pack(side="left", padx=12)
        self.canvas = tk.Canvas(self, background="white", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, pady=(6, 0))
        self.canvas.bind("<Configure>", lambda e: self.refresh())

    def refresh(self):
        c = self.canvas
        c.delete("all")
        w, h = max(c.winfo_width(), 700), max(c.winfo_height(), 450)
        self._pie(c, 0, 0, w * 0.48, h)
        self._bars(c, w * 0.5, 0, w * 0.5, h)

    def _pie(self, c, x, y, w, h):
        kind = self.kind.get()
        cur = self.db.base_currency()
        title = "Расходы" if kind == "expense" else "Доходы"
        c.create_text(x + 16, y + 18, anchor="w", font=("Segoe UI", 12, "bold"),
                      text=f"{title}: {MONTHS[self.app.month - 1].lower()} {self.app.year}")
        rows = [r for r in self.db.totals_by_category(self.app.year, self.app.month, kind) if r["spent"] > 0]
        total = sum(r["spent"] for r in rows)
        if not total:
            c.create_text(x + w / 2, y + h / 2, text="Нет данных за этот месяц", fill="#888")
            return
        size = min(w * 0.55, h - 80)
        cx, cy = x + 20 + size / 2, y + 50 + size / 2
        start = 90.0
        if len(rows) > 10:  # мелкие категории объединяем
            rows = rows[:9] + [{"name": "Остальное", "spent": sum(r["spent"] for r in rows[9:])}]
        for i, r in enumerate(rows):
            extent = -360.0 * r["spent"] / total
            color = COLORS[i % len(COLORS)]
            if abs(extent) >= 359.99:
                c.create_oval(cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2, fill=color, outline="white")
            else:
                c.create_arc(cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2, start=start,
                             extent=extent, fill=color, outline="white", width=2)
            start += extent
            ly = y + 50 + i * 24
            lx = cx + size / 2 + 20
            c.create_rectangle(lx, ly, lx + 14, ly + 14, fill=color, outline="")
            c.create_text(lx + 20, ly + 7, anchor="w", font=("Segoe UI", 9),
                          text=f"{r['name']} — {money(r['spent'])} ({r['spent'] / total * 100:.0f}%)")
        c.create_oval(cx - size * 0.28, cy - size * 0.28, cx + size * 0.28, cy + size * 0.28,
                      fill="white", outline="")
        c.create_text(cx, cy - 8, text="Итого", fill="#666", font=("Segoe UI", 9))
        c.create_text(cx, cy + 10, text=f"{money(total)} {cur}", font=("Segoe UI", 10, "bold"))

    def _bars(self, c, x, y, w, h):
        data = self.db.last_months(self.app.year, self.app.month, 6)
        c.create_text(x + 16, y + 18, anchor="w", font=("Segoe UI", 12, "bold"),
                      text="Доходы и расходы за 6 месяцев")
        top, bottom = y + 70, y + h - 50
        left, right = x + 70, x + w - 20
        peak = max([v for d in data for v in d[2:]] + [1])
        c.create_line(left, bottom, right, bottom, fill="#999")
        for k in range(5):
            val = peak * k / 4
            yy = bottom - (bottom - top) * k / 4
            c.create_line(left, yy, right, yy, fill="#EEE")
            c.create_text(left - 6, yy, text=f"{val:,.0f}".replace(",", " "), anchor="e",
                          font=("Segoe UI", 8), fill="#666")
        slot = (right - left) / len(data)
        bw = slot * 0.32
        for i, (yr, mo, inc, exp) in enumerate(data):
            sx = left + slot * i + slot * 0.15
            for j, (val, color) in enumerate(((inc, GREEN), (exp, RED))):
                bh = (bottom - top) * val / peak
                c.create_rectangle(sx + j * bw, bottom - bh, sx + (j + 1) * bw - 2, bottom, fill=color, outline="")
            c.create_text(left + slot * (i + 0.5), bottom + 14, font=("Segoe UI", 9),
                          text=f"{MONTHS[mo - 1][:3]} {str(yr)[2:]}")
        lx = left
        for text, color in (("Доходы", GREEN), ("Расходы", RED)):
            c.create_rectangle(lx, y + 40, lx + 14, y + 54, fill=color, outline="")
            c.create_text(lx + 20, y + 47, text=text, anchor="w", font=("Segoe UI", 9))
            lx += 90


# ====================================================================
class SettingsTab(Tab):
    TITLE = "  Настройки  "

    def __init__(self, app):
        super().__init__(app)
        left = ttk.LabelFrame(self, text="Категории", padding=8)
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))
        bar = ttk.Frame(left)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text="+ Категория", command=lambda: self.edit_cat(None)).pack(side="left")
        ttk.Button(bar, text="Изменить", command=self.edit_cat_selected).pack(side="left", padx=6)
        ttk.Button(bar, text="Удалить", command=self.delete_cat).pack(side="left")
        frame, self.cats = self.make_tree(left, [("name", "Название"), ("kind", "Тип"), ("limit", "Лимит в месяц")],
                                          [200, 90, 140], {"limit": "e"})
        frame.pack(fill="both", expand=True)
        self.cats.bind("<Double-1>", lambda e: self.edit_cat_selected())

        right = ttk.LabelFrame(self, text="Валюты и курсы", padding=8)
        right.pack(side="left", fill="both", expand=True)
        bar = ttk.Frame(right)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text="+ Валюта / курс", command=lambda: self.edit_cur(None)).pack(side="left")
        ttk.Button(bar, text="Изменить курс", command=self.edit_cur_selected).pack(side="left", padx=6)
        ttk.Button(bar, text="Удалить", command=self.delete_cur).pack(side="left")
        ttk.Button(bar, text="Сделать базовой", command=self.make_base).pack(side="left", padx=6)
        frame, self.curs = self.make_tree(right, [("code", "Валюта"), ("rate", "Курс")], [100, 260])
        frame.pack(fill="both", expand=True)
        self.curs.bind("<Double-1>", lambda e: self.edit_cur_selected())
        ttk.Label(right, foreground="#555", wraplength=380, justify="left",
                  text="Курс — сколько единиц базовой валюты стоит 1 единица валюты. "
                       "Все итоги, лимиты и графики считаются в базовой валюте. "
                       "Курсы задаются вручную.").pack(anchor="w", pady=(8, 0))

    def refresh(self):
        base = self.db.base_currency()
        self.cats.delete(*self.cats.get_children())
        self._cats = {}
        for c in self.db.categories():
            self._cats[str(c["id"])] = c
            lim = f"{money(c['limit'])} {base}" if c["kind"] == "expense" and c["limit"] else "—"
            self.cats.insert("", "end", iid=str(c["id"]), tags=(c["kind"],),
                             values=(c["name"], KIND_LABEL[c["kind"]], lim))
        self.curs.delete(*self.curs.get_children())
        for c in self.db.currencies():
            label = "базовая" if c["code"] == base else f"1 {c['code']} = {c['rate']:g} {base}"
            self.curs.insert("", "end", iid=c["code"], values=(c["code"], label))

    def edit_cat_selected(self):
        sel = self.cats.selection()
        if sel:
            self.edit_cat(self._cats[sel[0]])

    def edit_cat(self, cat):
        base = self.db.base_currency()
        if cat:
            fields = [("name", "Название", cat["name"])]
            if cat["kind"] == "expense":
                fields.append(("limit", f"Лимит в месяц, {base} (0 = без лимита)", f"{cat['limit']:g}"))
        else:
            fields = [("name", "Название", ""), ("kind", "Тип", ["Расход", "Доход"]),
                      ("limit", f"Лимит в месяц, {base} (только для расходов)", "0")]

        def save(v):
            limit = parse_amount(v.get("limit") or "0")
            if cat:
                self.db.update_category(cat["id"], v["name"], limit)
            else:
                kind = "income" if v["kind"] == "Доход" else "expense"
                self.db.add_category(v["name"], kind, limit if kind == "expense" else 0)
        FormDialog(self.app, "Категория", fields, save)

    def delete_cat(self):
        sel = self.cats.selection()
        if sel and messagebox.askyesno("Удаление", "Удалить категорию?", parent=self):
            try:
                self.db.delete_category(int(sel[0]))
            except BudgetError as e:
                self.app.error(e)
            self.app.refresh()

    def edit_cur_selected(self):
        sel = self.curs.selection()
        if sel:
            self.edit_cur(sel[0])

    def edit_cur(self, code):
        base = self.db.base_currency()
        if code == base:
            self.app.error("Курс базовой валюты всегда равен 1.")
            return
        fields = [("code", "Код валюты (например USD, EUR, KGS)", code or ""),
                  ("rate", f"Курс: 1 единица = ? {base}", f"{self.db.rate(code):g}" if code else "")]

        def save(v):
            self.db.set_currency(v["code"], parse_amount(v["rate"]))
        FormDialog(self.app, "Валюта", fields, save)

    def delete_cur(self):
        sel = self.curs.selection()
        if sel and messagebox.askyesno("Удаление", f"Удалить валюту {sel[0]}?", parent=self):
            try:
                self.db.delete_currency(sel[0])
            except BudgetError as e:
                self.app.error(e)
            self.app.refresh()

    def make_base(self):
        sel = self.curs.selection()
        if sel and messagebox.askyesno(
                "Базовая валюта",
                f"Сделать {sel[0]} базовой валютой? Курсы и лимиты будут пересчитаны.", parent=self):
            self.db.set_base_currency(sel[0])
            self.app.refresh()


# ====================================================================
class FormDialog(tk.Toplevel):
    """Простая форма: fields = [(ключ, подпись, значение_или_список)]."""

    def __init__(self, app, title, fields, on_save):
        super().__init__(app)
        self.app, self.on_save = app, on_save
        self.title(title)
        self.resizable(False, False)
        self.transient(app)
        f = ttk.Frame(self, padding=14)
        f.pack()
        self.widgets = {}
        for i, (key, label, value) in enumerate(fields):
            ttk.Label(f, text=label).grid(row=i, column=0, sticky="w", pady=4, padx=(0, 10))
            if isinstance(value, list):
                w = ttk.Combobox(f, state="readonly", values=value, width=24)
                w.current(0)
            else:
                w = ttk.Entry(f, width=27)
                w.insert(0, value)
            w.grid(row=i, column=1, pady=4)
            self.widgets[key] = w
        bf = ttk.Frame(f)
        bf.grid(row=len(fields), column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(bf, text="Отмена", command=self.destroy).pack(side="right")
        ttk.Button(bf, text="Сохранить", style="Accent.TButton", command=self.save).pack(side="right", padx=6)
        self.bind("<Return>", lambda e: self.save())
        self.bind("<Escape>", lambda e: self.destroy())
        next(iter(self.widgets.values())).focus_set()
        self.grab_set()

    def save(self):
        try:
            self.on_save({k: w.get().strip() for k, w in self.widgets.items()})
        except BudgetError as e:
            messagebox.showerror("Ошибка", str(e), parent=self)
            return
        self.destroy()
        self.app.refresh()


if __name__ == "__main__":
    App().mainloop()
