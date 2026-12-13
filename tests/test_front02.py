"""Frente 2 (regra nova) — ataques 5/dia, reset só à meia-noite BV."""
import unittest
from datetime import datetime, timedelta, timezone

from battle_royale.domain.user import User
from battle_royale.services.game_service import GameService

NOW = datetime(2026, 12, 13, 16, 0, tzinfo=timezone.utc)  # 12:00 BV


def make_user(roubos=0, last=None):
    return User(-1, 1, "Ana", None, "ana", saldo=100, escudo=1,
                roubos=roubos, last_roubo_reset=last)


class AtaquesPorDiaTest(unittest.TestCase):
    def setUp(self):
        self.game = GameService(clock=lambda: NOW)

    def test_sem_refill_intra_dia(self):
        u = make_user(roubos=0, last=(NOW - timedelta(hours=10)).isoformat())
        self.assertFalse(self.game.reset_roubos_if_needed(u, now=NOW))
        self.assertEqual(u.roubos, 0)  # nada de reset a cada 2h

    def test_teto_diario_corta_legado(self):
        u = make_user(roubos=9, last=NOW.isoformat())
        self.assertTrue(self.game.reset_roubos_if_needed(u, now=NOW))
        self.assertEqual(u.roubos, 5)

    def test_ancora_invalida_repara_sem_refill(self):
        for bad in ("lixo", "", None, 12345,
                    (NOW + timedelta(days=1)).isoformat()):
            u = make_user(roubos=2, last=bad)
            self.game.reset_roubos_if_needed(u, now=NOW)
            self.assertEqual(u.roubos, 2)
            self.assertEqual(u.last_roubo_reset, NOW.isoformat())

    def test_proximo_reset_meia_noite_bv(self):
        nxt = self.game.next_roubo_reset_at(make_user(), now=NOW)
        self.assertEqual(nxt, datetime(2026, 12, 14, 4, 0, tzinfo=timezone.utc))

    def test_status_e_regras(self):
        u = make_user(roubos=3, last=NOW.isoformat())
        text = self.game.format_status(u, now=NOW)
        self.assertIn("3/5", text)
        self.assertIn("meia-noite", text)
        self.assertIn("5 por dia", self.game.regras_message)
        self.assertIn("Reset de ataques comprável na loja (teto 2/dia)", self.game.regras_message)
        self.assertIn("5 por dia", self.game.welcome_message)


if __name__ == "__main__":
    unittest.main()
