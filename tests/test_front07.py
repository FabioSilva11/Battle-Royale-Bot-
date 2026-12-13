"""Testes da frente 7 (storage): lock, escrita atômica, backup/quarentena,
recuperação de corrupção, crash simulado e API transacional.

Rodar: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front07 -v
"""
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import battle_royale.data.user_repository as storage_mod
from battle_royale.domain.user import User
from battle_royale.data.user_repository import UserStorage


def make_user(uid, saldo=100, username=None):
    return User(group_id=1, user_id=uid, nome=f"U{uid}", sobrenome=None,
                user_name=username or f"user{uid}", saldo=saldo)


class StorageTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.path = self.dir / "usuarios.json"
        self.storage = UserStorage(str(self.path))

    def tearDown(self):
        self._tmp.cleanup()

    def quarantine_files(self):
        return sorted(p.name for p in self.dir.glob("*.corrupt-*"))


class TestCompat(StorageTestBase):
    def test_roundtrip_original_api(self):
        self.assertEqual(self.storage.load(), {})
        self.assertIsNone(self.storage.get(1))
        self.assertTrue(self.storage.add_if_absent(make_user(1, 500)))
        self.assertFalse(self.storage.add_if_absent(make_user(1, 999)))
        self.assertEqual(self.storage.get(1).saldo, 500)
        self.assertEqual(self.storage.get_by_username("user1").user_id, 1)
        self.assertIsNone(self.storage.get_by_username("ninguem"))
        self.assertIsNone(self.storage.get_by_username(""))
        self.storage.upsert(make_user(1, 700))
        self.assertEqual(self.storage.all_users()["1"].saldo, 700)
        # Formato em disco continua o mesmo: dict {str(id): registro}.
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["1"]["saldo"], 700)

    def test_save_creates_backup_and_parent_dirs(self):
        nested = UserStorage(str(self.dir / "sub" / "u.json"))
        nested.upsert(make_user(1))
        self.assertTrue((self.dir / "sub" / "u.json.bak").exists())


class TestCorruptionRecovery(StorageTestBase):
    def test_corrupt_main_recovers_from_backup_and_quarantines(self):
        self.storage.upsert(make_user(1, 500))
        self.storage.upsert(make_user(2, 300))
        self.path.write_text("{json quebrado", encoding="utf-8")

        data = self.storage.load()
        self.assertEqual(set(data), {"1", "2"})          # nada se perdeu
        self.assertEqual(data["1"]["saldo"], 500)
        # Principal restaurado a partir do backup:
        self.assertEqual(set(json.loads(self.path.read_text())), {"1", "2"})
        # Bytes corrompidos preservados em quarentena, não apagados:
        quarantined = self.quarantine_files()
        self.assertEqual(len(quarantined), 1)
        self.assertEqual((self.dir / quarantined[0]).read_text(), "{json quebrado")
        # E o próximo save NÃO apaga os usuários recuperados (bug original):
        self.storage.upsert(make_user(3))
        self.assertEqual(set(self.storage.load()), {"1", "2", "3"})

    def test_empty_and_wrong_shape_files_are_corruption(self):
        self.storage.upsert(make_user(1, 500))
        for bad in ("", "[]", '"texto"', '{"1": 42}', "\xff\xfe binário"):
            self.path.write_bytes(bad.encode("utf-8", "ignore") if isinstance(bad, str) else bad)
            self.assertEqual(self.storage.load()["1"]["saldo"], 500, repr(bad))

    def test_missing_main_restores_from_backup(self):
        self.storage.upsert(make_user(1, 500))
        self.path.unlink()
        self.assertEqual(self.storage.load()["1"]["saldo"], 500)
        self.assertTrue(self.path.exists())

    def test_both_corrupt_quarantines_both_without_deleting(self):
        self.storage.upsert(make_user(1, 500))
        self.path.write_text("lixo-principal", encoding="utf-8")
        Path(str(self.path) + ".bak").write_text("lixo-backup", encoding="utf-8")
        self.assertEqual(self.storage.load(), {})
        contents = {(self.dir / n).read_text() for n in self.quarantine_files()}
        self.assertEqual(contents, {"lixo-principal", "lixo-backup"})


class TestAtomicWriteCrash(StorageTestBase):
    def test_crash_during_replace_keeps_previous_file_intact(self):
        self.storage.upsert(make_user(1, 500))
        before = self.path.read_bytes()
        real_replace = os.replace

        def crashing_replace(src, dst):
            raise OSError("crash simulado no meio da escrita")

        with mock.patch.object(storage_mod.os, "replace", crashing_replace):
            with self.assertRaises(OSError):
                self.storage.upsert(make_user(2, 999))
        # Arquivo anterior intacto, sem temporários vazados:
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.dir.glob("*.tmp-*")), [])
        self.assertEqual(set(self.storage.load()), {"1"})
        # E o storage volta a funcionar depois do "crash":
        self.storage.upsert(make_user(2, 999))
        self.assertEqual(set(self.storage.load()), {"1", "2"})
        self.assertIs(real_replace, os.replace)

    def test_no_partial_file_visible_during_write(self):
        # Durante a escrita, o arquivo principal continua sendo o JSON
        # antigo completo (o novo só aparece via rename atômico).
        self.storage.upsert(make_user(1, 500))
        seen = {}
        real_replace = os.replace

        def spy_replace(src, dst):
            if Path(dst) == self.path:
                seen["main_during"] = json.loads(self.path.read_text())
                seen["tmp_complete"] = json.loads(Path(src).read_text())
            return real_replace(src, dst)

        with mock.patch.object(storage_mod.os, "replace", spy_replace):
            self.storage.upsert(make_user(2, 300))
        self.assertEqual(set(seen["main_during"]), {"1"})
        self.assertEqual(set(seen["tmp_complete"]), {"1", "2"})


class TestTransactions(StorageTestBase):
    def test_upsert_many_single_save(self):
        attacker, target = make_user(1, 100), make_user(2, 100)
        self.storage.upsert_many([attacker, target])
        # Roubo: os dois saldos mudam num save só.
        attacker.saldo += 40
        target.saldo -= 40
        saves = []
        real_save = UserStorage._save_locked
        with mock.patch.object(UserStorage, "_save_locked",
                               lambda s, d, **kw: (saves.append(1), real_save(s, d, **kw))[1]):
            self.storage.upsert_many([attacker, target])
        self.assertEqual(len(saves), 1)
        self.assertEqual(self.storage.get(1).saldo, 140)
        self.assertEqual(self.storage.get(2).saldo, 60)

    def test_transact_users_robbery_is_atomic_and_abortable(self):
        self.storage.upsert_many([make_user(1, 100), make_user(2, 100)])

        def rob(users):
            users["1"].saldo += 40
            users["2"].saldo -= 40
            return "ok"

        self.assertEqual(self.storage.transact_users(rob), "ok")
        self.assertEqual((self.storage.get(1).saldo, self.storage.get(2).saldo), (140, 60))

        # Retornar False aborta: nenhum dos dois muda.
        def abort(users):
            users["1"].saldo = 0
            users["2"].saldo = 0
            return False

        self.assertFalse(self.storage.transact_users(abort))
        self.assertEqual((self.storage.get(1).saldo, self.storage.get(2).saldo), (140, 60))

        # Exceção aborta: nenhum dos dois muda.
        def boom(users):
            users["1"].saldo = 0
            raise ValueError("falha no meio do roubo")

        with self.assertRaises(ValueError):
            self.storage.transact_users(boom)
        self.assertEqual(self.storage.get(1).saldo, 140)

    def test_update_raw_and_transaction_context_manager(self):
        self.storage.upsert(make_user(1, 100))
        result = self.storage.update(lambda d: d["1"].update(saldo=250) or "feito")
        self.assertEqual(result, "feito")
        self.assertEqual(self.storage.get(1).saldo, 250)
        self.assertFalse(self.storage.transact(lambda d: False))

        with self.storage.transaction() as data:
            data["2"] = make_user(2, 50).to_dict()
        self.assertEqual(set(self.storage.load()), {"1", "2"})

        with self.assertRaises(RuntimeError):
            with self.storage.transaction() as data:
                data["3"] = make_user(3).to_dict()
                raise RuntimeError("abort")
        self.assertNotIn("3", self.storage.load())

    def test_nested_storage_calls_inside_transaction_are_rejected(self):
        self.storage.upsert(make_user(1))
        with self.assertRaises(RuntimeError):
            self.storage.transact_users(lambda users: self.storage.get(1))
        with self.assertRaises(RuntimeError):
            self.storage.update(lambda d: self.storage.upsert(make_user(2)))


class TestConcurrency(StorageTestBase):
    def test_concurrent_upserts_no_lost_updates(self):
        n_threads, per_thread = 8, 25
        errors = []

        def worker(tid):
            try:
                # Instância própria por thread, mesmo arquivo: o lock é
                # compartilhado por caminho, então nada se perde.
                store = UserStorage(str(self.path))
                for i in range(per_thread):
                    store.upsert(make_user(tid * 1000 + i + 1))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(t,)) for t in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertEqual(errors, [])
        self.assertEqual(len(self.storage.load()), n_threads * per_thread)

    def test_concurrent_increments_via_transaction_no_lost_updates(self):
        self.storage.upsert(make_user(1, 0))
        n_threads, per_thread = 8, 50

        def worker():
            store = UserStorage(str(self.path))
            for _ in range(per_thread):
                # Read-modify-write indivisível: sem a transação, threads
                # leriam o mesmo saldo e incrementos se perderiam.
                store.transact_users(lambda users: setattr(
                    users["1"], "saldo", users["1"].saldo + 1))

        threads = [threading.Thread(target=worker) for _ in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertEqual(self.storage.get(1).saldo, n_threads * per_thread)

    def test_concurrent_add_if_absent_exactly_one_wins(self):
        results, lock = [], threading.Lock()

        def worker():
            won = UserStorage(str(self.path)).add_if_absent(make_user(1))
            with lock:
                results.append(won)

        threads = [threading.Thread(target=worker) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertEqual(results.count(True), 1)
        self.assertEqual(results.count(False), 15)


if __name__ == "__main__":
    unittest.main()
