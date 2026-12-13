"""Frente 20 — QA ponta a ponta integrado + partida completa com bot falso."""
import random
import unittest

from fake_bot_harness import FakeBot, FakeChat, FakeStorage, FakeUser, install_telebot_stub

install_telebot_stub()

from battle_royale.domain.user import User
from battle_royale.presentation.bot_handlers import BotHandlers
from battle_royale.services.admin_service import AdminService
from battle_royale.services.game_service import GameService
from battle_royale.services.shop_service import ShopService
from tools import qa_harness


class TestQaHarness(unittest.TestCase):
    def test_todos_os_checks_passam(self):
        results = qa_harness.run_all()
        falhas = [r for r in results if r["status"] != "PASS"]
        self.assertEqual(falhas, [])
        self.assertGreaterEqual(len(results), 16)

    def test_cli_exit_zero(self):
        self.assertEqual(qa_harness.main(), 0)


class TestPartidaCompleta(unittest.TestCase):
    def setUp(self):
        self.bot = FakeBot(username="BattleRoyaleBot")
        self.storage = FakeStorage([
            User(-1001, 1, "Alice", None, "alice", saldo=500, escudo=1, roubos=5),
            User(-1001, 2, "Bob", None, "bob", saldo=200, escudo=0, roubos=5),
        ])
        self.handlers = BotHandlers(
            self.bot, self.storage, GameService(rng=random.Random(3)),
            shop=ShopService(), admin=AdminService(admin_ids={1}))
        self.handlers.register()
        self.alice, self.bob = FakeUser(1, "alice", "Alice"), FakeUser(2, "bob", "Bob")

    def cmd(self, text, user=None, chat=None):
        # Matriz: batalha/ranking no grupo; compras/financeiro no privado.
        self.bot.clear()
        self.assertTrue(self.bot.dispatch_text(
            text, from_user=user or self.alice,
            chat=chat or FakeChat.group()))
        return self.bot.last_reply_text

    def priv(self, text, user=None):
        return self.cmd(text, user=user, chat=FakeChat.private(1))

    def test_fluxo_completo(self):
        self.assertIn("Saldo: 500", self.cmd("/status"))
        self.assertIn("meia-noite", self.cmd("/regras"))
        total = self.storage.get(1).saldo + self.storage.get(2).saldo
        self.cmd("/roubar @bob")
        self.assertEqual(self.storage.get(1).saldo + self.storage.get(2).saldo, total)
        self.assertIn("Doação realizada", self.cmd("/doar 10 @bob"))
        self.assertIn("alice", self.cmd("/top10").lower())
        # loja em 2 etapas + reset comprável com teto
        reply = self.priv("/comprar reset_ataques")
        token = reply.split("/confirmar ")[1].split()[0]
        self.assertIn("Compra realizada", self.priv(f"/confirmar {token}"))
        self.assertEqual(self.storage.get(1).roubos, 5)
        # teto de 2 resets comprados por dia: o 2º passa, o 3º é barrado
        reply = self.priv("/comprar reset_ataques")
        token = reply.split("/confirmar ")[1].split()[0]
        self.assertIn("Compra realizada", self.priv(f"/confirmar {token}"))
        self.assertIn("Teto diário", self.priv("/comprar reset_ataques"))
        self.assertIn("inventário", self.priv("/inventario").lower())
        # sorteio grátis + extra comprável
        self.assertIn("entrou grátis", self.cmd("/sorteio"))
        reply = self.priv("/comprar participacao_extra")
        token = reply.split("/confirmar ")[1].split()[0]
        self.priv(f"/confirmar {token}")
        self.assertIn("EXTRA", self.cmd("/sorteio"))
        # roleta e saque com taxa
        self.priv("/roleta")
        self.assertIn("10%", self.priv("/sacar 100"))
        self.priv("/confirmar_saque")
        self.assertEqual(self.storage.get(1).cofre, 90)
        # admin configura e não-admin é negado
        self.assertIn("70%", self.priv("/admin roubo 70"))
        self.assertIn("20%", self.priv("/admin escudo 20"))
        self.assertIn("administrador", self.priv("/admin roubo 50", user=self.bob).lower())
        # pagamento real desativado, sem crédito
        before = self.storage.get(1).saldo
        self.assertIn("desativada", self.priv("/comprar_saldo 100"))
        self.assertEqual(self.storage.get(1).saldo, before)


if __name__ == "__main__":
    unittest.main()
