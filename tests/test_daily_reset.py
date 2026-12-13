"""Reset diário 00:00 America/Boa_Vista: idempotente, catch-up, sem perder compras."""
import random
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from battle_royale.data.state_store import JsonStateStore
from battle_royale.data.user_repository import UserStorage
from battle_royale.domain.user import User
from battle_royale.services.admin_service import AdminService
from battle_royale.services.daily_reset_service import DailyResetService
from battle_royale.services.game_service import GameService

BV = timezone(timedelta(hours=-4))  # America/Boa_Vista


def at(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=BV)


class DailyResetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.storage = UserStorage(str(base / "usuarios.json"))
        self.store = JsonStateStore(str(base / "daily_reset_state.json"))
        self.storage.upsert_many([
            User(-1, 1, "Ana", None, "ana", saldo=500, escudo=0, roubos=0),
            User(-1, 2, "Bob", None, "bob", saldo=300, escudo=3, roubos=9),  # comprou
        ])
        u = self.storage.get(1)
        u.recebimentos_hoje, u.recebimentos_valor_hoje = 2, 100
        u.roleta_giros_hoje, u.roleta_data = 3, "2026-12-12"
        u.raffle_last_date = "2026-12-12"
        u.inventario = {"amuleto": 2}
        u.cofre = 90
        self.storage.upsert(u)
        self.svc = DailyResetService(self.storage, state_store=self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def test_minuto_antes_e_depois_da_meia_noite(self):
        # 23:59 do dia 12: o reset devido é o do dia 12 (catch-up inicial).
        r = self.svc.apply_if_due(at(2026, 12, 12, 23, 59))
        self.assertTrue(r["applied"])
        self.assertEqual(r["date"], "2026-12-12")
        # De novo no mesmo dia: não reseta duas vezes.
        self.assertFalse(self.svc.apply_if_due(at(2026, 12, 12, 23, 59))["applied"])
        # 00:00 do dia 13: novo reset.
        r = self.svc.apply_if_due(at(2026, 12, 13, 0, 0))
        self.assertTrue(r["applied"])
        self.assertEqual(r["date"], "2026-12-13")

    def test_o_que_reseta_e_o_que_nao_reseta(self):
        self.svc.apply_if_due(at(2026, 12, 13, 0, 1))
        ana, bob = self.storage.get(1), self.storage.get(2)
        self.assertEqual(ana.escudo, 1)          # escudo gratuito reposto
        self.assertEqual(ana.roubos, 5)          # base garantida
        self.assertEqual((ana.recebimentos_hoje, ana.recebimentos_valor_hoje), (0, 0))
        self.assertEqual(ana.roleta_giros_hoje, 0)
        self.assertIsNone(ana.raffle_last_date)
        # Compras e patrimônio intactos:
        self.assertEqual((ana.saldo, ana.cofre, ana.inventario), (500, 90, {"amuleto": 2}))
        self.assertEqual((bob.escudo, bob.roubos, bob.saldo), (3, 5, 300))  # teto 5/dia

    def test_bot_desligado_catch_up_uma_vez_sem_acumular(self):
        self.svc.apply_if_due(at(2026, 12, 10, 1, 0))
        # Bot fora por 3 dias; ao voltar aplica uma única vez (data atual).
        r = self.svc.apply_if_due(at(2026, 12, 13, 15, 0))
        self.assertTrue(r["applied"])
        self.assertEqual(r["date"], "2026-12-13")
        self.assertFalse(self.svc.apply_if_due(at(2026, 12, 13, 16, 0))["applied"])
        # Reiniciar o serviço (bot) não reseta de novo: estado persistido.
        svc2 = DailyResetService(self.storage, state_store=self.store)
        self.assertFalse(svc2.apply_if_due(at(2026, 12, 13, 17, 0))["applied"])
        self.assertEqual(svc2.last_reset_date, "2026-12-13")

    def test_virada_de_mes_e_proximo_reset(self):
        r = self.svc.apply_if_due(at(2027, 1, 1, 0, 0))
        self.assertEqual(r["date"], "2027-01-01")
        nxt = self.svc.next_reset_at(at(2026, 12, 31, 23, 30))
        self.assertEqual((nxt.day, nxt.hour), (1, 0))
        self.assertIn("em 30min", self.svc.format_next_reset(at(2026, 12, 31, 23, 30)))

    def test_fuso_e_horario_configuravel_pelo_admin(self):
        # 03:30 UTC = 23:30 do dia anterior em Boa_Vista (UTC-4).
        moment = datetime(2026, 12, 13, 3, 30, tzinfo=timezone.utc)
        self.assertEqual(self.svc.due_date(moment).isoformat(), "2026-12-12")
        self.svc.set_schedule("06:00", "America/Sao_Paulo")
        svc2 = DailyResetService(self.storage, state_store=self.store)
        self.assertEqual(svc2.reset_time.hour, 6)
        self.assertEqual(svc2.timezone_name, "America/Sao_Paulo")
        with self.assertRaises(ValueError):
            self.svc.set_schedule("25:00")
        with self.assertRaises(ValueError):
            self.svc.set_schedule("00:00", "Fuso/Inexistente")


class RobberyNeverGuaranteedTest(unittest.TestCase):
    def _run(self, probability, n=2000, seed=7):
        game = GameService(rng=random.Random(seed),
                           robbery_success_probability=probability)
        wins = 0
        for _ in range(n):
            a = User(-1, 1, "A", None, "a", saldo=100, escudo=0, roubos=5)
            b = User(-1, 2, "B", None, "b", saldo=100, escudo=0, roubos=5)
            a, b, msg = game.attempt_robbery(a, b)
            self.assertEqual(a.saldo + b.saldo, 200)  # conservação
            self.assertGreaterEqual(min(a.saldo, b.saldo), 0)
            if "bem-sucedido" in msg:
                wins += 1
                self.assertGreater(a.saldo, 100)
            else:
                self.assertIn("falhou", msg)
                self.assertLess(a.saldo, 100)  # perda vai para o alvo
                self.assertGreater(b.saldo, 100)
        return wins / n

    def test_proporcoes_50_e_70_por_cento(self):
        self.assertAlmostEqual(self._run(0.5), 0.5, delta=0.04)
        self.assertAlmostEqual(self._run(0.7), 0.7, delta=0.04)

    def test_limites_nunca_0_nem_100(self):
        game = GameService()
        for bad in (0.0, 1.0, 0.05, 0.95):
            with self.assertRaises(ValueError):
                game.set_robbery_success_probability(bad)
        admin = AdminService(admin_ids={1})
        self.assertFalse(admin.set_robbery_success_percent(1, 100)[0])
        self.assertFalse(admin.set_robbery_success_percent(1, 0)[0])
        self.assertTrue(admin.set_robbery_success_percent(1, 70)[0])
        self.assertFalse(admin.set_robbery_success_percent(2, 70)[0])  # não-admin
        self.assertIn("70% de sucesso", GameService(
            robbery_success_probability=0.7).regras_message)
        self.assertIn("NUNCA é garantido", game.regras_message)

    def test_escudo_e_saldo_zero(self):
        game = GameService(rng=random.Random(3))
        a = User(-1, 1, "A", None, "a", saldo=100, escudo=0, roubos=5)
        b = User(-1, 2, "B", None, "b", saldo=100, escudo=1, roubos=5)
        a, b, msg = game.attempt_robbery(a, b)
        self.assertIn("escudo", msg)
        self.assertLess(a.saldo, 100)  # perde p/ o alvo mesmo com escudo
        self.assertEqual(b.escudo, 0)
        c = User(-1, 3, "C", None, "c", saldo=0, escudo=0, roubos=5)
        _, _, msg = game.attempt_robbery(a, c)
        self.assertIn("não tem saldo", msg)


if __name__ == "__main__":
    unittest.main()


class ShieldBreakTest(unittest.TestCase):
    def test_proporcao_20_80_semeada_e_mensagens(self):
        game = GameService(rng=random.Random(11))  # padrão oficial 20/80
        breaks = 0
        n = 2000
        for _ in range(n):
            a = User(-1, 1, "A", None, "a", saldo=100, escudo=0, roubos=5)
            b = User(-1, 2, "B", None, "b", saldo=100, escudo=2, roubos=5)
            a, b, msg = game.attempt_robbery(a, b)
            self.assertEqual(b.escudo, 1)  # consome 1 nos dois desfechos
            self.assertEqual(a.saldo + b.saldo, 200)
            if "QUEBROU" in msg:
                breaks += 1
                self.assertGreater(a.saldo, 100)
            else:
                self.assertIn("tentou quebrar", msg)
                self.assertIn("bloqueado", msg)
                self.assertLess(a.saldo, 100)  # perde p/ quem tem escudo
        self.assertAlmostEqual(breaks / n, 0.20, delta=0.035)

    def test_limites_e_admin(self):
        game = GameService()
        for bad in (0.0, 1.0, 0.01, 0.95):
            with self.assertRaises(ValueError):
                game.set_shield_break_probability(bad)
        admin = AdminService(admin_ids={1})
        self.assertEqual(admin.shield_break_percent, 20)
        self.assertTrue(admin.set_shield_break_percent(1, 30)[0])
        self.assertFalse(admin.set_shield_break_percent(1, 100)[0])
        self.assertFalse(admin.set_shield_break_percent(2, 30)[0])
        self.assertIn("20% de chance de QUEBRAR", game.regras_message)
