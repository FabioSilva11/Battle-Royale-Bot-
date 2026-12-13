"""Frente 16 — parsing de comandos/handlers com bot falso.

Rodar (stdlib apenas, sem instalar nada):
    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front16 -v
"""
import logging
import unittest

logging.disable(logging.CRITICAL)  # falhas simuladas logam de propósito

from fake_bot_harness import (
    FakeBot, FakeChat, FakeMessage, FakePaymentService, FakeStorage,
    FakeUser, install_telebot_stub,
)

install_telebot_stub()  # ANTES de importar bot_handlers (telebot ausente)

from battle_royale.domain.user import User            # noqa: E402
from battle_royale.services.game_service import GameService       # noqa: E402
from battle_royale.services.shop_service import ShopService       # noqa: E402
import battle_royale.presentation.bot_handlers as bot_handlers  # noqa: E402
from battle_royale.presentation.bot_handlers import (         # noqa: E402
    BotHandlers, parse_mention, parse_positive_int,
    split_command,
)

ALICE = FakeUser(1, "alice", "Alice")
BOB = FakeUser(2, "bob", "Bob")
EVA = FakeUser(99, "eva", "Eva")  # nunca registrada


def fresh_users():
    return [
        User(-1001, 1, "Alice", None, "alice", saldo=500, escudo=1, roubos=5),
        User(-1001, 2, "Bob", None, "bob", saldo=200, escudo=0, roubos=5),
        User(-1001, 3, "Carol", None, "Carol", saldo=50, escudo=0, roubos=5),
    ]


class Base(unittest.TestCase):
    def setUp(self):
        self.bot = FakeBot(username="BattleRoyaleBot")
        self.storage = FakeStorage(fresh_users())
        self.pay = FakePaymentService()
        self.handlers = BotHandlers(
            self.bot, self.storage, GameService(),
            shop=ShopService(), payment_service=self.pay,
        )
        self.handlers.register()

    def dispatch(self, text, user=ALICE):
        return self.bot.dispatch_text(text, from_user=user)

    def assert_no_mutation(self, before, upserts_before):
        self.assertEqual(self.storage.snapshot(), before, "estado mutou")
        self.assertEqual(self.storage.upsert_count, upserts_before,
                         "upsert em entrada inválida/falha")

    def assert_invalid(self, text, user=ALICE, usage_part=None):
        """Despacha, exige resposta de uso/erro e zero mutação/upsert."""
        before, ups = self.storage.snapshot(), self.storage.upsert_count
        self.bot.clear()
        self.assertTrue(self.dispatch(text, user), f"não despachou: {text!r}")
        self.assertTrue(self.bot.replies, f"sem resposta: {text!r}")
        if usage_part:
            self.assertIn(usage_part, self.bot.last_reply_text)
        self.assert_no_mutation(before, ups)
        return self.bot.last_reply_text


class TestParsingPuro(unittest.TestCase):
    def test_split_command(self):
        self.assertEqual(split_command("/doar@MeuBot 100 @bob"),
                         ("doar", "MeuBot", ["100", "@bob"]))
        self.assertEqual(split_command("  /status  "), ("status", None, []))
        for bad in ("", "   ", None, "status", "/", 123, "/@Bot"):
            self.assertIsNone(split_command(bad), repr(bad))

    def test_parse_positive_int_estrito(self):
        self.assertEqual(parse_positive_int("100", 1000), 100)
        self.assertEqual(parse_positive_int("007", 1000), 7)
        for bad in ("0", "-5", "-0", "+100", "10.5", "10.0", "1e3", "1_000",
                    "abc", "100abc", "", "١٠٠", "9" * 13, "1001", None, 100):
            self.assertIsNone(parse_positive_int(bad, 1000), repr(bad))

    def test_parse_mention(self):
        self.assertEqual(parse_mention("@bob"), "bob")
        self.assertEqual(parse_mention("bob"), "bob")  # sem @ aceito
        for bad in ("@", "@@bob", "@bob!", "@bob,", "@123", "123", "",
                    "@" + "a" * 33, None, "@bob@x"):
            self.assertIsNone(parse_mention(bad), repr(bad))


class TestDoar(Base):
    def test_valido_ambas_ordens_e_sem_arroba(self):
        for text in ("/doar 100 @bob", "/doar @bob 100",
                     "/doar 100 bob", "/doar bob 100"):
            self.setUp()
            self.assertTrue(self.dispatch(text))
            self.assertIn("Doação realizada", self.bot.last_reply_text)
            self.assertEqual(self.storage.get(1).saldo, 400)
            self.assertEqual(self.storage.get(2).saldo, 300)

    def test_valores_invalidos_sem_mutacao(self):
        for valor in ("0", "-5", "10.5", "10.0", "1e3", "+100", "1_000",
                      "abc", "999999999999999999", "9" * 100):
            with self.subTest(valor=valor):
                self.assert_invalid(f"/doar {valor} @bob", usage_part="/doar")
                self.assert_invalid(f"/doar @bob {valor}", usage_part="/doar")

    def test_estrutura_invalida(self):
        for text in ("/doar", "/doar 100", "/doar @bob", "/doar @bob @carol",
                     "/doar 100 200", "/doar 100 @bob extra",
                     "/doar 100 lixo @bob", "/doar 100 @", "/doar 100 @@bob",
                     "/doar 100 @bob!", "/doar 100 @123"):
            with self.subTest(text=text):
                self.assert_invalid(text, usage_part="/doar")

    def test_alvo_inexistente_e_si_mesmo_e_nao_registrado(self):
        self.assert_invalid("/doar 100 @ninguem", usage_part="Alvo não encontrado")
        self.assert_invalid("/doar 100 @alice", usage_part="si mesmo")
        # Integração (frente 1): EVA auto-registra e doa (saldo inicial 100).
        self.assertTrue(self.dispatch("/doar 100 @bob", user=EVA))
        self.assertIn("Doação realizada", self.bot.last_reply_text)

    def test_alvo_case_insensitive(self):
        self.assertTrue(self.dispatch("/doar 10 @CAROL"))
        self.assertIn("Doação realizada", self.bot.last_reply_text)
        self.assertEqual(self.storage.get(3).saldo, 60)

    def test_sem_saldo_nao_grava(self):
        # Regra do game recusa; handler não pode fazer upsert da falha.
        self.assert_invalid("/doar 99999 @bob", usage_part="Saldo insuficiente")


class TestRoubar(Base):
    def test_valido_conserva_moedas_e_gasta_chance(self):
        self.assertTrue(self.dispatch("/roubar @bob"))
        a, b = self.storage.get(1), self.storage.get(2)
        self.assertEqual(a.saldo + b.saldo, 700)
        self.assertEqual(a.roubos, 4)

    def test_sem_arroba_e_case_insensitive(self):
        self.assertTrue(self.dispatch("/roubar BOB"))
        self.assertTrue(self.bot.replies)

    def test_invalidos(self):
        for text in ("/roubar", "/roubar @", "/roubar @@bob", "/roubar @bob!",
                     "/roubar 123", "/roubar @bob @carol", "/roubar @bob lixo"):
            with self.subTest(text=text):
                self.assert_invalid(text, usage_part="/roubar")

    def test_alvo_inexistente_si_mesmo_nao_registrado(self):
        self.assert_invalid("/roubar @ninguem", usage_part="Alvo não encontrado")
        self.assert_invalid("/roubar @alice", usage_part="si mesmo")
        self.assertTrue(self.dispatch("/roubar @bob", user=EVA))  # auto-registro
        self.assertIsNotNone(self.storage.get(99))


class TestComprarEscudo(Base):
    def test_valido(self):
        self.assertTrue(self.dispatch("/comprar_escudo 2"))
        u = self.storage.get(1)
        self.assertEqual((u.escudo, u.saldo), (3, 400))

    def test_sem_quantidade_nao_compra_em_silencio(self):
        self.assert_invalid("/comprar_escudo", usage_part="/comprar_escudo")

    def test_quantidades_invalidas(self):
        for q in ("0", "-1", "1.5", "abc", "999999999999"):
            with self.subTest(q=q):
                self.assert_invalid(f"/comprar_escudo {q}",
                                    usage_part="/comprar_escudo")
        self.assert_invalid("/comprar_escudo 1 extra",
                            usage_part="/comprar_escudo")
        self.assertTrue(self.dispatch("/comprar_escudo 1", user=EVA))
        self.assertEqual(self.storage.get(99).escudo, 2)


class TestComprarSaldoEVerificar(Base):
    """Integração (frente 15): dinheiro real desativado, nunca credita."""

    def test_comprar_saldo_desativado_sem_chamar_pagamento(self):
        for text in ("/comprar_saldo", "/comprar_saldo 100",
                     "/comprar_saldo 999999999999999999", "/comprar_saldo abc"):
            with self.subTest(text=text):
                self.assert_invalid(text, usage_part="desativada")
        self.assertEqual(self.pay.create_calls, [])
        self.assertEqual(self.storage.get(1).saldo, 500)

    def test_verificar_desativado_nunca_credita(self):
        self.pay.check_result = ("approved", True, 250)
        for text in ("/verificar_pagamento abc123",
                     "/verificar_pagamento ../etc", "/verificar_pagamento"):
            with self.subTest(text=text):
                self.assert_invalid(text, usage_part="desativada")
        self.assertEqual(self.pay.check_calls, [])
        self.assertEqual(self.storage.get(1).saldo, 500)

class TestComandosSimples(Base):
    def test_status_regras_loja_top10_validos(self):
        for text, part in (("/status", "Saldo: 500"), ("/regras", "Regras"),
                           ("/loja", "Loja"), ("/top10", "alice - 500")):
            with self.subTest(text=text):
                self.bot.clear()
                self.assertTrue(self.dispatch(text))
                self.assertIn(part, self.bot.last_reply_text)

    def test_args_extras_recusados(self):
        for text in ("/status lixo", "/regras lixo", "/loja lixo",
                     "/top10 lixo"):
            with self.subTest(text=text):
                self.assert_invalid(text, usage_part="Uso:")

    def test_status_auto_registra(self):
        self.assertTrue(self.dispatch("/status", user=EVA))
        self.assertIn("Saldo: 100", self.bot.last_reply_text)

    def test_top10_vazio(self):
        self.storage = FakeStorage([])
        bot = FakeBot()
        BotHandlers(bot, self.storage, GameService(),
                    payment_service=self.pay).register()
        bot.dispatch_text("/top10", from_user=ALICE)
        self.assertIn("alice - 100", bot.last_reply_text)  # auto-registro no /top10


class TestSufixoBotETextoVazio(Base):
    def test_comando_para_este_bot_funciona(self):
        self.assertTrue(self.dispatch("/status@BattleRoyaleBot"))
        self.assertIn("Saldo", self.bot.last_reply_text)
        self.assertTrue(self.dispatch("/doar@BattleRoyaleBot 100 @bob"))
        self.assertEqual(self.storage.get(2).saldo, 300)

    def test_comando_para_outro_bot_ignorado(self):
        before, ups = self.storage.snapshot(), self.storage.upsert_count
        self.assertFalse(self.dispatch("/status@OutroBot"))
        self.assertFalse(self.dispatch("/doar@OutroBot 100 @bob"))
        self.assertEqual(self.bot.replies, [])
        self.assert_no_mutation(before, ups)
        # Mesmo se o despacho deixar passar, o handler ignora em silêncio:
        handler = self.bot.find_handler("doar")
        handler(FakeMessage(text="/doar@OutroBot 100 @bob", from_user=ALICE))
        self.assertEqual(self.bot.replies, [])
        self.assert_no_mutation(before, ups)

    def test_sufixo_nao_vira_alvo(self):
        self.assert_invalid("/roubar@BattleRoyaleBot", usage_part="/roubar")
        self.assert_invalid("/doar@BattleRoyaleBot 100", usage_part="/doar")

    def test_texto_vazio_ou_sem_comando(self):
        for text in ("", "   ", None, "oi", "/", "/desconhecido"):
            with self.subTest(text=text):
                self.assertFalse(self.dispatch(text))
        self.assertEqual(self.bot.replies, [])

    def test_handler_direto_texto_none_e_from_user_none(self):
        # Invocação direta (fora do despacho) também não pode explodir.
        for cmd in ("status", "doar", "roubar", "comprar_saldo"):
            handler = self.bot.find_handler(cmd)
            handler(FakeMessage(text=None, from_user=ALICE))
            handler(FakeMessage(text=f"/{cmd}", from_user=None))
        self.assertTrue(self.bot.replies)


class TestComandosNovosReais(Base):
    def test_todos_registrados(self):
        cmds = set(self.bot.registered_commands())
        self.assertTrue({"comprar", "confirmar", "inventario", "historico",
                         "sorteio", "sorteio_status", "sortear", "roleta",
                         "sacar", "confirmar_saque", "retirar_cofre", "admin"}
                        <= cmds)

    def test_admin_recusa_nao_admin_sem_mutacao(self):
        self.assert_invalid("/admin relatorio", usage_part="administrador")
        self.assertFalse(self.dispatch("/admin@OutroBot banir 2"))

class TestWelcome(Base):
    def _welcome(self, members):
        return self.bot.dispatch(FakeMessage(
            text=None, from_user=ALICE, chat=FakeChat(-1001),
            new_chat_members=members))

    def test_novo_membro_registrado(self):
        self._welcome([FakeUser(7, "davi", "Davi")])
        u = self.storage.get(7)
        self.assertEqual((u.saldo, u.escudo, u.roubos), (100, 1, 5))
        self.assertTrue(self.bot.sent)

    def test_sem_username_nao_expulsa_por_padrao(self):
        # Integração (frentes 1+18): sem @ registra e recebe dica, sem kick.
        self._welcome([FakeUser(8, None, "SemArroba"),
                       FakeUser(9, "elisa", "Elisa")])
        self.assertIsNotNone(self.storage.get(8))
        self.assertIsNotNone(self.storage.get(9))
        self.assertEqual(self.bot.kicks, [])

    def test_membros_ausentes_e_existentes(self):
        handler = [h["func"] for h in self.bot.handlers
                   if "new_chat_members" in h["content_types"]][0]
        handler(FakeMessage(new_chat_members=None))  # não explode
        handler(FakeMessage(new_chat_members=[]))
        self._welcome([FakeUser(1, "alice", "Alice")])  # já existe
        self.assertEqual(self.storage.get(1).saldo, 500)  # sem reset


class TestRobustez(Base):
    def test_storage_quebra_vira_resposta_generica(self):
        self.storage.fail_get = True
        self.assertTrue(self.dispatch("/status"))  # exceção não escapa
        self.assertIn("Algo deu errado", self.bot.last_reply_text)

    def test_game_quebra_sem_upsert(self):
        class GameQuebrado(GameService):
            def donate(self, *a):
                raise RuntimeError("boom")
        bot = FakeBot()
        BotHandlers(bot, self.storage, GameQuebrado(),
                    payment_service=self.pay).register()
        before, ups = self.storage.snapshot(), self.storage.upsert_count
        bot.dispatch_text("/doar 100 @bob", from_user=ALICE)
        self.assertIn("Algo deu errado", bot.last_reply_text)
        self.assert_no_mutation(before, ups)

    def test_pagamento_desativado_sem_mutacao(self):
        self.assert_invalid("/comprar_saldo 100", usage_part="desativada")
        self.assert_invalid("/verificar_pagamento abc123",
                            usage_part="desativada")

    def test_reply_quebra_nao_escapa(self):
        self.bot.fail_reply = True
        self.assertTrue(self.dispatch("/status"))  # cai p/ send_message
        self.assertTrue(self.bot.sent)
        self.bot.fail_send = True
        self.assertTrue(self.dispatch("/status"))  # ambos falham: silêncio

    def test_comandos_atuais_preservados(self):
        self.assertTrue(
            {"regras", "status", "roubar", "doar", "top10", "loja",
             "comprar_escudo", "comprar_saldo", "verificar_pagamento"}
            <= set(self.bot.registered_commands()))


if __name__ == "__main__":
    unittest.main()
