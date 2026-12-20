"""Tests for sync.py without Tebex: python -m unittest test_sync"""
import json
import os
import tempfile
import unittest
from decimal import Decimal

import sync

PATRON, PLUS, PLUSPLUS = (tier["package"] for tier in sync.TIERS)
OTHER = 6881731  # any package that is not a Patron package


def pay(pid, uuid, name, amount, packages=(OTHER,), status="Complete", currency="EUR",
        date="2026-12-01T10:00:00+00:00"):
    return {"id": pid, "player": {"name": name, "uuid": uuid}, "amount": amount,
            "status": status, "date": date, "currency": {"iso_4217": currency},
            "packages": [{"id": p} for p in packages]}


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.cwd = os.getcwd()
        os.chdir(self.dir.name)
        self.saved = {name: getattr(sync, name) for name in
                      ("all_payments", "call", "rate", "SECRET", "GRANT", "ALLOW_MASS_LOWER", "PAUSE")}
        self.posts = []
        sync.SECRET, sync.GRANT, sync.ALLOW_MASS_LOWER, sync.PAUSE = "secret", True, False, 0
        sync.call = lambda method, path, body=None: self.posts.append(body)
        sync.rate = lambda currency, day: Decimal("0.5") if currency == "USD" else None

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(sync, name, value)
        os.chdir(self.cwd)
        self.dir.cleanup()

    def run_sync(self, payments, granted=None, expect_exit=False):
        if granted is not None:
            sync.save("granted.json", granted)
        sync.all_payments = lambda: iter(payments)
        self.posts.clear()
        if expect_exit:
            with self.assertRaises(SystemExit):
                sync.main()
        else:
            sync.main()
        with open("granted.json", encoding="utf-8") as file:
            granted = json.load(file)
        with open("patrons.json", encoding="utf-8") as file:
            listed = {tier["name"]: tier["players"] for tier in json.load(file)["tiers"]}
        given = [(body["ign"], body["packages"][0]["id"]) for body in self.posts]
        return given, granted, listed

    def test_raises_to_the_tier_of_the_total(self):
        given, granted, listed = self.run_sync([
            pay(1, "a", "Alice", 60), pay(2, "a", "Alice", 60),
            pay(3, "b", "Bob", 99.99), pay(4, "c", "Cara", 310)])
        self.assertEqual(given, [("Cara", PLUSPLUS), ("Alice", PATRON)])
        self.assertEqual(granted, {"c": 3, "a": 1})
        self.assertEqual(listed, {"PATRON++": ["Cara"], "PATRON+": [], "PATRON": ["Alice"]})

    def test_nothing_changes_when_the_rank_is_right(self):
        payments = [pay(1, "a", "Alice", 150), pay(2, "a", "Alice", 0, (PATRON,))]
        given, granted, _ = self.run_sync(payments, {"a": 1})
        self.assertEqual(given, [])
        self.assertEqual(granted, {"a": 1})

    def test_upgrade_after_more_spending(self):
        payments = [pay(1, "a", "Alice", 150), pay(2, "a", "Alice", 0, (PATRON,)),
                    pay(3, "a", "Alice", 60, date="2026-12-02T10:00:00+00:00")]
        given, granted, _ = self.run_sync(payments, {"a": 1})
        self.assertEqual(given, [("Alice", PLUS)])
        self.assertEqual(granted, {"a": 2})

    def test_refund_lowers_and_removes(self):
        payments = [pay(1, "a", "Alice", 150, status="Refund"), pay(2, "a", "Alice", 0, (PATRON,)),
                    pay(3, "b", "Bob", 120), pay(4, "b", "Bob", 100, status="Chargeback"),
                    pay(5, "b", "Bob", 0, (PLUS,))]
        given, granted, listed = self.run_sync(payments, {"a": 1, "b": 2})
        self.assertEqual(sorted(given), [("Alice", sync.REMOVE_PACKAGE), ("Bob", PATRON)])
        self.assertEqual(granted, {"b": 1})
        self.assertEqual(listed["PATRON"], ["Bob"])

    def test_too_many_lowered_lowers_none(self):
        payments = [pay(i, str(i), f"P{i}", 0, (PATRON,)) for i in range(1, 5)]
        given, granted, _ = self.run_sync(payments, {str(i): 1 for i in range(1, 5)},
                                          expect_exit=True)
        self.assertEqual(given, [])
        self.assertEqual(len(granted), 4)
        sync.ALLOW_MASS_LOWER = True
        given, granted, _ = self.run_sync(payments)
        self.assertEqual(len(given), 4)
        self.assertEqual(granted, {})

    def test_rank_given_by_hand_is_kept_and_can_grow(self):
        payments = [pay(1, "a", "Alice", 0, (PLUS,))]
        given, granted, listed = self.run_sync(payments, {})
        self.assertEqual((given, granted), ([], {}))
        self.assertEqual(listed["PATRON+"], [])  # the page lists money spent only
        payments.append(pay(2, "a", "Alice", 300, date="2026-12-02T10:00:00+00:00"))
        given, granted, _ = self.run_sync(payments)
        self.assertEqual((given, granted), ([("Alice", PLUSPLUS)], {"a": 3}))

    def test_rank_taken_back_by_refund_is_left_alone(self):
        payments = [pay(1, "a", "Alice", 500), pay(2, "a", "Alice", 0, (PLUSPLUS,), status="Refund")]
        given, granted, listed = self.run_sync(payments, {"a": 3})
        self.assertEqual((given, granted), ([], {}))
        self.assertEqual(listed["PATRON++"], [])

    def test_bought_package_counts_even_on_sale(self):
        given, granted, _ = self.run_sync([pay(1, "a", "Alice", 225, (PLUSPLUS,))])
        self.assertEqual((given, granted), ([], {}))  # its own commands already gave the rank

    def test_other_currencies_are_converted(self):
        given, _, _ = self.run_sync([pay(1, "a", "Alice", 210, currency="USD"),
                                     pay(2, "b", "Bob", 500, currency="XYZ")])
        self.assertEqual(given, [("Alice", PATRON)])  # 210 USD = 105 EUR; XYZ has no rate

    def test_failed_change_is_not_recorded(self):
        def fail(method, path, body=None):
            raise sync.urllib.error.URLError("down")
        sync.call = fail
        given, granted, _ = self.run_sync([pay(1, "a", "Alice", 150)], {}, expect_exit=True)
        self.assertEqual(granted, {})

    def test_test_mode_changes_nothing(self):
        sync.GRANT = False
        given, granted, listed = self.run_sync([pay(1, "a", "Alice", 150)], {})
        self.assertEqual((given, granted), ([], {}))
        self.assertEqual(listed["PATRON"], ["Alice"])

    def test_newest_name_is_used(self):
        given, _, listed = self.run_sync([
            pay(1, "a", "OldName", 80, date="2026-01-01T00:00:00+00:00"),
            pay(2, "a", "NewName", 30, date="2026-06-01T00:00:00+00:00")])
        self.assertEqual(given, [("NewName", PATRON)])
        self.assertEqual(listed["PATRON"], ["NewName"])


if __name__ == "__main__":
    unittest.main()
