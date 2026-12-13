"""Empréstimo com juros + débito automático (moeda virtual)."""
import random
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fake_bot_harness import (FakeBot, FakeChat, FakeStorage, FakeUser,
                              install_telebot_stub)

install_telebot_stub()

from battle_royale.data.user_repository import UserStorage
from battle_royale.domain.loan import compute_interest
from battle_royale.domain.user import User
from battle_royale.presentation.bot_handlers import BotHandlers
from battle_royale.services.admin_service import AdminService
from battle_royale.services.daily_reset_service import DailyResetService
from battle_royale.services.game_service import GameService
from battle_royale.services.loan_service import LoanService


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


def users():
    return [
        User(-1001, 1, "Alice", None, "alice", saldo=500, escudo=1),
        User(-1001, 2, "Bob", None, "bob", saldo=0, escudo=0),
        User(-1001, 3, "Carol", None, "carol", saldo=500, escudo=0),
        User(-2002, 4, "Dave", None, "dave", saldo=500, escudo=0),
    ]


class TestLoanService(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = UserStorage(str(Path(self.tmp.name) / "usuarios.json"))
        self.storage.upsert_many(users())
        self.clock = Clock()
        self.loans = LoanService(self.storage, clock=self.clock)

    def tearDown(self):
        self.tmp.cleanup()

    def offer_accept(self, amount=100, percent=10):
        offer = self.loans.create_offer(1, 2, amount, percent)
        self.assertTrue(offer.ok, offer.message)
        accepted = self.loans.accept(2)
        self.assertTrue(accepted.ok, accepted.message)
        return accepted.loan

    def test_juros_simples_arredondado_para_cima(self):
        self.assertEqual(compute_interest(100, 10), 10)
        self.assertEqual(compute_interest(55, 10), 6)   # 5,5 -> 6
        self.assertEqual(compute_interest(100, 0), 0)

    def test_oferta_aceite_principal_e_vencimento(self):
        loan = self.offer_accept()
        self.assertEqual(self.storage.get(1).saldo, 400)
        self.assertEqual(self.storage.get(2).saldo, 100)
        self.assertEqual((loan.total_due, loan.remaining), (110, 110))
        self.assertEqual(loan.due_at - loan.accepted_at, timedelta(days=7))

    def test_debito_automatico_quando_saldo_alcanca_e_idempotente(self):
        self.offer_accept()
        self.assertEqual(self.loans.auto_debit_all(), [])  # 100 < 110
        bob = self.storage.get(2)
        bob.saldo += 10  # ganhou moedas jogando
        self.storage.upsert(bob)
        events = self.loans.auto_debit_all()
        self.assertEqual(len(events), 1)
        self.assertEqual(self.storage.get(2).saldo, 0)
        self.assertEqual(self.storage.get(1).saldo, 510)
        self.assertEqual(self.loans.auto_debit_all(), [])  # idempotente
        self.assertIsNone(self.loans.active_debt(2))
        tipos = [t["tipo"] for t in self.storage.get(2).transacoes]
        self.assertIn("emprestimo_debito_automatico", tipos)

    def test_aceite_com_saldo_ja_suficiente_debita_na_hora(self):
        bob = self.storage.get(2)
        bob.saldo = 50
        self.storage.upsert(bob)
        loan = self.offer_accept()  # 50+100=150 >= 110
        self.assertEqual(loan.status, "paid")
        self.assertEqual(self.storage.get(2).saldo, 40)
        self.assertEqual(self.storage.get(1).saldo, 510)

    def test_pagamento_manual_parcial_com_cofre(self):
        self.offer_accept()
        bob = self.storage.get(2)
        bob.saldo, bob.cofre = 30, 100
        self.storage.upsert(bob)
        result = self.loans.pay(2, 110)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((self.storage.get(2).saldo,
                          self.storage.get(2).cofre), (0, 20))
        self.assertEqual(self.storage.get(1).saldo, 510)

    def test_vencido_debito_alcanca_cofre(self):
        self.offer_accept()
        bob = self.storage.get(2)
        bob.saldo, bob.cofre = 10, 200  # escondeu no cofre
        self.storage.upsert(bob)
        self.assertEqual(self.loans.auto_debit_all(), [])  # em dia: só saldo
        self.clock.advance(days=8)
        self.assertTrue(self.loans.has_overdue_debt(2))
        events = self.loans.auto_debit_all()
        self.assertEqual(len(events), 1)
        self.assertEqual((self.storage.get(2).saldo,
                          self.storage.get(2).cofre), (0, 100))

    def test_oferta_expira_e_recusa_nao_move_moedas(self):
        offer = self.loans.create_offer(1, 2, 100, 10)
        self.assertTrue(offer.ok)
        self.clock.advance(hours=25)
        result = self.loans.accept(2)
        self.assertFalse(result.ok)
        self.assertEqual(self.storage.get(1).saldo, 500)
        offer2 = self.loans.create_offer(1, 2, 50, 10)
        self.assertTrue(offer2.ok, offer2.message)
        self.assertTrue(self.loans.refuse(2).ok)
        self.assertEqual(self.storage.get(2).saldo, 0)

    def test_limites_e_validacoes(self):
        self.assertFalse(self.loans.create_offer(1, 1, 100).ok)      # auto
        self.assertFalse(self.loans.create_offer(1, 4, 100).ok)      # outro grupo
        self.assertFalse(self.loans.create_offer(1, 2, 5).ok)        # abaixo do mínimo
        self.assertFalse(self.loans.create_offer(1, 2, 301).ok)      # acima do teto
        self.assertFalse(self.loans.create_offer(1, 2, 100, 31).ok)  # juros > teto
        self.offer_accept()
        self.assertFalse(self.loans.create_offer(3, 2, 50).ok)  # devedor já tem ativo
        self.assertFalse(self.loans.create_offer(2, 3, 10).ok)  # devedor não empresta

    def test_teto_de_ativos_por_credor(self):
        storage = UserStorage(str(Path(self.tmp.name) / "u2.json"))
        storage.upsert_many(
            [User(-1001, 1, "A", None, "a", saldo=1000)] +
            [User(-1001, i, f"U{i}", None, f"u{i}", saldo=0) for i in (2, 3, 4, 5)])
        loans = LoanService(storage, clock=self.clock)
        for debtor in (2, 3, 4):
            self.assertTrue(loans.create_offer(1, debtor, 50, 10).ok)
            self.assertTrue(loans.accept(debtor).ok)
        result = loans.create_offer(1, 5, 50, 10)
        self.assertFalse(result.ok)
        self.assertIn("Teto", result.message)

    def test_persistencia_sobrevive_reset_diario_e_reabertura(self):
        self.offer_accept()
        reset = DailyResetService(self.storage)
        reset.apply_if_due(datetime(2026, 12, 14, 4, 0, tzinfo=timezone.utc))
        reopened = LoanService(
            UserStorage(str(Path(self.tmp.name) / "usuarios.json")),
            clock=self.clock)
        debt = reopened.active_debt(2)
        self.assertIsNotNone(debt)
        self.assertEqual(debt.remaining, 110)


class TestLoanHandlers(unittest.TestCase):
    def setUp(self):
        self.storage = FakeStorage(users())
        self.bot = FakeBot(username="BattleRoyaleBot")
        BotHandlers(self.bot, self.storage,
                    GameService(rng=random.Random(3)),
                    admin=AdminService(admin_ids={1})).register()
        self.alice = FakeUser(1, "alice", "Alice")
        self.bob = FakeUser(2, "bob", "Bob")
        self.carol = FakeUser(3, "carol", "Carol")

    def cmd(self, text, user, chat):
        self.bot.clear()
        self.assertTrue(self.bot.dispatch_text(text, from_user=user, chat=chat))
        return self.bot.last_reply_text

    def test_fluxo_grupo_oferta_privado_aceite_debito_automatico(self):
        reply = self.cmd("/emprestar 100 @bob 10%", self.alice, FakeChat.group())
        self.assertIn("Oferta", reply)
        # Aceitar no grupo é barrado pela matriz (financeiro no privado).
        reply = self.cmd("/aceitar_emprestimo", self.bob, FakeChat.group())
        self.assertIn("privado", reply)
        reply = self.cmd("/aceitar_emprestimo", self.bob, FakeChat.private(2))
        self.assertIn("aceito", reply)
        self.assertEqual(self.storage.get(2).saldo, 100)
        self.assertIn("deve 110", self.cmd("/status", self.bob, FakeChat.group()))
        self.assertIn("você deve", self.cmd("/emprestimos", self.bob,
                                            FakeChat.private(2)))
        # Carol doa 10: saldo do Bob alcança 110 -> débito automático.
        reply = self.cmd("/doar 10 @bob", self.carol, FakeChat.group())
        self.assertIn("Débito automático", reply)
        self.assertEqual(self.storage.get(2).saldo, 0)
        self.assertEqual(self.storage.get(1).saldo, 510)

    def test_devedor_ativo_nao_doa_nem_gira_roleta(self):
        self.cmd("/emprestar 100 @bob", self.alice, FakeChat.group())
        self.cmd("/aceitar_emprestimo", self.bob, FakeChat.private(2))
        reply = self.cmd("/doar 10 @carol", self.bob, FakeChat.group())
        self.assertIn("empréstimo ativo", reply)
        reply = self.cmd("/roleta", self.bob, FakeChat.private(2))
        self.assertIn("empréstimo ativo", reply)
        # Comprar item em dia é permitido (uso legítimo do principal).
        reply = self.cmd("/comprar escudo", self.bob, FakeChat.private(2))
        self.assertNotIn("empréstimo", reply.lower().split("confirmar")[0])


    def test_vencido_nao_compra_nem_retira_do_cofre(self):
        self.cmd("/emprestar 100 @bob", self.alice, FakeChat.group())
        self.cmd("/aceitar_emprestimo", self.bob, FakeChat.private(2))
        # Força vencimento no registro persistido.
        self.storage._loans[0]["due_at"] = "2020-01-01T00:00:00+00:00"
        reply = self.cmd("/comprar escudo", self.bob, FakeChat.private(2))
        self.assertIn("VENCIDO", reply)
        reply = self.cmd("/retirar_cofre 10", self.bob, FakeChat.private(2))
        self.assertIn("VENCIDO", reply)
        # Pagar continua permitido e destrava.
        bob = self.storage.get(2)
        bob.cofre = 50
        self.storage.upsert(bob)
        reply = self.cmd("/pagar_emprestimo", self.bob, FakeChat.private(2))
        self.assertIn("quitada", reply)


if __name__ == "__main__":
    unittest.main()
