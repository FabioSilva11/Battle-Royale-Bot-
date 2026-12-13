"""Testes da frente 11 (admin). Rodar:
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front11 -v
"""
import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

from battle_royale.services.admin_service import AdminService, parse_admin_ids

ADMIN, OUTRO_ADMIN, JOGADOR = 111, 222, 999
FIXO = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def make(**kw):
    kw.setdefault("admin_ids", [ADMIN, OUTRO_ADMIN])
    kw.setdefault("clock", lambda: FIXO)
    return AdminService(**kw)


class TestAutorizacao(unittest.TestCase):
    def test_env_admin_ids(self):
        with mock.patch.dict(os.environ, {"ADMIN_IDS": "111, 222;lixo,333"}):
            a = AdminService(clock=lambda: FIXO)
        self.assertEqual(a.admin_ids, frozenset({111, 222, 333}))

    def test_sem_env_sem_admin_fail_closed(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            a = AdminService()
        self.assertFalse(a.is_admin(ADMIN))
        self.assertFalse(a.set_price(ADMIN, "escudo", 1)[0])

    def test_injetado_vence_env_e_parse(self):
        self.assertEqual(parse_admin_ids(""), frozenset())
        self.assertEqual(parse_admin_ids(None), frozenset())
        self.assertTrue(make().is_admin(ADMIN))
        self.assertFalse(make().is_admin(JOGADOR))
        self.assertFalse(make().is_admin("111"))  # tipo errado não autoriza
        self.assertFalse(make().is_admin(True))

    def test_nao_admin_recusado_sem_efeito(self):
        a = make()
        a.credit_tax(30)
        estado_antes = a.to_state()
        for chamada in (
            lambda: a.set_price(JOGADOR, "escudo", 1),
            lambda: a.ban(JOGADOR, 42),
            lambda: a.unban(JOGADOR, 42),
            lambda: a.report(JOGADOR, users=[]),
            lambda: a.format_report(JOGADOR, users=[]),
            lambda: a.audit_entries(JOGADOR),
        ):
            ok, _ = chamada()
            self.assertFalse(ok)
        # sem efeito algum: nem preço/ban/tesouro, nem auditoria
        self.assertEqual(a.to_state(), estado_antes)


class TestTesouro(unittest.TestCase):
    def test_credit_tax_contrato_frente14(self):
        a = make()
        self.assertEqual(a.credit_tax(10), 10)   # taxa já calculada (10%)
        self.assertEqual(a.credit_tax(0), 10)
        self.assertEqual(a.credit_tax(25), 35)
        self.assertEqual(a.treasury, 35)

    def test_credit_tax_from_calcula_10_por_cento_floor(self):
        a = make()
        self.assertEqual(a.credit_tax_from(100), 10)
        self.assertEqual(a.credit_tax_from(105), 10)  # floor
        self.assertEqual(a.credit_tax_from(9), 0)
        self.assertEqual(a.treasury, 20)

    def test_credit_tax_invalido_sem_efeito(self):
        a = make()
        for v in (-1, 1.5, "10", True, None):
            with self.assertRaises(ValueError):
                a.credit_tax(v)
        self.assertEqual(a.treasury, 0)


class TestPrecosEBanimento(unittest.TestCase):
    def test_ajustar_preco(self):
        a = make()
        self.assertEqual(a.get_price("escudo"), 50)
        ok, msg = a.set_price(ADMIN, "Escudo", 80)
        self.assertTrue(ok)
        self.assertEqual(a.get_price("escudo"), 80)
        self.assertIn("50 -> 80", msg)
        ok, _ = a.set_price(ADMIN, "escudo", 0)
        self.assertFalse(ok)
        self.assertEqual(a.get_price("escudo"), 80)
        ok, _ = a.set_price(ADMIN, "novo_item", 15)  # item novo entra
        self.assertTrue(ok)
        self.assertEqual(a.get_price("novo_item"), 15)

    def test_banir_desbanir(self):
        a = make()
        self.assertFalse(a.is_banned(42))
        self.assertTrue(a.ban(ADMIN, 42, "spam")[0])
        self.assertTrue(a.is_banned(42))
        self.assertTrue(a.ban(ADMIN, 42)[0])  # idempotente
        self.assertTrue(a.unban(OUTRO_ADMIN, 42)[0])
        self.assertFalse(a.is_banned(42))
        self.assertTrue(a.unban(ADMIN, 42)[0])  # idempotente

    def test_nao_bane_admin(self):
        a = make()
        ok, _ = a.ban(ADMIN, OUTRO_ADMIN)
        self.assertFalse(ok)
        self.assertFalse(a.is_banned(OUTRO_ADMIN))


class TestRelatorioEAuditoria(unittest.TestCase):
    def test_relatorio_dicts_objetos_e_mapping(self):
        a = make()
        a.credit_tax(20)
        a.ban(ADMIN, 42)
        users = {"1": {"saldo": 100}, "2": SimpleNamespace(saldo=50),
                 "3": {"saldo": -5}}  # saldo negativo conta 0
        ok, r = a.report(ADMIN, users=users)
        self.assertTrue(ok)
        self.assertEqual(r["jogadores"], 3)
        self.assertEqual(r["moedas_em_circulacao"], 150)
        self.assertEqual(r["tesouro"], 20)
        self.assertEqual(r["total"], 170)
        self.assertEqual(r["banidos"], 1)
        self.assertEqual(r["gerado_em"], FIXO.isoformat())

    def test_relatorio_via_users_provider_e_texto(self):
        a = make(users_provider=lambda: [{"saldo": 7}])
        ok, texto = a.format_report(ADMIN)
        self.assertTrue(ok)
        self.assertIn("Jogadores: 1", texto)
        self.assertIn("Moedas em circulação: 7", texto)

    def test_auditoria_quem_oque_quando_antes_depois(self):
        a = make()
        a.credit_tax(10)
        a.set_price(ADMIN, "escudo", 80)
        a.set_price(ADMIN, "escudo", -1)       # tentativa inválida audita
        a.ban(OUTRO_ADMIN, 42, "spam")
        a.unban(OUTRO_ADMIN, 42)
        a.report(ADMIN, users=[])
        ok, entries = a.audit_entries(ADMIN)
        self.assertTrue(ok)
        acoes = [(e["quem"], e["acao"], e["antes"], e["depois"], e["resultado"])
                 for e in entries]
        self.assertEqual(acoes, [
            ("sistema:taxa", "credit_tax", 0, 10, "ok"),
            (ADMIN, "ajustar_preco", 50, 80, "ok"),
            (ADMIN, "ajustar_preco", 80, 80, "erro"),
            (OUTRO_ADMIN, "banir", False, True, "ok"),
            (OUTRO_ADMIN, "desbanir", True, False, "ok"),
            (ADMIN, "relatorio", None, None, "ok"),
        ])
        self.assertTrue(all(e["quando"] == FIXO.isoformat() for e in entries))
        self.assertEqual(entries[3]["detalhe"], "spam")
        self.assertEqual(entries[3]["alvo"], 42)

    def test_estado_round_trip_persistencia(self):
        a = make()
        a.credit_tax(33)
        a.set_price(ADMIN, "escudo", 60)
        a.ban(ADMIN, 42)
        b = AdminService.from_state(a.to_state(), admin_ids=[ADMIN],
                                    clock=lambda: FIXO)
        self.assertEqual(b.treasury, 33)
        self.assertEqual(b.get_price("escudo"), 60)
        self.assertTrue(b.is_banned(42))
        self.assertEqual(b.to_state(), a.to_state())


if __name__ == "__main__":
    unittest.main()
