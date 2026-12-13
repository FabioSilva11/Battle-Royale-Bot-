"""Testes da frente 14 — taxa virtual de 10% (fees.py). Stdlib unittest.

Rodar:  PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front14 -v
"""

import unittest
from types import SimpleNamespace

from battle_royale.services.treasury_service import (
    MIN_WITHDRAWAL,
    AdminTreasury,
    FeeError,
    WithdrawalQuote,
    calculate_fee,
    execute_withdrawal,
    format_quote,
    format_receipt,
    quote_withdrawal,
    withdraw,
)


def player(saldo=1000, cofre=0):
    return SimpleNamespace(saldo=saldo, cofre=cofre)


class TestRoundingRule(unittest.TestCase):
    def test_examples_from_docstring(self):
        cases = {10: (1, 9), 11: (2, 9), 19: (2, 17), 20: (2, 18),
                 99: (10, 89), 100: (10, 90), 101: (11, 90), 1000: (100, 900)}
        for gross, (fee, net) in cases.items():
            with self.subTest(gross=gross):
                q = quote_withdrawal(gross)
                self.assertEqual((q.fee, q.net), (fee, net))

    def test_multiples_of_ten_exactly_ten_percent(self):
        for gross in range(10, 1001, 10):
            self.assertEqual(calculate_fee(gross) * 10, gross)

    def test_conservation_and_fee_at_least_one(self):
        for gross in range(MIN_WITHDRAWAL, 2001):
            q = quote_withdrawal(gross)
            self.assertEqual(q.gross, q.net + q.fee)
            self.assertGreaterEqual(q.fee, 1)
            self.assertGreaterEqual(q.net, 9)  # mínimo nunca é comido


class TestInvalidRefusedWithoutMutation(unittest.TestCase):
    def test_invalid_amounts(self):
        for bad in (0, -10, 1, 9, 10.0, 10.5, "100", None, True, False, [100]):
            with self.subTest(bad=bad):
                p, t = player(), AdminTreasury()
                with self.assertRaises(FeeError):
                    withdraw(p, t, bad)
                self.assertEqual((p.saldo, p.cofre, t.saldo), (1000, 0, 0))

    def test_insufficient_balance(self):
        p, t = player(saldo=50), AdminTreasury()
        with self.assertRaises(FeeError) as ctx:
            withdraw(p, t, 100)
        self.assertEqual(ctx.exception.code, "insufficient")
        self.assertEqual((p.saldo, p.cofre, t.saldo), (50, 0, 0))

    def test_exact_balance_allowed(self):
        p, t = player(saldo=100), AdminTreasury()
        withdraw(p, t, 100)
        self.assertEqual((p.saldo, p.cofre, t.saldo), (0, 90, 10))

    def test_invalid_player_or_treasury_no_mutation(self):
        for p, t in [
            (player(saldo=-5), AdminTreasury()),
            (player(saldo=True), AdminTreasury()),
            (player(cofre=-1), AdminTreasury()),
            (player(), None),
            (player(), object()),
            (player(), SimpleNamespace(saldo="x")),
            (None, AdminTreasury()),
        ]:
            with self.subTest(p=p, t=t):
                before = (getattr(p, "saldo", None), getattr(p, "cofre", None))
                with self.assertRaises(FeeError):
                    withdraw(p, t, 100)
                self.assertEqual(
                    (getattr(p, "saldo", None), getattr(p, "cofre", None)), before
                )

    def test_missing_cofre_not_created_on_failure(self):
        p = SimpleNamespace(saldo=100)  # User atual ainda não tem cofre
        with self.assertRaises(FeeError):
            withdraw(p, None, 100)
        self.assertFalse(hasattr(p, "cofre"))
        self.assertEqual(p.saldo, 100)


class TestExecute(unittest.TestCase):
    def test_moves_gross_net_fee_and_conserves_total(self):
        p, t = player(saldo=500, cofre=30), AdminTreasury(saldo=7)
        total_before = p.saldo + p.cofre + t.saldo
        receipt = withdraw(p, t, 101)  # taxa 11, líquido 90
        self.assertEqual((p.saldo, p.cofre, t.saldo), (399, 120, 18))
        self.assertEqual(p.saldo + p.cofre + t.saldo, total_before)
        self.assertEqual(t.total_taxas, 11)
        self.assertEqual((receipt.saldo_after, receipt.cofre_after), (399, 120))

    def test_preview_does_not_mutate_then_confirm_executes(self):
        p, t = player(saldo=200), AdminTreasury()
        quote = quote_withdrawal(100, saldo=p.saldo)
        self.assertEqual((p.saldo, p.cofre, t.saldo), (200, 0, 0))
        execute_withdrawal(p, t, quote)
        self.assertEqual((p.saldo, p.cofre, t.saldo), (100, 90, 10))

    def test_stale_quote_rejected_after_balance_drops(self):
        p, t = player(saldo=200), AdminTreasury()
        quote = quote_withdrawal(100, saldo=p.saldo)
        p.saldo = 50  # gastou/roubaram entre a prévia e a confirmação
        with self.assertRaises(FeeError):
            execute_withdrawal(p, t, quote)
        self.assertEqual((p.saldo, p.cofre, t.saldo), (50, 0, 0))

    def test_tampered_quote_rejected(self):
        p, t = player(), AdminTreasury()
        with self.assertRaises(FeeError):  # taxa 0 não existe
            WithdrawalQuote(gross=100, fee=0, net=100)
        with self.assertRaises(FeeError):  # conservação quebrada
            WithdrawalQuote(gross=100, fee=10, net=95)
        with self.assertRaises(FeeError):  # não é uma quote
            execute_withdrawal(p, t, {"gross": 100, "fee": 10, "net": 90})
        self.assertEqual((p.saldo, p.cofre, t.saldo), (1000, 0, 0))

    def test_missing_cofre_created_on_success(self):
        p, t = SimpleNamespace(saldo=100), AdminTreasury()
        withdraw(p, t, 100)
        self.assertEqual((p.saldo, p.cofre, t.saldo), (0, 90, 10))

    def test_treasury_failure_rolls_back_player(self):
        def boom(amount):
            raise RuntimeError("tesouro fora do ar")

        p = SimpleNamespace(saldo=100)  # sem cofre: rollback remove o criado
        with self.assertRaises(FeeError) as ctx:
            withdraw(p, SimpleNamespace(credit_tax=boom), 100)
        self.assertEqual(ctx.exception.code, "treasury_failed")
        self.assertEqual(p.saldo, 100)
        self.assertFalse(hasattr(p, "cofre"))

    def test_treasury_protocols(self):
        # atributo saldo
        p, t = player(), SimpleNamespace(saldo=5)
        withdraw(p, t, 100)
        self.assertEqual(t.saldo, 15)
        # callable
        received = []
        withdraw(player(), received.append, 100)
        self.assertEqual(received, [10])
        # método credit genérico (possível API da frente 11)
        t2 = SimpleNamespace(total=0)
        t2.credit = lambda amount: setattr(t2, "total", t2.total + amount)
        withdraw(player(), t2, 100)
        self.assertEqual(t2.total, 10)


class TestMessages(unittest.TestCase):
    def test_quote_text_shows_gross_fee_net_and_virtual(self):
        text = format_quote(quote_withdrawal(101))
        for fragment in ("101", "11", "90", "virtuais", "não é dinheiro real",
                         "tesouro do admin", "cofre"):
            self.assertIn(fragment, text)

    def test_receipt_text(self):
        receipt = withdraw(player(saldo=200, cofre=0), AdminTreasury(), 100)
        text = format_receipt(receipt)
        for fragment in ("100", "10", "90", "virtuais"):
            self.assertIn(fragment, text)


if __name__ == "__main__":
    unittest.main()
