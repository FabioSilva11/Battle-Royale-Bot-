"""Frente 6: ranking/top10 e isolamento por grupo. stdlib unittest.

Rodar: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front06 -v
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from battle_royale.domain.user import User
from battle_royale.domain.ranking import (
    EMPTY_GROUP_MESSAGE,
    belongs_to_group,
    find_target_in_group,
    format_top10,
    migrate_legacy_records,
    normalize_username,
    rank_users,
)
from battle_royale.data.user_repository import UserStorage

G1, G2 = -1001, -2002


def make(user_id, group_id, user_name, saldo, nome=None):
    return User(group_id=group_id, user_id=user_id, nome=nome or user_name,
                sobrenome=None, user_name=user_name, saldo=saldo)


def fixture_users():
    return [
        make(1, G1, "Ana", 500),
        make(2, G2, "Beto", 9999),      # mais rico, outro grupo
        make(3, G1, "carlos", 500),     # empate com Ana
        make(4, G1, "Duda", 700),
        make(5, None, "Legado", 8888),  # sem grupo: fora de tudo
        make(6, G2, "ana2", 100),
    ]


class RankingTest(unittest.TestCase):
    def test_top10_so_do_grupo(self):
        ranked = rank_users(fixture_users(), G1)
        self.assertEqual([u.user_id for u in ranked], [4, 1, 3])

    def test_empate_deterministico_independe_da_ordem(self):
        users = fixture_users()
        a = [u.user_id for u in rank_users(users, G1)]
        b = [u.user_id for u in rank_users(list(reversed(users)), G1)]
        self.assertEqual(a, b)
        # saldo 500: 'ana' < 'carlos' no casefold -> Ana antes
        self.assertEqual(a, [4, 1, 3])

    def test_empate_mesmo_username_menor_user_id(self):
        users = [make(9, G1, "Zoe", 100), make(7, G1, "zoe", 100)]
        self.assertEqual([u.user_id for u in rank_users(users, G1)], [7, 9])

    def test_grupo_vazio_e_none(self):
        self.assertEqual(rank_users(fixture_users(), -9999), [])
        self.assertEqual(rank_users(fixture_users(), None), [])
        self.assertEqual(rank_users([], G1), [])
        text = format_top10(fixture_users(), -9999)
        self.assertIn(EMPTY_GROUP_MESSAGE, text)
        self.assertNotIn("Beto", text)

    def test_format_top10_nao_vaza(self):
        text = format_top10(fixture_users(), G1)
        self.assertIn("Duda - 700", text)
        self.assertNotIn("Beto", text)
        self.assertNotIn("Legado", text)

    def test_limit(self):
        self.assertEqual(len(rank_users(fixture_users(), G1, limit=2)), 2)
        self.assertEqual(rank_users(fixture_users(), G1, limit=0), [])


class TargetTest(unittest.TestCase):
    def test_case_insensitive_e_arroba(self):
        users = fixture_users()
        for query in ("ana", "ANA", "@Ana", " @aNa "):
            found = find_target_in_group(users, query, G1)
            self.assertIsNotNone(found, query)
            self.assertEqual(found.user_id, 1)

    def test_alvo_de_outro_grupo_nao_encontrado(self):
        users = fixture_users()
        self.assertIsNone(find_target_in_group(users, "Beto", G1))
        self.assertEqual(find_target_in_group(users, "beto", G2).user_id, 2)

    def test_legado_sem_grupo_e_group_none_fail_closed(self):
        users = fixture_users()
        self.assertIsNone(find_target_in_group(users, "Legado", G1))
        self.assertIsNone(find_target_in_group(users, "Ana", None))
        self.assertIsNone(find_target_in_group(users, "", G1))
        self.assertIsNone(find_target_in_group(users, None, G1))

    def test_belongs_to_group_tipo_str_int(self):
        self.assertTrue(belongs_to_group(make(1, G1, "Ana", 1), G1))
        self.assertTrue(belongs_to_group(make(1, str(G1), "Ana", 1), G1))
        self.assertFalse(belongs_to_group(make(1, G1, "Ana", 1), G2))
        self.assertFalse(belongs_to_group(make(1, None, "Ana", 1), G1))
        self.assertFalse(belongs_to_group(make(1, G1, "Ana", 1), None))

    def test_normalize(self):
        self.assertEqual(normalize_username("@Ana"), "ana")
        self.assertEqual(normalize_username(None), "")
        self.assertEqual(normalize_username("  "), "")


class StorageQueryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "usuarios.json")
        data = {str(u.user_id): u.to_dict() for u in fixture_users()}
        Path(self.path).write_text(json.dumps(data), encoding="utf-8")
        self.storage = UserStorage(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_get_by_username_com_grupo(self):
        self.assertEqual(self.storage.get_by_username("ANA", group_id=G1).user_id, 1)
        self.assertIsNone(self.storage.get_by_username("Beto", group_id=G1))
        self.assertIsNone(self.storage.get_by_username("Ana", group_id=None))

    def test_get_by_username_legado_global_compat(self):
        # Sem group_id: compatibilidade antiga (documentado, nao usar no jogo)
        self.assertEqual(self.storage.get_by_username("beto").user_id, 2)

    def test_top10_e_users_in_group(self):
        self.assertEqual([u.user_id for u in self.storage.top10(G1)], [4, 1, 3])
        self.assertEqual(self.storage.top10(-9999), [])
        self.assertEqual({u.user_id for u in self.storage.users_in_group(G2)}, {2, 6})
        self.assertEqual(self.storage.users_in_group(None), [])


class MigrationTest(unittest.TestCase):
    def legacy(self):
        return {
            "1": {"group_id": G1, "user_id": 1, "user_name": "Ana", "saldo": 500},
            "2": {"user_id": 2, "user_name": "Beto", "saldo": 300},          # sem group_id
            "3": {"group_id": None, "user_id": 3, "user_name": "ANA", "saldo": 1},
        }

    def test_sem_default_nao_inventa_grupo_nem_muda_chave(self):
        data = self.legacy()
        snapshot = copy.deepcopy(data)
        new, report = migrate_legacy_records(data)
        self.assertEqual(data, snapshot)  # entrada intacta
        self.assertEqual(set(new), {"1", "2", "3"})
        self.assertEqual(new["1"]["saldo"], 500)
        self.assertEqual(report["sem_group_id_restantes"], 2)
        self.assertEqual(report["group_id_preenchidos"], 0)

    def test_com_default_grupo_unico_e_duplicados(self):
        new, report = migrate_legacy_records(self.legacy(), default_group_id=G1)
        self.assertEqual(new["2"]["group_id"], G1)
        self.assertEqual(new["3"]["group_id"], G1)
        self.assertEqual(report["group_id_preenchidos"], 2)
        self.assertEqual(report["sem_group_id_restantes"], 0)
        # 'Ana' e 'ANA' no mesmo grupo apos preencher -> revisar
        self.assertEqual(report["usernames_duplicados_no_grupo"], ["ana"])


if __name__ == "__main__":
    unittest.main()
