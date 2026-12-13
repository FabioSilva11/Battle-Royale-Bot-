"""Frente 18: compatibilidade Telegram/pyTelegramBotAPI (sem rede, stub de telebot)."""
import os
import sys
import types as _types
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _install_telebot_stub():
    telebot = _types.ModuleType("telebot")
    telebot.types = _types.ModuleType("telebot.types")

    class TeleBot:  # stub minimo; nenhum uso real
        def __init__(self, token, **kwargs):
            self.token = token
            self.kwargs = kwargs

    telebot.TeleBot = TeleBot

    util = _types.ModuleType("telebot.util")

    def extract_command(text):
        if not text or not text.startswith("/"):
            return None
        return text[1:].split()[0].split("@")[0]

    def extract_arguments(text):
        if not text or not text.startswith("/"):
            return None
        parts = text.split(None, 1)
        return parts[1] if len(parts) > 1 else ""

    util.extract_command = extract_command
    util.extract_arguments = extract_arguments
    telebot.util = util

    apihelper = _types.ModuleType("telebot.apihelper")

    class ApiTelegramException(Exception):
        pass

    apihelper.ApiTelegramException = ApiTelegramException
    telebot.apihelper = apihelper
    sys.modules["telebot"] = telebot
    sys.modules["telebot.types"] = telebot.types
    sys.modules["telebot.util"] = util
    sys.modules["telebot.apihelper"] = apihelper
    return telebot


TELEBOT = _install_telebot_stub()

import battle_royale.presentation.bot_handlers as bot_handlers  # noqa: E402
import battle_royale.services.payment_service as payments  # noqa: E402
import main as updat  # noqa: E402
from battle_royale.domain.user import User  # noqa: E402


class FakeBot:
    def __init__(self, fail_ban=False):
        self.handlers = {}
        self.calls = []
        self.fail_ban = fail_ban

    def message_handler(self, commands=None, content_types=None, **kwargs):
        def deco(fn):
            key = tuple(commands or content_types or [])
            self.handlers[key] = fn
            return fn
        return deco

    def reply_to(self, message, text, **kwargs):
        self.calls.append(("reply_to", message.chat.id, text))

    def send_message(self, chat_id, text, **kwargs):
        self.calls.append(("send_message", chat_id, text))

    def send_photo(self, chat_id, photo, caption=None, **kwargs):
        self.calls.append(("send_photo", chat_id, photo, caption))

    def kick_chat_member(self, chat_id, user_id, **kwargs):
        self.calls.append(("kick_chat_member", chat_id, user_id))

    def ban_chat_member(self, chat_id, user_id, **kwargs):
        self.calls.append(("ban_chat_member", chat_id, user_id, kwargs))
        if self.fail_ban:
            raise TELEBOT.apihelper.ApiTelegramException("sem permissao (fake)")

    def unban_chat_member(self, chat_id, user_id, **kwargs):
        self.calls.append(("unban_chat_member", chat_id, user_id, kwargs))


class FakeStorage:
    def __init__(self):
        self.users = {}

    def transact_users(self, fn):
        return fn(self.users)

    def get(self, user_id):
        return self.users.get(user_id)

    def get_by_username(self, username, group_id=None):
        for u in self.users.values():
            if u.user_name and u.user_name.lower() == username.lower():
                if group_id is not None and u.group_id != group_id:
                    continue
                return u
        return None

    def upsert_many(self, users):
        for u in users:
            self.upsert(u)

    def add_if_absent(self, user):
        self.users.setdefault(user.user_id, user)
        return self.users[user.user_id]

    def upsert(self, user):
        self.users[user.user_id] = user

    def all_users(self):
        return dict(self.users)


class FakeGame:
    welcome_message = "bem-vindo"
    regras_message = "regras"

    def reset_roubos_if_needed(self, user):
        return False

    def format_status(self, user):
        return "status"

    def attempt_robbery(self, attacker, target):
        return attacker, target, f"roubou {target.user_name}"

    def donate(self, donor, target, amount):
        return donor, target, f"doou {amount} para {target.user_name}"


def msg(text=None, user_id=1, chat_id=-100, new_members=None, chat_type="supergroup"):
    return SimpleNamespace(
        text=text,
        chat=SimpleNamespace(id=chat_id, type=chat_type),
        from_user=SimpleNamespace(id=user_id, username="eu", first_name="Eu",
                                  last_name=None, is_bot=False),
        new_chat_members=new_members,
        message_id=10,
    )


def member(user_id, username, is_bot=False):
    return SimpleNamespace(id=user_id, username=username, first_name="Novo",
                           last_name=None, is_bot=is_bot)


def make_handlers(bot, storage=None, game=None, **kw):
    storage = storage or FakeStorage()
    handlers = bot_handlers.BotHandlers(bot, storage, game or FakeGame(), **kw)
    handlers.register()
    return handlers, storage


class WelcomeTest(unittest.TestCase):
    def test_sem_username_remove_com_ban_e_unban_sem_banir_para_sempre(self):
        bot = FakeBot()
        # Remoção só quando configurada (frente 1: padrão é não expulsar).
        make_handlers(bot, kick_without_username=True)
        bot.handlers[("new_chat_members",)](
            msg(new_members=[member(2, None)]))
        kinds = [c[0] for c in bot.calls]
        self.assertNotIn("kick_chat_member", kinds)
        self.assertIn("ban_chat_member", kinds)
        unban = [c for c in bot.calls if c[0] == "unban_chat_member"]
        self.assertEqual(len(unban), 1)
        self.assertTrue(unban[0][3].get("only_if_banned"))

    def test_bot_que_entra_e_ignorado(self):
        bot = FakeBot()
        _, storage = make_handlers(bot)
        bot.handlers[("new_chat_members",)](
            msg(new_members=[member(99, None, is_bot=True)]))
        self.assertEqual(bot.calls, [])
        self.assertEqual(storage.users, {})

    def test_falha_ao_remover_nao_derruba_handler_nem_outros_membros(self):
        bot = FakeBot(fail_ban=True)
        _, storage = make_handlers(bot)
        bot.handlers[("new_chat_members",)](
            msg(new_members=[member(2, None), member(3, "ana")]))
        self.assertIn(3, storage.users)  # segundo membro processado

    def test_com_username_registra_e_da_boas_vindas(self):
        bot = FakeBot()
        _, storage = make_handlers(bot)
        bot.handlers[("new_chat_members",)](
            msg(new_members=[member(3, "ana")]))
        self.assertIn(3, storage.users)
        self.assertIn(("send_message", -100, "bem-vindo"), bot.calls)


class CommandAtBotTest(unittest.TestCase):
    def setUp(self):
        self.bot = FakeBot()
        self.storage = FakeStorage()
        self.storage.users[1] = User(-100, 1, "Eu", None, "eu", saldo=500)
        self.storage.users[2] = User(-100, 2, "Alvo", None, "alvo", saldo=100)
        make_handlers(self.bot, self.storage)

    def test_roubar_com_sufixo_do_bot(self):
        self.bot.handlers[("roubar",)](msg("/roubar@MeuBot @alvo"))
        self.assertIn("roubou alvo", self.bot.calls[-1][2])

    def test_doar_com_sufixo_do_bot(self):
        self.bot.handlers[("doar",)](msg("/doar@MeuBot 50 @alvo"))
        self.assertIn("doou 50 para alvo", self.bot.calls[-1][2])

    def test_comprar_escudo_com_sufixo_do_bot(self):
        self.bot.handlers[("comprar_escudo",)](
            msg("/comprar_escudo@MeuBot 1", chat_type="private"))
        self.assertNotIn("Uso:", self.bot.calls[-1][2])


class MessageLimitsTest(unittest.TestCase):
    def test_resposta_longa_dividida_em_4096(self):
        bot = FakeBot()
        game = FakeGame()
        game.regras_message = "a" * 9000
        make_handlers(bot, game=game)
        bot.handlers[("regras",)](msg("/regras"))
        texts = [c[2] for c in bot.calls if c[0] == "reply_to"]
        self.assertTrue(all(1 <= len(t) <= 4096 for t in texts))
        self.assertEqual("".join(texts), "a" * 9000)

    def test_comprar_saldo_desativado_sem_foto(self):
        # Integração (frente 15): sem PIX/foto; só aviso de desativado.
        bot = FakeBot()
        storage = FakeStorage()
        storage.users[1] = User(-100, 1, "Eu", None, "eu")
        make_handlers(bot, storage)
        bot.handlers[("comprar_saldo",)](msg("/comprar_saldo@MeuBot 100", chat_type="private"))
        self.assertEqual([c for c in bot.calls if c[0] == "send_photo"], [])
        self.assertIn("desativada", bot.calls[-1][2])

class PollingTest(unittest.TestCase):
    def test_main_usa_infinity_polling_so_message(self):
        calls = []

        class FakePollBot:
            def get_me(self):
                return SimpleNamespace(username="MeuBot")

            def infinity_polling(self, **kwargs):
                calls.append(("infinity_polling", kwargs))

            def polling(self, **kwargs):
                calls.append(("polling", kwargs))

        saved = (updat.create_bot, updat.UserStorage, updat.GameService,
                 updat.BotHandlers)
        updat.create_bot = lambda: FakePollBot()
        updat.UserStorage = object
        updat.GameService = object
        updat.JsonStateStore = lambda path: object()
        updat.BotHandlers = lambda bot, storage, game, **kw: SimpleNamespace(
            register=lambda: None)
        try:
            updat.main()
        finally:
            (updat.create_bot, updat.UserStorage, updat.GameService,
             updat.BotHandlers) = saved
        self.assertEqual(calls[0][0], "infinity_polling")
        self.assertEqual(calls[0][1].get("allowed_updates"), ["message"])


if __name__ == "__main__":
    unittest.main()
