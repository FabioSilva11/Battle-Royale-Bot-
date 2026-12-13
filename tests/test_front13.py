"""Testes da Frente 13 — roleta até 3 giros/dia (stdlib unittest).

Rodar: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front13 -v
"""

import random
import unittest
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from fractions import Fraction

import battle_royale.services.roulette_service as roulette
from battle_royale.services.roulette_service import (
    MAX_SPINS_PER_DAY,
    PRIZES,
    SPIN_COST,
    Prize,
    RouletteService,
    RouletteState,
    expected_net,
    expected_prize,
    format_prize_table,
    prize_for_roll,
    return_to_player,
    simulate,
    validate_prize_table,
)


@dataclass
class FakeUser:
    user_id: int = 42
    saldo: int = 100


class QueueRng:
    """RNG injetável determinístico: devolve rolls enfileirados e conta usos."""

    def __init__(self, rolls):
        self.rolls = list(rolls)
        self.calls = 0

    def randrange(self, n):
        assert n == 100
        self.calls += 1
        return self.rolls.pop(0)


class FakeClock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


DAY1 = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def make(rolls, saldo=100, now=DAY1):
    rng, clock = QueueRng(rolls), FakeClock(now)
    svc = RouletteService(rng=rng, clock=clock)
    return svc, rng, clock, FakeUser(saldo=saldo), RouletteState(user_id=42)


class TestPrizeTable(unittest.TestCase):
    def test_probabilities_sum_exactly_100(self):
        self.assertEqual(sum(p.probability_percent for p in PRIZES), 100)
        validate_prize_table()  # não levanta
        with self.assertRaises(ValueError):
            validate_prize_table([Prize(0, 99)])
        with self.assertRaises(ValueError):
            validate_prize_table([Prize(0, 50), Prize(10, 51)])

    def test_expected_value_is_exact_sink(self):
        self.assertEqual(expected_prize(), Fraction(18))
        self.assertEqual(expected_net(), Fraction(-2))  # sumidouro, sem emissão líquida
        self.assertEqual(return_to_player(), Fraction(9, 10))
        self.assertLess(expected_prize(), SPIN_COST)
        # Teto diário finito: aposta máx. 60, prêmio máx. 600, EV líquido/dia -6.
        self.assertEqual(MAX_SPINS_PER_DAY * SPIN_COST, 60)
        self.assertEqual(MAX_SPINS_PER_DAY * max(p.coins for p in PRIZES), 600)
        self.assertEqual(MAX_SPINS_PER_DAY * expected_net(), Fraction(-6))

    def test_roll_boundaries(self):
        expected = {0: 0, 34: 0, 35: 10, 64: 10, 65: 20, 84: 20,
                    85: 50, 94: 50, 95: 100, 98: 100, 99: 200}
        for roll, coins in expected.items():
            self.assertEqual(prize_for_roll(roll).coins, coins, f"roll={roll}")
        # Cada prêmio ocupa exatamente probability_percent rolls em 0..99.
        for prize in PRIZES:
            occupied = sum(prize_for_roll(r).coins == prize.coins for r in range(100))
            self.assertEqual(occupied, prize.probability_percent)
        for bad in (-1, 100, 1.5, True):
            with self.assertRaises(ValueError):
                prize_for_roll(bad)

    def test_published_table_text(self):
        text = format_prize_table()
        for prize in PRIZES:
            self.assertIn(f"{prize.coins} moedas — {prize.probability_percent}%", text)
        self.assertIn("20 moedas por giro", text)
        self.assertIn("3 giros/dia", text)
        self.assertIn("90%", text)


class TestSpinRules(unittest.TestCase):
    def test_successful_spin_charges_pays_and_records(self):
        svc, rng, _, user, state = make([99])  # jackpot 200
        result = svc.spin(user, state)
        self.assertTrue(result.ok)
        self.assertEqual((result.cost_charged, result.prize_coins, result.net), (20, 200, 180))
        self.assertEqual(user.saldo, 280)
        self.assertEqual((result.spins_today, result.spins_remaining), (1, 2))
        self.assertEqual((state.total_spins, state.total_wagered, state.total_won), (1, 20, 200))
        self.assertEqual(len(state.history), 1)
        record = state.history[0]
        self.assertEqual(record["data"], "2026-12-13")
        self.assertEqual((record["custo"], record["premio"], record["liquido"]), (20, 200, 180))
        self.assertEqual((record["saldo_antes"], record["saldo_depois"], record["roll"]), (100, 280, 99))

    def test_losing_spin(self):
        svc, _, _, user, state = make([0])
        result = svc.spin(user, state)
        self.assertEqual((result.prize_coins, user.saldo, result.net), (0, 80, -20))

    def test_fourth_spin_refused_without_charge_or_rng(self):
        svc, rng, _, user, state = make([65, 65, 65, 99])  # 3x devolve custo
        for _ in range(3):
            self.assertTrue(svc.spin(user, state).ok)
        self.assertEqual(user.saldo, 100)
        fourth = svc.spin(user, state)
        self.assertFalse(fourth.ok)
        self.assertEqual(fourth.reason, "daily_limit")
        self.assertEqual((fourth.cost_charged, fourth.prize_coins, fourth.roll), (0, 0, None))
        self.assertEqual(user.saldo, 100)          # sem cobrança
        self.assertEqual(state.spins_today, 3)
        self.assertEqual(rng.calls, 3)             # RNG não consumido na recusa
        self.assertEqual(len(state.history), 3)    # recusa não vira registro de giro

    def test_insufficient_balance_no_spin_no_charge_no_count(self):
        svc, rng, _, user, state = make([99], saldo=SPIN_COST - 1)
        result = svc.spin(user, state)
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "insufficient_balance")
        self.assertEqual(user.saldo, SPIN_COST - 1)
        self.assertEqual((state.spins_today, state.total_spins, len(state.history)), (0, 0, 0))
        self.assertEqual(rng.calls, 0)
        # Saldo exatamente igual ao custo gira (e pode zerar se perder).
        svc2, _, _, user2, state2 = make([0], saldo=SPIN_COST)
        self.assertTrue(svc2.spin(user2, state2).ok)
        self.assertEqual(user2.saldo, 0)

    def test_day_rollover_resets_counter_keeps_totals(self):
        svc, _, clock, user, state = make([65, 65, 65, 85])
        for _ in range(3):
            svc.spin(user, state)
        self.assertFalse(svc.spin(user, state).ok)  # 4º no mesmo dia
        clock.now = DAY1 + timedelta(days=1)        # virada de dia (relógio injetável)
        result = svc.spin(user, state)
        self.assertTrue(result.ok)
        self.assertEqual((result.date, result.spins_today, result.prize_coins), ("2026-12-14", 1, 50))
        self.assertEqual(state.spins_date, "2026-12-14")
        self.assertEqual(state.total_spins, 4)      # totais/histórico preservados
        self.assertEqual(len(state.history), 4)
        self.assertEqual(svc.spins_remaining_today(state), 2)
        # Consulta em dia futuro não consome nem exige giro prévio.
        self.assertEqual(svc.spins_remaining_today(state, now=DAY1 + timedelta(days=5)), 3)

    def test_limit_is_per_player(self):
        svc, _, _, user, state = make([65, 65, 65, 65])
        for _ in range(3):
            svc.spin(user, state)
        other_user, other_state = FakeUser(user_id=7, saldo=100), RouletteState(user_id=7)
        self.assertTrue(svc.spin(other_user, other_state).ok)
        # Estado de outro jogador não pode ser usado p/ cobrar este usuário.
        with self.assertRaises(ValueError):
            svc.spin(user, other_state)

    def test_seeded_rng_and_clock_are_deterministic(self):
        def run():
            svc = RouletteService(rng=random.Random(13), clock=lambda: DAY1)
            user, state = FakeUser(saldo=1000), RouletteState(user_id=42)
            return [svc.spin(user, state).prize_coins for _ in range(3)], user.saldo

        self.assertEqual(run(), run())

    def test_broken_rng_charges_nothing(self):
        svc, _, _, user, state = make([100])  # roll fora de 0..99
        with self.assertRaises(ValueError):
            svc.spin(user, state)
        self.assertEqual((user.saldo, state.spins_today, len(state.history)), (100, 0, 0))

    def test_state_dict_roundtrip_for_persistence(self):
        svc, _, _, user, state = make([85])
        state.group_id = -100123
        svc.spin(user, state)
        restored = RouletteState.from_dict(state.to_dict())
        self.assertEqual(restored, state)
        data = state.to_dict()
        for key in ("roleta_data", "roleta_giros_hoje", "roleta_total_giros",
                    "roleta_total_apostado", "roleta_total_ganho", "roleta_historico"):
            self.assertIn(key, data)


class TestSimulation(unittest.TestCase):
    def test_seeded_simulation_matches_published_distribution(self):
        n = 100_000
        sim = simulate(n, seed=13)
        self.assertEqual(sim["n"], n)
        self.assertEqual(sum(sim["counts"].values()), n)
        for prize in PRIZES:
            observed = sim["frequencies"][prize.coins]
            expected = prize.probability_percent / 100
            # ~5 desvios-padrão p/ n=100k na pior faixa (p=0,35: sigma≈0,0015).
            self.assertAlmostEqual(observed, expected, delta=0.008,
                                   msg=f"prêmio {prize.coins}: {observed:.4f} vs {expected}")
        # Média observada perto do EV 18 (sigma da média ≈ 28,9/sqrt(100k) ≈ 0,09).
        self.assertAlmostEqual(sim["mean_prize"], 18.0, delta=0.5)
        self.assertLess(sim["mean_prize"], SPIN_COST)  # sumidouro confirmado na prática
        # Mesma seed -> mesmo resultado (reprodutível).
        self.assertEqual(simulate(1_000, seed=13), simulate(1_000, seed=13))


if __name__ == "__main__":
    unittest.main()
