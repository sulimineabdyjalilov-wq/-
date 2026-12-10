"""Хранилище данных (SQLite) и расчёты для программы «Мой бюджет»."""
import sqlite3
from datetime import date

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS currencies (
    code TEXT PRIMARY KEY,
    rate REAL NOT NULL            -- сколько единиц базовой валюты стоит 1 единица этой валюты
);
CREATE TABLE IF NOT EXISTS accounts (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT NOT NULL UNIQUE,
    currency TEXT NOT NULL REFERENCES currencies(code),
    initial  REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS categories (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    name  TEXT NOT NULL,
    kind  TEXT NOT NULL CHECK (kind IN ('income', 'expense')),
    "limit" REAL NOT NULL DEFAULT 0,  -- месячный лимит в базовой валюте, 0 = без лимита
    UNIQUE (name, kind)
);
CREATE TABLE IF NOT EXISTS transactions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    date        TEXT NOT NULL,        -- ГГГГ-ММ-ДД
    kind        TEXT NOT NULL CHECK (kind IN ('income', 'expense')),
    account_id  INTEGER NOT NULL REFERENCES accounts(id),
    category_id INTEGER NOT NULL REFERENCES categories(id),
    amount      REAL NOT NULL CHECK (amount > 0),
    note        TEXT NOT NULL DEFAULT ''
);
"""

DEFAULT_EXPENSE = ["Продукты", "Транспорт", "Жильё и ЖКХ", "Связь и интернет",
                   "Кафе и рестораны", "Здоровье", "Одежда", "Развлечения", "Прочее"]
DEFAULT_INCOME = ["Зарплата", "Подработка", "Подарки", "Прочее"]


class BudgetError(Exception):
    """Ошибка, которую можно показать пользователю."""


def month_bounds(year, month):
    start = date(year, month, 1)
    end = date(year + (month == 12), month % 12 + 1, 1)
    return start.isoformat(), end.isoformat()


class Budget:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        if self.base_currency() is None:
            self._seed()

    def close(self):
        self.conn.close()

    def _seed(self):
        with self.conn:
            self.conn.execute("INSERT INTO settings VALUES ('base_currency', 'RUB')")
            self.conn.execute("INSERT INTO currencies VALUES ('RUB', 1)")
            self.conn.execute("INSERT INTO accounts (name, currency, initial) VALUES ('Наличные', 'RUB', 0)")
            for name in DEFAULT_EXPENSE:
                self.conn.execute("INSERT INTO categories (name, kind) VALUES (?, 'expense')", (name,))
            for name in DEFAULT_INCOME:
                self.conn.execute("INSERT INTO categories (name, kind) VALUES (?, 'income')", (name,))

    # ---------- валюты ----------
    def base_currency(self):
        row = self.conn.execute("SELECT value FROM settings WHERE key='base_currency'").fetchone()
        return row["value"] if row else None

    def currencies(self):
        return self.conn.execute("SELECT code, rate FROM currencies ORDER BY code").fetchall()

    def set_currency(self, code, rate):
        code = code.strip().upper()
        if not code or len(code) > 5:
            raise BudgetError("Код валюты: от 1 до 5 символов, например USD.")
        if rate <= 0:
            raise BudgetError("Курс должен быть больше нуля.")
        if code == self.base_currency() and rate != 1:
            raise BudgetError("Курс базовой валюты всегда равен 1.")
        with self.conn:
            self.conn.execute("INSERT INTO currencies VALUES (?, ?) "
                              "ON CONFLICT(code) DO UPDATE SET rate=excluded.rate", (code, rate))

    def delete_currency(self, code):
        if code == self.base_currency():
            raise BudgetError("Нельзя удалить базовую валюту.")
        if self.conn.execute("SELECT 1 FROM accounts WHERE currency=?", (code,)).fetchone():
            raise BudgetError("Эта валюта используется в счетах.")
        with self.conn:
            self.conn.execute("DELETE FROM currencies WHERE code=?", (code,))

    def set_base_currency(self, code):
        """Сделать валюту базовой, пересчитав курсы и лимиты."""
        row = self.conn.execute("SELECT rate FROM currencies WHERE code=?", (code,)).fetchone()
        if row is None:
            raise BudgetError("Сначала добавьте эту валюту.")
        r = row["rate"]
        with self.conn:
            self.conn.execute("UPDATE currencies SET rate = rate / ?", (r,))
            self.conn.execute("UPDATE currencies SET rate = 1 WHERE code=?", (code,))
            self.conn.execute('UPDATE categories SET "limit" = "limit" / ?', (r,))
            self.conn.execute("UPDATE settings SET value=? WHERE key='base_currency'", (code,))

    def rate(self, code):
        return self.conn.execute("SELECT rate FROM currencies WHERE code=?", (code,)).fetchone()["rate"]

    # ---------- счета ----------
    def accounts(self):
        """Счета с текущим балансом в своей валюте и в базовой."""
        rows = self.conn.execute("""
            SELECT a.id, a.name, a.currency, a.initial, c.rate,
                   a.initial + COALESCE(SUM(CASE t.kind WHEN 'income' THEN t.amount
                                                         ELSE -t.amount END), 0) AS balance
            FROM accounts a
            JOIN currencies c ON c.code = a.currency
            LEFT JOIN transactions t ON t.account_id = a.id
            GROUP BY a.id ORDER BY a.name""").fetchall()
        return [dict(r, balance_base=r["balance"] * r["rate"]) for r in rows]

    def add_account(self, name, currency, initial):
        name = name.strip()
        if not name:
            raise BudgetError("Введите название счёта.")
        try:
            with self.conn:
                self.conn.execute("INSERT INTO accounts (name, currency, initial) VALUES (?, ?, ?)",
                                  (name, currency, initial))
        except sqlite3.IntegrityError:
            raise BudgetError("Счёт с таким названием уже есть.") from None

    def update_account(self, acc_id, name, initial):
        name = name.strip()
        if not name:
            raise BudgetError("Введите название счёта.")
        try:
            with self.conn:
                self.conn.execute("UPDATE accounts SET name=?, initial=? WHERE id=?", (name, initial, acc_id))
        except sqlite3.IntegrityError:
            raise BudgetError("Счёт с таким названием уже есть.") from None

    def delete_account(self, acc_id):
        if self.conn.execute("SELECT 1 FROM transactions WHERE account_id=?", (acc_id,)).fetchone():
            raise BudgetError("По счёту есть операции. Сначала удалите их.")
        with self.conn:
            self.conn.execute("DELETE FROM accounts WHERE id=?", (acc_id,))

    # ---------- категории ----------
    def categories(self, kind=None):
        sql = 'SELECT id, name, kind, "limit" FROM categories'
        if kind:
            return self.conn.execute(sql + " WHERE kind=? ORDER BY name", (kind,)).fetchall()
        return self.conn.execute(sql + " ORDER BY kind DESC, name").fetchall()

    def add_category(self, name, kind, limit=0.0):
        name = name.strip()
        if not name:
            raise BudgetError("Введите название категории.")
        if limit < 0:
            raise BudgetError("Лимит не может быть отрицательным.")
        try:
            with self.conn:
                self.conn.execute('INSERT INTO categories (name, kind, "limit") VALUES (?, ?, ?)',
                                  (name, kind, limit))
        except sqlite3.IntegrityError:
            raise BudgetError("Такая категория уже есть.") from None

    def update_category(self, cat_id, name, limit):
        name = name.strip()
        if not name:
            raise BudgetError("Введите название категории.")
        if limit < 0:
            raise BudgetError("Лимит не может быть отрицательным.")
        try:
            with self.conn:
                self.conn.execute('UPDATE categories SET name=?, "limit"=? WHERE id=?', (name, limit, cat_id))
        except sqlite3.IntegrityError:
            raise BudgetError("Такая категория уже есть.") from None

    def delete_category(self, cat_id):
        if self.conn.execute("SELECT 1 FROM transactions WHERE category_id=?", (cat_id,)).fetchone():
            raise BudgetError("В категории есть операции. Сначала удалите их.")
        with self.conn:
            self.conn.execute("DELETE FROM categories WHERE id=?", (cat_id,))

    # ---------- операции ----------
    def add_transaction(self, day, kind, account_id, category_id, amount, note=""):
        self._check_tx(day, amount)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO transactions (date, kind, account_id, category_id, amount, note) "
                "VALUES (?, ?, ?, ?, ?, ?)", (day, kind, account_id, category_id, amount, note.strip()))
        return cur.lastrowid

    def update_transaction(self, tx_id, day, kind, account_id, category_id, amount, note=""):
        self._check_tx(day, amount)
        with self.conn:
            self.conn.execute(
                "UPDATE transactions SET date=?, kind=?, account_id=?, category_id=?, amount=?, note=? "
                "WHERE id=?", (day, kind, account_id, category_id, amount, note.strip(), tx_id))

    @staticmethod
    def _check_tx(day, amount):
        try:
            date.fromisoformat(day)
        except ValueError:
            raise BudgetError("Дата должна быть в формате ГГГГ-ММ-ДД, например 2026-12-10.") from None
        if amount <= 0:
            raise BudgetError("Сумма должна быть больше нуля.")

    def delete_transaction(self, tx_id):
        with self.conn:
            self.conn.execute("DELETE FROM transactions WHERE id=?", (tx_id,))

    def transactions(self, year=None, month=None, account_id=None, kind=None):
        sql = """SELECT t.id, t.date, t.kind, t.amount, t.note, t.account_id, t.category_id,
                        a.name AS account, a.currency, c.name AS category, cur.rate
                 FROM transactions t
                 JOIN accounts a ON a.id = t.account_id
                 JOIN categories c ON c.id = t.category_id
                 JOIN currencies cur ON cur.code = a.currency
                 WHERE 1=1"""
        args = []
        if year and month:
            start, end = month_bounds(year, month)
            sql += " AND t.date >= ? AND t.date < ?"
            args += [start, end]
        if account_id:
            sql += " AND t.account_id = ?"
            args.append(account_id)
        if kind:
            sql += " AND t.kind = ?"
            args.append(kind)
        return self.conn.execute(sql + " ORDER BY t.date DESC, t.id DESC", args).fetchall()

    # ---------- аналитика (всё в базовой валюте) ----------
    def totals_by_category(self, year, month, kind="expense"):
        start, end = month_bounds(year, month)
        return self.conn.execute("""
            SELECT c.id, c.name, c."limit",
                   COALESCE(SUM(t.amount * cur.rate), 0) AS spent
            FROM categories c
            LEFT JOIN transactions t ON t.category_id = c.id AND t.date >= ? AND t.date < ?
            LEFT JOIN accounts a ON a.id = t.account_id
            LEFT JOIN currencies cur ON cur.code = a.currency
            WHERE c.kind = ?
            GROUP BY c.id ORDER BY spent DESC, c.name""", (start, end, kind)).fetchall()

    def month_summary(self, year, month):
        start, end = month_bounds(year, month)
        rows = self.conn.execute("""
            SELECT t.kind, SUM(t.amount * cur.rate) AS total
            FROM transactions t JOIN accounts a ON a.id = t.account_id
            JOIN currencies cur ON cur.code = a.currency
            WHERE t.date >= ? AND t.date < ? GROUP BY t.kind""", (start, end)).fetchall()
        d = {r["kind"]: r["total"] for r in rows}
        return d.get("income", 0.0), d.get("expense", 0.0)

    def last_months(self, year, month, count=6):
        """[(год, месяц, доход, расход)] за count месяцев, заканчивая указанным."""
        out = []
        y, m = year, month
        for _ in range(count):
            inc, exp = self.month_summary(y, m)
            out.append((y, m, inc, exp))
            y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        return out[::-1]

    def limit_status(self, category_id, year, month, extra_base=0.0):
        """(потрачено, лимит) по категории с учётом будущей суммы extra_base."""
        for r in self.totals_by_category(year, month, "expense"):
            if r["id"] == category_id:
                return r["spent"] + extra_base, r["limit"]
        return extra_base, 0.0
