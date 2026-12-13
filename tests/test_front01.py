"""Frente 1 — cadastro/boas-vindas/auto-registro.

Sem telebot/pytest: stub local de telebot/storage/game/shop em sys.modules
(nao importa config.py nem faz chamada real alguma). Rodar com:
    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front01 -v
"""
import sys
import types as _types
import unittest
from types import SimpleNamespace

from battle_royale.domain.user import User


class FakeStorage:
    """Mesma API publica de UserStorage usada pelo cadastro, em memoria."""

    def __init__(self):
        self.users = {}

    def get(self, user_id):
        u = self.users.get(user_id)
        return User(**vars(u)) if u else None  # copia, como viria do JSON

    def add_if_absent(self, user):
        if user.user_id in self.users:
            return False
        self.users[user.user_id] = User(**vars(user))
        return True

    def upsert(self, user):
        self.users[user.user_id] = User(**vars(user))

    def get_by_username(self, username):
        for u in self.users.values():
            if u.user_name == username:
                return User(**vars(u))
        return None

    def all_users(self):
        return {str(k): User(**vars(v)) for k, v in self.users.items()}


class FakeBot:
    def __init__(self):
        self.handlers = []  # (kwargs, func)
        self.replies = []
        self.sent = []
        self.kicked = []

    def message_handler(self, **kwargs):
        def deco(func):
            self.handlers.append((kwargs, func))
            return func
        return deco

    def reply_to(self, message, text):
        self.replies.append(text)

    def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))

    def kick_chat_member(self, chat_id, user_id):
        self.kicked.append((chat_id, user_id))

    def send_photo(self, chat_id, photo, caption=None):
        self.sent.append((chat_id, caption))

    def dispatch(self, message, commands=None, content_types=None, generic=False):
        for kwargs, func in self.handlers:
            if commands and kwargs.get("commands") == commands:
                return func(message)
            if content_types and kwargs.get("content_types") == content_types:
                return func(message)
            if generic and "func" in kwargs:
                return func(message)
        raise AssertionError(f"handler nao encontrado: {commands} {content_types} {generic}")


class FakeGame:
    welcome_message = "BEM-VINDO"
    regras_message = "REGRAS"

    def reset_roubos_if_needed(self, user):
        return False

    def format_status(self, user):
        return f"STATUS saldo={user.saldo} escudo={user.escudo} roubos={user.roubos}"


def _install_stubs():
    telebot = _types.ModuleType("telebot")
    telebot.TeleBot = object
    telebot.types = _types.ModuleType("telebot.types")
    sys.modules.setdefault("telebot", telebot)
    for name, attrs in {
        "storage": {"UserStorage": FakeStorage},
        "game": {"GameService": FakeGame},
        "shop": {"ShopService": object},
    }.items():
        mod = _types.ModuleType(name)
        for k, v in attrs.items():
            setattr(mod, k, v)
        sys.modules[name] = mod


_install_stubs()

from battle_royale.services.registration_service import ensure_registered, ensure_registered_from_message, register_new_members  # noqa: E402
from battle_royale.presentation.bot_handlers import BotHandlers  # noqa: E402


def tg_user(uid=1, username="fabio", first="Fabio", last="Silva", is_bot=False):
    return SimpleNamespace(id=uid, username=username, first_name=first,
                           last_name=last, is_bot=is_bot)


def msg(user, chat_id=-100, chat_type="supergroup", text="", new_members=None):
    return SimpleNamespace(
        from_user=user,
        chat=SimpleNamespace(id=chat_id, type=chat_type),
        text=text,
        new_chat_members=new_members or [],
    )


class EnsureRegisteredTest(unittest.TestCase):
    def setUp(self):
        self.storage = FakeStorage()

    def test_cria_com_saldo_100_escudo_1_roubos_5(self):
        r = ensure_registered(self.storage, tg_user(), group_id=-100)
        self.assertTrue(r.created)
        self.assertEqual((r.user.saldo, r.user.escudo, r.user.roubos), (100, 1, 5))
        self.assertEqual(r.user.group_id, -100)
        self.assertEqual(r.user.user_name, "fabio")

    def test_idempotente_nao_reseta_saldo_escudo_roubos(self):
        ensure_registered(self.storage, tg_user(), group_id=-100)
        u = self.storage.get(1)
        u.saldo, u.escudo, u.roubos = 37, 0, 2
        self.storage.upsert(u)
        r = ensure_registered(self.storage, tg_user(), group_id=-100)
        self.assertFalse(r.created)
        self.assertEqual((r.user.saldo, r.user.escudo, r.user.roubos), (37, 0, 2))

    def test_atualiza_username_nome_sem_resetar_nem_mudar_grupo(self):
        ensure_registered(self.storage, tg_user(), group_id=-100)
        u = self.storage.get(1)
        u.saldo = 250
        self.storage.upsert(u)
        r = ensure_registered(
            self.storage, tg_user(username="@novo_nome", first="Fabio S.", last=None),
            group_id=-200)
        self.assertTrue(r.updated)
        self.assertEqual(r.user.user_name, "novo_nome")  # @ normalizado
        self.assertEqual(r.user.nome, "Fabio S.")
        self.assertIsNone(r.user.sobrenome)
        self.assertEqual(r.user.group_id, -100)  # grupo-casa não muda (isolamento)
        self.assertEqual(r.user.saldo, 250)
        self.assertEqual(self.storage.get(1).user_name, "novo_nome")  # persistido

    def test_sem_username_registra_sem_quebrar(self):
        r = ensure_registered(self.storage, tg_user(username=None), group_id=-100)
        self.assertTrue(r.created)
        self.assertIsNone(r.user.user_name)
        # e se depois configurar @, atualiza; se remover, volta a None
        r = ensure_registered(self.storage, tg_user(username="agora_tem"), group_id=-100)
        self.assertEqual(r.user.user_name, "agora_tem")
        r = ensure_registered(self.storage, tg_user(username=""), group_id=-100)
        self.assertIsNone(r.user.user_name)
        self.assertEqual(r.user.saldo, 100)

    def test_bot_e_none_nao_registram(self):
        self.assertIsNone(ensure_registered(self.storage, tg_user(is_bot=True), group_id=-1))
        self.assertIsNone(ensure_registered(self.storage, None, group_id=-1))
        self.assertEqual(self.storage.users, {})

    def test_corrida_add_if_absent_perde_mas_nao_duplica_premio(self):
        class RacyStorage(FakeStorage):
            def add_if_absent(self, user):
                # outro processo criou entre o get e o add, ja gastou saldo
                if user.user_id not in self.users:
                    winner = User(**vars(user))
                    winner.saldo = 10
                    self.users[user.user_id] = winner
                return False

        storage = RacyStorage()
        r = ensure_registered(storage, tg_user(), group_id=-100)
        self.assertFalse(r.created)
        self.assertEqual(r.user.saldo, 10)  # nao sobrescreve com 100

    def test_mensagem_privada_nao_sobrescreve_grupo(self):
        ensure_registered(self.storage, tg_user(), group_id=-100)
        r = ensure_registered_from_message(
            self.storage, msg(tg_user(), chat_id=999, chat_type="private", text="oi"))
        self.assertEqual(r.user.group_id, -100)


class NewMembersTest(unittest.TestCase):
    def setUp(self):
        self.storage = FakeStorage()

    def test_reentrar_nao_duplica_premio_nem_boas_vindas(self):
        m = msg(tg_user(9), new_members=[tg_user(1)])
        [o1] = register_new_members(self.storage, m)
        self.assertTrue(o1.result.created)
        u = self.storage.get(1)
        u.saldo = 5
        self.storage.upsert(u)
        [o2] = register_new_members(self.storage, m)  # saiu e voltou
        self.assertFalse(o2.result.created)
        self.assertEqual(o2.result.user.saldo, 5)

    def test_sem_username_padrao_nao_expulsa_e_registra(self):
        m = msg(tg_user(9), new_members=[tg_user(2, username=None)])
        [o] = register_new_members(self.storage, m)
        self.assertFalse(o.should_kick)
        self.assertTrue(o.result.created)

    def test_sem_username_com_kick_configurado_nao_registra(self):
        m = msg(tg_user(9), new_members=[tg_user(2, username=None), tg_user(3)])
        o_sem, o_com = register_new_members(self.storage, m, kick_without_username=True)
        self.assertTrue(o_sem.should_kick)
        self.assertIsNone(o_sem.result)
        self.assertIsNone(self.storage.get(2))
        self.assertTrue(o_com.result.created)

    def test_bot_entre_novos_membros_ignorado(self):
        m = msg(tg_user(9), new_members=[tg_user(4, username="botzinho", is_bot=True)])
        [o] = register_new_members(self.storage, m)
        self.assertIsNone(o.result)
        self.assertFalse(o.should_kick)
        self.assertEqual(self.storage.users, {})


class HandlersTest(unittest.TestCase):
    def setUp(self):
        self.bot = FakeBot()
        self.storage = FakeStorage()
        self.handlers = BotHandlers(self.bot, self.storage, FakeGame())
        self.handlers.register()

    def test_quem_ja_estava_no_grupo_registra_no_primeiro_comando(self):
        # nunca passou por new_chat_members: /status nao pode mandar
        # "envie uma mensagem primeiro" — auto-registra e responde status.
        self.bot.dispatch(msg(tg_user(), text="/status"), commands=["status"])
        self.assertIn("STATUS saldo=100 escudo=1 roubos=5", self.bot.replies[0])
        self.assertIsNotNone(self.storage.get(1))

    def test_mensagem_comum_auto_registra_silenciosamente(self):
        self.bot.dispatch(msg(tg_user(), text="ola pessoal"), generic=True)
        u = self.storage.get(1)
        self.assertEqual((u.saldo, u.escudo, u.roubos), (100, 1, 5))
        self.assertEqual(self.bot.replies, [])
        self.assertEqual(self.bot.sent, [])

    def test_boas_vindas_sem_username_nao_expulsa_e_nao_repete(self):
        m = msg(tg_user(9), new_members=[tg_user(2, username=None, first="SemArroba")])
        self.bot.dispatch(m, content_types=["new_chat_members"])
        self.assertEqual(self.bot.kicked, [])
        # boas-vindas 1x (+ dica de configurar @, so na criacao)
        self.assertEqual([t for _, t in self.bot.sent].count("BEM-VINDO"), 1)
        self.assertIsNotNone(self.storage.get(2))
        sent_before = len(self.bot.sent)
        self.bot.dispatch(m, content_types=["new_chat_members"])  # reentrou
        self.assertEqual(len(self.bot.sent), sent_before)  # sem duplicar boas-vindas/premio
        self.assertEqual(self.storage.get(2).saldo, 100)

    def test_comando_atualiza_username_sem_resetar_saldo(self):
        ensure_registered(self.storage, tg_user(username="velho"), group_id=-100)
        u = self.storage.get(1)
        u.saldo = 777
        self.storage.upsert(u)
        self.bot.dispatch(msg(tg_user(username="novo"), text="/status"), commands=["status"])
        self.assertEqual(self.storage.get(1).user_name, "novo")
        self.assertEqual(self.storage.get(1).saldo, 777)
        self.assertIn("saldo=777", self.bot.replies[0])


if __name__ == "__main__":
    unittest.main()
