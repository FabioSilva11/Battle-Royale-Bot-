"""Matriz grupo/privado: batalha no grupo, compras/financeiro no privado."""
import random
import unittest

from fake_bot_harness import (FakeBot, FakeChat, FakeStorage, FakeUser,
                              install_telebot_stub)

install_telebot_stub()

from battle_royale.domain.user import User
from battle_royale.presentation.bot_handlers import BotHandlers
from battle_royale.services.admin_service import AdminService
from battle_royale.services.game_service import GameService

GROUP_ONLY = ["/roubar @bob", "/vinganca @bob", "/contra_ataque @bob",
              "/top10", "/doar 10 @bob"]
PRIVATE_ONLY = ["/loja", "/comprar escudo", "/comprar_escudo 1",
                "/confirmar abc", "/cancelar_compra abc", "/roleta",
                "/sacar 100", "/confirmar_saque", "/retirar_cofre 10",
                "/inventario", "/historico", "/aceitar_emprestimo",
                "/recusar_emprestimo", "/pagar_emprestimo", "/admin"]
BOTH = ["/regras", "/status", "/sorteio_status", "/emprestimos"]


class TestMatrizChat(unittest.TestCase):
    def setUp(self):
        self.storage = FakeStorage([
            User(-1001, 1, "Alice", None, "alice", saldo=500, escudo=1),
            User(-1001, 2, "Bob", None, "bob", saldo=200, escudo=0),
        ])
        self.bot = FakeBot(username="BattleRoyaleBot")
        BotHandlers(self.bot, self.storage,
                    GameService(rng=random.Random(3)),
                    admin=AdminService(admin_ids={1})).register()
        self.alice = FakeUser(1, "alice", "Alice")

    def dispatch(self, text, chat):
        self.bot.clear()
        self.assertTrue(self.bot.dispatch_text(text, from_user=self.alice,
                                               chat=chat))
        return self.bot.last_reply_text

    def test_batalha_no_privado_e_barrada_sem_mutacao(self):
        for text in GROUP_ONLY:
            with self.subTest(text=text):
                before, ups = self.storage.snapshot(), self.storage.upsert_count
                reply = self.dispatch(text, FakeChat.private(1))
                self.assertIn("grupo", reply)
                self.assertEqual(self.storage.snapshot(), before)
                self.assertEqual(self.storage.upsert_count, ups)

    def test_financeiro_no_grupo_e_barrado_sem_mutacao(self):
        for text in PRIVATE_ONLY:
            with self.subTest(text=text):
                before, ups = self.storage.snapshot(), self.storage.upsert_count
                reply = self.dispatch(text, FakeChat.group())
                self.assertIn("privado", reply)
                self.assertEqual(self.storage.snapshot(), before)
                self.assertEqual(self.storage.upsert_count, ups)

    def test_comandos_de_ambos_funcionam_nos_dois(self):
        for text in BOTH:
            with self.subTest(text=text):
                self.assertNotIn("privado do bot", self.dispatch(text, FakeChat.group()))
                self.assertNotIn("grupo do jogo", self.dispatch(text, FakeChat.private(1)))

    def test_sem_tipo_de_chat_compatibilidade(self):
        # Mensagem legada/bot falso mínimo sem chat.type não quebra.
        reply = self.dispatch("/loja", FakeChat(id=-1001, type=None))
        self.assertIn("Loja", reply)
        reply = self.dispatch("/top10", FakeChat(id=-1001, type=None))
        self.assertIn("alice", reply.lower())

    def test_canal_e_barrado(self):
        reply = self.dispatch("/status", FakeChat(id=-1001, type="channel"))
        self.assertIn("só funciona em grupo ou no privado", reply)

    def test_ranking_no_grupo_e_loja_no_privado(self):
        self.assertIn("alice - 500", self.dispatch("/top10", FakeChat.group()))
        self.assertIn("Loja", self.dispatch("/loja", FakeChat.private(1)))


    def test_sorteio_no_privado_entra_no_grupo_casa(self):
        reply = self.dispatch("/sorteio", FakeChat.private(1))
        self.assertIn("entrou grátis", reply)
        reply = self.dispatch("/sorteio_status", FakeChat.group())
        self.assertIn("1 participante", reply)


if __name__ == "__main__":
    unittest.main()
