"""Frente 8: validação/saneamento de models.User (stdlib unittest)."""
import json
import math
import unittest

import battle_royale.core.config as config
import battle_royale.domain.user as models
from battle_royale.domain.user import User

OLD = {  # usuarios.json antigo, sem nenhum campo novo
    "group_id": -100123, "user_id": 42, "nome": "Fabio", "sobrenome": None,
    "user_name": "fabio", "saldo": 250, "roubos": 3, "escudo": 2,
    "last_roubo_reset": "2026-12-13T10:00:00",
    "recebimentos_data": "2026-12-13", "recebimentos_hoje": 1,
}


class UserIdTest(unittest.TestCase):
    def test_sem_user_id_value_error_claro(self):
        for bad in ({}, {"user_id": None}, {"user_id": "abc"}, {"user_id": True},
                    {"user_id": 0}, {"user_id": -7}, {"user_id": 1.5}, {"user_id": []}):
            with self.assertRaises(ValueError, msg=str(bad)):
                User.from_dict(bad)

    def test_data_nao_dict(self):
        for bad in (None, [], "x", 42):
            with self.assertRaises(ValueError):
                User.from_dict(bad)

    def test_user_id_coercao_legada(self):
        self.assertEqual(User.from_dict({"user_id": "42"}).user_id, 42)
        self.assertEqual(User.from_dict({"user_id": 42.0}).user_id, 42)

    def test_construtor_tambem_valida(self):
        with self.assertRaises(ValueError):
            User(None, None, None, None, None)


class ClampTest(unittest.TestCase):
    def test_negativos_clampados_no_objeto_e_no_dict(self):
        u = User.from_dict({"user_id": 1, "saldo": -50, "roubos": -2,
                            "escudo": -1, "recebimentos_hoje": -3, "cofre": -9})
        self.assertEqual((u.saldo, u.roubos, u.escudo, u.recebimentos_hoje, u.cofre),
                         (0, 0, 0, 2, 0))  # recebimentos corrompido = fail-closed (frente 5)
        d = u.to_dict()
        self.assertEqual((d["saldo"], d["roubos"], d["cofre"]), (0, 0, 0))

    def test_mutacao_invalida_nao_e_mascarada_so_no_dict(self):
        u = User(None, 1, None, None, None)
        u.saldo, u.roubos, u.escudo = -5, -1, 999
        d = u.to_dict()
        self.assertEqual(d["saldo"], u.saldo)   # objeto e dict concordam
        self.assertEqual((u.saldo, u.roubos), (0, 0))
        self.assertEqual(u.escudo, config.MAX_SHIELDS)

    def test_escudo_respeita_max_shields_do_config(self):
        original = config.MAX_SHIELDS
        try:
            config.MAX_SHIELDS = 5
            self.assertEqual(User.from_dict({"user_id": 1, "escudo": 5}).escudo, 5)
            self.assertEqual(User.from_dict({"user_id": 1, "escudo": 99}).escudo, 5)
            config.MAX_SHIELDS = 1
            self.assertEqual(User.from_dict({"user_id": 1, "escudo": 3}).escudo, 1)
            config.MAX_SHIELDS = "lixo"  # config inválido -> teto seguro 3
            self.assertEqual(User.from_dict({"user_id": 1, "escudo": 99}).escudo, 3)
        finally:
            config.MAX_SHIELDS = original


class TypeSanitizeTest(unittest.TestCase):
    def test_tipos_errados_viram_zero_sem_explodir(self):
        for bad in ("abc", None, True, 10.9, math.nan, math.inf, [], {}, object()):
            u = User.from_dict({"user_id": 1, "saldo": bad, "roubos": bad})
            self.assertEqual((u.saldo, u.roubos), (0, 0), msg=repr(bad))

    def test_coercoes_legadas_aceitas(self):
        u = User.from_dict({"user_id": 1, "saldo": "150", "roubos": 4.0, "cofre": " 20 "})
        self.assertEqual((u.saldo, u.roubos, u.cofre), (150, 4, 20))

    def test_strings(self):
        u = User.from_dict({"user_id": 1, "nome": 123, "sobrenome": "  Silva ",
                            "user_name": "@fabio", "group_id": "lixo"})
        self.assertIsNone(u.nome)
        self.assertEqual(u.sobrenome, "Silva")
        self.assertEqual(u.user_name, "fabio")
        self.assertIsNone(u.group_id)
        self.assertIsNone(User.from_dict({"user_id": 1, "user_name": "  "}).user_name)
        self.assertEqual(User.from_dict(OLD).group_id, -100123)  # supergrupo

    def test_datas(self):
        u = User.from_dict({"user_id": 1, "last_roubo_reset": "ontem",
                            "recebimentos_data": "2026-13-40",
                            "raffle_last_date": "2026-12-13T09:00:00",
                            "roleta_data": "2026-12-13"})
        self.assertIsNone(u.last_roubo_reset)
        self.assertIsNone(u.recebimentos_data)
        self.assertEqual(u.raffle_last_date, "2026-12-13")
        self.assertEqual(u.roleta_data, "2026-12-13")
        z = User.from_dict({"user_id": 1, "last_roubo_reset": "2026-12-13T10:00:00Z"})
        self.assertEqual(z.last_roubo_reset, "2026-12-13T10:00:00Z")


class NewFieldsTest(unittest.TestCase):
    def test_defaults_retrocompativeis_no_arquivo_antigo(self):
        u = User.from_dict(dict(OLD))
        self.assertEqual((u.cofre, u.inventory, u.banned, u.raffle_last_date),
                         (0, {}, False, None))
        self.assertEqual((u.roleta_data, u.roleta_giros_hoje, u.roleta_total_giros,
                          u.roleta_total_apostado, u.roleta_total_ganho,
                          u.roleta_historico), (None, 0, 0, 0, 0, []))
        self.assertEqual((u.saldo, u.roubos, u.escudo), (250, 3, 2))  # intactos

    def test_defaults_construtor_vs_carga_sem_campo(self):
        novo = User(None, 1, None, None, None)
        self.assertEqual((novo.saldo, novo.roubos, novo.escudo), (100, 5, 1))
        carregado = User.from_dict({"user_id": 1})  # legado: sem graça
        self.assertEqual((carregado.saldo, carregado.roubos, carregado.escudo), (0, 0, 0))

    def test_inventory_e_banned(self):
        u = User.from_dict({"user_id": 1, "banned": "true",
                            "inventory": {"pocao": 2, "escudo_extra": -1,
                                          "lixo": "x", 7: 1, "": 3, "chave": "4"}})
        self.assertTrue(u.banned)
        self.assertEqual(u.inventory, {"pocao": 2, "escudo_extra": 0, "chave": 4})
        for raw, expected in ((True, True), (1, True), (0, False), ("false", False),
                              ("sim", False), (None, False), ([], False)):
            self.assertEqual(User.from_dict({"user_id": 1, "banned": raw}).banned, expected)
        self.assertEqual(User.from_dict({"user_id": 1, "inventory": "x"}).inventory, {})

    def test_roleta_plana_aninhada_e_historico(self):
        u = User.from_dict({"user_id": 1, "roleta_giros_hoje": 2,
                            "roleta": {"data": "2026-12-13", "giros_hoje": 9,
                                       "total_giros": 30, "total_apostado": -5,
                                       "historico": [{"premio": 10, "obj": {"a": 1}},
                                                     "lixo", {"premio": "x"}]}})
        self.assertEqual(u.roleta_data, "2026-12-13")
        self.assertEqual(u.roleta_giros_hoje, 2)      # plano vence aninhado
        self.assertEqual(u.roleta_total_giros, 30)
        self.assertEqual(u.roleta_total_apostado, 0)   # negativo clampado
        self.assertEqual(u.roleta_historico, [{"premio": 10}, {"premio": "x"}])
        self.assertNotIn("roleta", u.to_dict())        # grava só o formato plano

    def test_historico_limitado(self):
        u = User.from_dict({"user_id": 1,
                            "roleta_historico": [{"i": i} for i in range(80)]})
        self.assertEqual(len(u.roleta_historico), models.ROLETA_HISTORICO_MAX)
        self.assertEqual(u.roleta_historico[-1], {"i": 79})


class RoundTripTest(unittest.TestCase):
    def test_round_trip_estavel_e_json(self):
        u = User.from_dict({**OLD, "cofre": 70, "inventory": {"pocao": 1},
                            "banned": True, "raffle_last_date": "2026-12-12",
                            "roleta_data": "2026-12-13", "roleta_giros_hoje": 3,
                            "roleta_total_giros": 9, "roleta_total_apostado": 90,
                            "roleta_total_ganho": 120,
                            "roleta_historico": [{"premio": 40}]})
        d1 = u.to_dict()
        json.dumps(d1)  # serializável
        u2 = User.from_dict(json.loads(json.dumps(d1)))
        self.assertEqual(u, u2)
        self.assertEqual(u2.to_dict(), d1)  # idempotente

    def test_chaves_desconhecidas_preservadas(self):
        u = User.from_dict({**OLD, "campo_de_outra_frente": {"x": [1, 2]},
                            "saldo": 10})
        d = u.to_dict()
        self.assertEqual(d["campo_de_outra_frente"], {"x": [1, 2]})
        self.assertEqual(d["saldo"], 10)  # canônico não é sobrescrito
        self.assertEqual(User.from_dict(d).to_dict(), d)

    def test_to_dict_nao_compartilha_mutaveis(self):
        u = User.from_dict({"user_id": 1, "inventory": {"a": 1},
                            "roleta_historico": [{"i": 1}]})
        d = u.to_dict()
        d["inventario"]["a"] = 99
        d["roleta_historico"][0]["i"] = 99
        self.assertEqual(u.inventory["a"], 1)
        self.assertEqual(u.roleta_historico[0]["i"], 1)


if __name__ == "__main__":
    unittest.main()
