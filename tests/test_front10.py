"""Testes Frente 10 — loja. Rodar: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front10 -v"""
import copy
import unittest
from datetime import datetime, timedelta, timezone

from battle_royale.domain.user import User
from battle_royale.services.shop_service import CATALOG, ShopService


def make_user(saldo=500, escudo=1, roubos=5, user_id=1):
    return User(None, user_id, "A", None, "a", saldo=saldo, escudo=escudo, roubos=roubos)


class FakeClock:
    def __init__(self):
        self.t = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    def __call__(self):
        return self.t
    def advance(self, seconds):
        self.t += timedelta(seconds=seconds)


def snapshot(u):
    return (u.saldo, u.escudo, u.roubos,
            copy.deepcopy(getattr(u, "inventario", {})),
            copy.deepcopy(getattr(u, "transacoes", [])))


class TestCatalogo(unittest.TestCase):
    def test_catalogo_e_precos(self):
        self.assertEqual(CATALOG["escudo"].preco, 50)
        self.assertNotIn("chance_extra", CATALOG)  # ataques 5/dia p/ todos
        self.assertEqual(CATALOG["amuleto"].preco, 80)
        self.assertTrue(CATALOG["titulo_dourado"].unico)
        txt = ShopService().catalog_text()
        for item_id in CATALOG:
            self.assertIn(item_id, txt)


class TestCompraDuasEtapas(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.shop = ShopService(clock=self.clock)

    def test_prepare_nao_muta_e_confirm_debita_e_entrega_junto(self):
        u = make_user(saldo=500, escudo=1)
        before = snapshot(u)
        prep = self.shop.prepare_purchase(u, "escudo", 2)
        self.assertTrue(prep.ok, prep.message)
        self.assertEqual(prep.total, 100)
        self.assertEqual(snapshot(u), before)  # etapa 1: zero mutação
        res = self.shop.confirm_purchase(u, prep.token)
        self.assertTrue(res.ok, res.message)
        self.assertEqual((u.saldo, u.escudo), (400, 3))
        tx = res.transaction
        self.assertEqual((tx.item_id, tx.quantidade, tx.preco_unitario, tx.total), ("escudo", 2, 50, 100))
        self.assertEqual((tx.saldo_antes, tx.saldo_depois), (500, 400))
        self.assertEqual(tx.timestamp, "2026-12-13T12:00:00+00:00")
        self.assertEqual(self.shop.history(u)[0]["id"], tx.id)

    def test_confirm_token_reutilizado_e_de_outro_usuario(self):
        u, outro = make_user(), make_user(user_id=2)
        prep = self.shop.prepare_purchase(u, "amuleto", 1)
        self.assertEqual(self.shop.confirm_purchase(outro, prep.token).code, "pending_wrong_user")
        self.assertEqual(snapshot(outro), snapshot(make_user(user_id=2)))
        # tentativa de outro jogador não queima o token do dono
        self.assertTrue(self.shop.confirm_purchase(u, prep.token).ok)
        self.assertEqual(self.shop.confirm_purchase(u, prep.token).code, "pending_not_found")
        self.assertEqual(u.inventario.get("amuleto"), 1)  # só uma entrega

    def test_expiracao_e_cancelamento_sem_mutacao(self):
        u = make_user()
        before = snapshot(u)
        prep = self.shop.prepare_purchase(u, "amuleto", 1)
        self.clock.advance(121)
        self.assertEqual(self.shop.confirm_purchase(u, prep.token).code, "pending_expired")
        self.assertEqual(snapshot(u), before)
        prep2 = self.shop.prepare_purchase(u, "amuleto", 1)
        self.assertTrue(self.shop.cancel_purchase(u, prep2.token).ok)
        self.assertEqual(self.shop.confirm_purchase(u, prep2.token).code, "pending_not_found")
        self.assertEqual(snapshot(u), before)

    def test_revalidacao_no_confirm_saldo_mudou(self):
        u = make_user(saldo=100)
        prep = self.shop.prepare_purchase(u, "amuleto", 1)  # 80, ok na etapa 1
        u.saldo = 10  # gastou em outra coisa entre as etapas
        res = self.shop.confirm_purchase(u, prep.token)
        self.assertEqual(res.code, "insufficient_balance")
        self.assertEqual((u.saldo, self.shop.inventory(u).get("amuleto", 0)), (10, 0))
        self.assertEqual(self.shop.history(u), [])


class TestErrosSemMutacao(unittest.TestCase):
    def setUp(self):
        self.shop = ShopService(clock=FakeClock())

    def assert_sem_mutacao(self, u, fn):
        before = snapshot(u)
        res = fn()
        self.assertFalse(res.ok)
        self.assertEqual(snapshot(u), before)
        return res

    def test_saldo_insuficiente(self):
        u = make_user(saldo=49)
        res = self.assert_sem_mutacao(u, lambda: self.shop.buy(u, "escudo", 1))
        self.assertEqual(res.code, "insufficient_balance")
        self.assertEqual(res.total, 50)

    def test_quantidades_invalidas(self):
        for q in (0, -1, 11, 1.5, "2", True, None):
            u = make_user(saldo=10_000)
            res = self.assert_sem_mutacao(u, lambda q=q: self.shop.buy(u, "escudo", q))
            self.assertEqual(res.code, "invalid_quantity", q)

    def test_item_desconhecido(self):
        u = make_user()
        res = self.assert_sem_mutacao(u, lambda: self.shop.buy(u, "bazuca", 1))
        self.assertEqual(res.code, "unknown_item")

    def test_sem_compra_parcial_no_teto(self):
        u = make_user(saldo=1000, escudo=2)  # pede 5, caberia 1: nada acontece
        res = self.assert_sem_mutacao(u, lambda: self.shop.buy(u, "escudo", 5))
        self.assertEqual(res.code, "cap_exceeded")
        u2, msg = self.shop.buy_shield(u, 5)  # legado também sem parcial
        self.assertEqual((u2.saldo, u2.escudo), (1000, 2))
        self.assertIn("Nada foi comprado", msg)

    def test_cosmetico_unico(self):
        u = make_user(saldo=1000)
        self.assertTrue(self.shop.buy(u, "titulo_dourado", 1).ok)
        self.assertEqual(u.saldo, 800)
        res = self.assert_sem_mutacao(u, lambda: self.shop.buy(u, "titulo_dourado", 1))
        self.assertEqual(res.code, "already_owned")
        u2 = make_user(saldo=1000)
        res2 = self.assert_sem_mutacao(u2, lambda: self.shop.buy(u2, "moldura_neon", 2))
        self.assertEqual(res2.code, "invalid_quantity")


class TestInventarioHistoricoERecharge(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.shop = ShopService(clock=self.clock)

    def test_inventario_e_historico_completos(self):
        u = make_user(saldo=500, escudo=1)
        self.shop.buy(u, "amuleto", 2)        # -160
        self.clock.advance(60)
        self.shop.buy(u, "escudo", 1)         # -50
        self.assertEqual(u.saldo, 290)
        self.assertEqual(self.shop.inventory(u), {"amuleto": 2, "escudo": 2})
        self.assertIn("Amuleto", self.shop.inventory_text(u))
        hist = self.shop.history(u)
        self.assertEqual(len(hist), 2)
        self.assertEqual((hist[0]["saldo_antes"], hist[0]["saldo_depois"]), (500, 340))
        self.assertEqual((hist[1]["item_id"], hist[1]["total"]), ("escudo", 50))
        self.assertNotEqual(hist[0]["timestamp"], hist[1]["timestamp"])
        self.assertIn("escudo x1", self.shop.history_text(u))
        self.assertEqual(len(self.shop.history(u, limit=1)), 1)

    def test_sem_chance_extra_e_teto_amuleto(self):
        u = make_user(saldo=10_000, roubos=5)
        self.assertEqual(self.shop.buy(u, "chance_extra", 1).code, "unknown_item")
        self.assertEqual(u.roubos, 5)
        self.assertEqual(self.shop.buy(u, "amuleto", 4).code, "cap_exceeded")

    def test_recharge_gratuito_desativado(self):
        u = make_user(saldo=100)
        before = snapshot(u)
        u2, msg = self.shop.recharge_balance(u, 500)
        self.assertEqual(u2.saldo, 100)
        self.assertEqual(snapshot(u), before)
        self.assertIn("desativada", msg)

    def test_buy_shield_legado_ok(self):
        u = make_user(saldo=200, escudo=1)
        u2, msg = self.shop.buy_shield(u, 2)
        self.assertEqual((u2.saldo, u2.escudo), (100, 3))
        self.assertIn("Compra realizada", msg)
        self.assertEqual(len(self.shop.history(u)), 1)


if __name__ == "__main__":
    unittest.main()
