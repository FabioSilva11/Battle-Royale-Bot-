"""Testes da Frente 12 — sorteio diário gratuito (unittest, stdlib).

Rodar: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front12 -v
Relógio e seed são injetados; nenhum teste chama rede/Telegram.
"""
import unittest
from datetime import datetime, timezone

from battle_royale.services.raffle_service import (DEFAULT_PRIZE, ENTRY_COST, MAX_PRIZE, DailyRaffle,
                    compute_winner)

GROUP = -100123


def at(iso_utc):
    return datetime.fromisoformat(iso_utc).replace(tzinfo=timezone.utc)


class Clock:
    def __init__(self, moment):
        self.moment = moment

    def __call__(self):
        return self.moment


def make(clock, seed="seed-teste", **kw):
    return DailyRaffle(clock=clock, seed_factory=lambda: seed, **kw)


class TestEntry(unittest.TestCase):
    def setUp(self):
        # 15:00 UTC = 12:00 em São Paulo (UTC-3), dia 2026-12-13
        self.clock = Clock(at("2026-12-13T15:00:00"))
        self.r = make(self.clock)

    def test_free_entry_registered(self):
        res = self.r.enter(GROUP, 11)
        self.assertTrue(res.ok)
        self.assertEqual(ENTRY_COST, 0)
        self.assertEqual(res.day, "2026-12-13")
        self.assertEqual(res.entry.entered_at, "2026-12-13T12:00:00-03:00")
        self.assertEqual(self.r.participants(GROUP), [11])

    def test_duplicate_entry_refused(self):
        self.assertTrue(self.r.enter(GROUP, 11).ok)
        dup = self.r.enter(GROUP, 11)
        self.assertFalse(dup.ok)
        self.assertEqual(dup.reason, "already_entered")
        self.assertEqual(self.r.participants(GROUP), [11])

    def test_same_player_other_group_and_next_day(self):
        self.r.enter(GROUP, 11)
        self.assertTrue(self.r.enter(-999, 11).ok)       # outro grupo
        self.clock.moment = at("2026-12-14T15:00:00")    # dia seguinte
        self.assertTrue(self.r.enter(GROUP, 11).ok)

    def test_day_boundary_sao_paulo_not_utc(self):
        # 02:30 UTC de 14/12 ainda é 23:30 de 13/12 em São Paulo.
        self.clock.moment = at("2026-12-14T02:30:00")
        self.assertEqual(self.r.enter(GROUP, 11).day, "2026-12-13")
        # 03:00 UTC vira o dia em São Paulo.
        self.clock.moment = at("2026-12-14T03:00:00")
        self.assertEqual(self.r.enter(GROUP, 11).day, "2026-12-14")

    def test_invalid_ids_and_naive_clock(self):
        self.assertEqual(self.r.enter(GROUP, 0).reason, "invalid_id")
        self.assertEqual(self.r.enter(0, 11).reason, "invalid_id")
        with self.assertRaises(ValueError):
            self.r.enter(GROUP, 11, now=datetime(2026, 12, 13, 12, 0))


class TestDraw(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(at("2026-12-13T15:00:00"))
        self.r = make(self.clock)
        for uid in (33, 11, 22):
            self.r.enter(GROUP, uid)

    def test_admin_draw_deterministic_and_verifiable(self):
        res = self.r.draw_by_admin(GROUP, 99, is_admin=True)
        self.assertTrue(res.ok)
        self.assertEqual(res.reason, "drawn")
        self.assertEqual(res.seed, "seed-teste")
        self.assertEqual(res.prize, DEFAULT_PRIZE)
        self.assertEqual(res.prize_to_credit, DEFAULT_PRIZE)
        self.assertIn(res.winner_id, (11, 22, 33))
        # Recalculo independente a partir da seed registrada:
        self.assertEqual(
            res.winner_id,
            compute_winner("seed-teste", GROUP, "2026-12-13", [33, 11, 22]))
        record = self.r.get(GROUP, "2026-12-13").to_dict()
        self.assertTrue(DailyRaffle.verify_draw(record))
        self.assertEqual(record["entry_cost"], 0)
        self.assertIn("emissão limitada", record["prize_source"])
        # Registro adulterado não verifica:
        record["winner_id"] = 11 if res.winner_id != 11 else 22
        self.assertFalse(DailyRaffle.verify_draw(record))

    def test_redraw_idempotent_no_double_credit(self):
        first = self.r.draw_by_admin(GROUP, 99, is_admin=True)
        again = self.r.draw_by_admin(GROUP, 99, is_admin=True)
        self.assertEqual(again.reason, "already_drawn")
        self.assertEqual(again.winner_id, first.winner_id)
        self.assertEqual(again.seed, first.seed)
        self.assertEqual(again.prize_to_credit, 0)

    def test_late_entry_after_draw_refused(self):
        self.r.draw_by_admin(GROUP, 99, is_admin=True)
        late = self.r.enter(GROUP, 44)
        self.assertFalse(late.ok)
        self.assertEqual(late.reason, "raffle_closed")
        self.assertNotIn(44, self.r.participants(GROUP))

    def test_non_admin_and_future_day_refused(self):
        res = self.r.draw_by_admin(GROUP, 11, is_admin=False)
        self.assertEqual((res.ok, res.reason), (False, "not_admin"))
        res = self.r.draw_by_admin(GROUP, 99, is_admin=True,
                                   day="2026-12-14")
        self.assertEqual((res.ok, res.reason), (False, "future_day"))
        # Nada foi sorteado: entradas continuam abertas.
        self.assertTrue(self.r.enter(GROUP, 44).ok)

    def test_no_participants_no_prize(self):
        r = make(self.clock)
        res = r.draw_by_admin(GROUP, 99, is_admin=True)
        self.assertEqual(res.reason, "no_participants")
        self.assertIsNone(res.winner_id)
        self.assertEqual((res.prize, res.prize_to_credit), (0, 0))
        self.assertTrue(DailyRaffle.verify_draw(
            r.get(GROUP, "2026-12-13").to_dict()))

    def test_rollover_draws_yesterday_only(self):
        self.clock.moment = at("2026-12-14T15:00:00")  # dia seguinte
        self.r.enter(GROUP, 55)                        # entra no dia novo
        results = self.r.close_expired()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].day, "2026-12-13")
        self.assertEqual(results[0].drawn_by, "rollover")
        self.assertEqual(results[0].prize_to_credit, DEFAULT_PRIZE)
        self.assertEqual(self.r.close_expired(), [])   # idempotente
        self.assertEqual(self.r.participants(GROUP), [55])  # hoje aberto

    def test_rollover_no_participants_no_prize(self):
        r = make(self.clock)
        r.enter(GROUP, 11)
        r.draw_by_admin(GROUP, 99, is_admin=True)      # fecha 13/12
        self.clock.moment = at("2026-12-15T15:00:00")
        self.assertEqual(r.close_expired(), [])        # nada pendente


class TestPrizeAndPersistence(unittest.TestCase):
    def test_prize_capped(self):
        for bad in (0, -1, MAX_PRIZE + 1, True, 10.5):
            with self.assertRaises(ValueError):
                DailyRaffle(prize=bad)
        DailyRaffle(prize=MAX_PRIZE)  # teto é aceito

    def test_roundtrip_preserves_draw_and_blocks_reentry(self):
        clock = Clock(at("2026-12-13T15:00:00"))
        r = make(clock)
        r.enter(GROUP, 11)
        r.enter(GROUP, 22)
        drawn = r.draw_by_admin(GROUP, 99, is_admin=True)
        restored = DailyRaffle.from_dict(r.to_dict(), clock=clock,
                                         seed_factory=lambda: "outra")
        record = restored.get(GROUP, "2026-12-13").to_dict()
        self.assertTrue(DailyRaffle.verify_draw(record))
        again = restored.draw_by_admin(GROUP, 99, is_admin=True)
        self.assertEqual(again.winner_id, drawn.winner_id)
        self.assertEqual(again.prize_to_credit, 0)
        self.assertEqual(restored.enter(GROUP, 33).reason, "raffle_closed")


if __name__ == "__main__":
    unittest.main()
