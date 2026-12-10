import unittest

from db import Budget, BudgetError


class BudgetTest(unittest.TestCase):
    def setUp(self):
        self.b = Budget(":memory:")
        self.cash = self.b.accounts()[0]["id"]
        self.food = next(c["id"] for c in self.b.categories("expense") if c["name"] == "Продукты")
        self.salary = next(c["id"] for c in self.b.categories("income") if c["name"] == "Зарплата")

    def test_balance_and_summary(self):
        self.b.add_transaction("2026-12-01", "income", self.cash, self.salary, 50000)
        self.b.add_transaction("2026-12-05", "expense", self.cash, self.food, 1200.5)
        self.b.add_transaction("2026-11-30", "expense", self.cash, self.food, 100)
        self.assertAlmostEqual(self.b.accounts()[0]["balance"], 48699.5)
        self.assertEqual(self.b.month_summary(2026, 12), (50000, 1200.5))
        self.assertEqual(len(self.b.transactions(2026, 12)), 2)

    def test_multi_currency(self):
        self.b.set_currency("USD", 90)
        self.b.add_account("Карта USD", "USD", 10)
        usd = next(a["id"] for a in self.b.accounts() if a["currency"] == "USD")
        self.b.add_transaction("2026-12-02", "expense", usd, self.food, 5)
        acc = next(a for a in self.b.accounts() if a["id"] == usd)
        self.assertEqual(acc["balance"], 5)
        self.assertEqual(acc["balance_base"], 450)
        self.assertEqual(self.b.month_summary(2026, 12), (0, 450))

    def test_limits(self):
        self.b.update_category(self.food, "Продукты", 1000)
        self.b.add_transaction("2026-12-02", "expense", self.cash, self.food, 800)
        self.assertEqual(self.b.limit_status(self.food, 2026, 12, 300), (1100, 1000))

    def test_change_base_currency(self):
        self.b.set_currency("USD", 100)
        self.b.update_category(self.food, "Продукты", 10000)
        self.b.set_base_currency("USD")
        rates = {c["code"]: c["rate"] for c in self.b.currencies()}
        self.assertEqual(rates, {"RUB": 0.01, "USD": 1})
        lim = next(c["limit"] for c in self.b.categories("expense") if c["id"] == self.food)
        self.assertAlmostEqual(lim, 100)

    def test_validation(self):
        with self.assertRaises(BudgetError):
            self.b.add_transaction("10.12.2026", "expense", self.cash, self.food, 10)
        with self.assertRaises(BudgetError):
            self.b.add_transaction("2026-12-10", "expense", self.cash, self.food, 0)
        self.b.add_transaction("2026-12-10", "expense", self.cash, self.food, 10)
        with self.assertRaises(BudgetError):
            self.b.delete_account(self.cash)
        with self.assertRaises(BudgetError):
            self.b.delete_currency("RUB")

    def test_last_months_crosses_year(self):
        months = [(y, m) for y, m, _, _ in self.b.last_months(2026, 2, 4)]
        self.assertEqual(months, [(2025, 11), (2025, 12), (2026, 1), (2026, 2)])


if __name__ == "__main__":
    unittest.main()
