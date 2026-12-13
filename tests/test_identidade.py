"""Identidade imutável: user_id é a chave, nome/@ são atributos."""
import random
import unittest

from fake_bot_harness import (FakeBot, FakeChat, FakeEntity, FakeMessage,
                              FakeStorage, FakeUser, install_telebot_stub)

install_telebot_stub()

from battle_royale.domain.user import User
from battle_royale.presentation.bot_handlers import BotHandlers
from battle_royale.services.game_service import GameService
from battle_royale.services.registration_service import ensure_registered


def make_handlers(storage):
    bot = FakeBot(username="BattleRoyaleBot")
    BotHandlers(bot, storage, GameService(rng=random.Random(3))).register()
    return bot


class TestIdentidadeImutavel(unittest.TestCase):
    def setUp(self):
        self.storage = FakeStorage([
            User(-1001, 1, "Alice", None, "alice", saldo=500, escudo=0),
            User(-1001, 2, "Bob", "Silva", "bob", saldo=200, escudo=0),
            User(-2002, 3, "Bob Clone", None, "bob", saldo=999, escudo=0),
        ])
        self.bot = make_handlers(self.storage)
        self.alice = FakeUser(1, "alice", "Alice")

    def test_trocou_nome_e_username_continua_mesmo_jogador(self):
        renamed = FakeUser(2, "roberto_novo", "Roberto", "Souza")
        result = ensure_registered(self.storage, renamed, group_id=-1001)
        self.assertFalse(result.created)
        user = self.storage.get(2)
        self.assertEqual((user.nome, user.sobrenome, user.user_name),
                         ("Roberto", "Souza", "roberto_novo"))
        self.assertEqual(user.saldo, 200)  # saldo/contadores intactos

    def test_text_mention_acha_apos_troca_de_nome(self):
        # Bob trocou nome/@; a entidade carrega o user_id 2.
        msg = FakeMessage(
            text="/roubar Roberto Souza", from_user=self.alice,
            chat=FakeChat.group(),
            entities=[FakeEntity("text_mention",
                                 user=FakeUser(2, "roberto_novo", "Roberto", "Souza"))])
        before = self.storage.get(1).saldo + self.storage.get(2).saldo
        self.assertTrue(self.bot.dispatch(msg))
        self.assertNotIn("não encontrado", self.bot.last_reply_text)
        after = self.storage.get(1).saldo + self.storage.get(2).saldo
        self.assertEqual(before, after)  # roubo aconteceu (soma zero)
        self.assertEqual(self.storage.get(2).user_name, "roberto_novo")
        self.assertEqual(self.storage.get(3).saldo, 999)  # homônimo intacto

    def test_reply_acha_a_pessoa_sem_username(self):
        original = FakeMessage(text="oi pessoal",
                               from_user=FakeUser(2, None, "Bob"),
                               chat=FakeChat.group())
        msg = FakeMessage(text="/roubar", from_user=self.alice,
                          chat=FakeChat.group(), reply_to_message=original)
        self.assertTrue(self.bot.dispatch(msg))
        self.assertNotIn("não encontrado", self.bot.last_reply_text)

    def test_username_antigo_nao_acha_novo_acha_case_insensitive(self):
        ensure_registered(self.storage, FakeUser(2, "roberto_novo", "Roberto"),
                          group_id=-1001)
        self.bot.dispatch_text("/roubar @bob", from_user=self.alice,
                               chat=FakeChat.group())
        # @bob agora só existe no outro grupo (clone): não atinge ninguém daqui.
        self.assertIn("não encontrado", self.bot.last_reply_text)
        self.assertEqual(self.storage.get(3).saldo, 999)
        self.bot.clear()
        self.bot.dispatch_text("/doar 10 @ROBERTO_NOVO", from_user=self.alice,
                               chat=FakeChat.group())
        self.assertIn("Doação realizada", self.bot.last_reply_text)
        self.assertEqual(self.storage.get(2).saldo, 210)

    def test_text_mention_de_outro_grupo_nao_e_atingido(self):
        msg = FakeMessage(
            text="/roubar Bob Clone", from_user=self.alice,
            chat=FakeChat.group(),
            entities=[FakeEntity("text_mention",
                                 user=FakeUser(3, "bob", "Bob Clone"))])
        self.bot.dispatch(msg)
        self.assertIn("não encontrado", self.bot.last_reply_text)
        self.assertEqual(self.storage.get(3).saldo, 999)
        self.assertEqual(self.storage.get(1).saldo, 500)

    def test_doar_por_reply(self):
        original = FakeMessage(text="oi", from_user=FakeUser(2, "bob", "Bob"),
                               chat=FakeChat.group())
        msg = FakeMessage(text="/doar 30", from_user=self.alice,
                          chat=FakeChat.group(), reply_to_message=original)
        self.bot.dispatch(msg)
        self.assertIn("Doação realizada", self.bot.last_reply_text)
        self.assertEqual(self.storage.get(2).saldo, 230)


if __name__ == "__main__":
    unittest.main()
