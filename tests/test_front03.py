"""Frente 3 — roubo SEM escudo: RNG injetável, validações, limites.

Rodar (neste diretório):
    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front03 -v
"""
import random
import unittest
from datetime import datetime, timedelta, timezone

from battle_royale.services.game_service import GameService, ROBBERY_SUCCESS_PROBABILITY, robbery_transfer_cap, robbery_transfer_range
from battle_royale.domain.user import User


def make_user(user_id, saldo=100, roubos=5, escudo=0, reset_age_minutes=0):
    # reset_roubos_if_needed usa datetime naive (utcnow); espelhar isso.
    last = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        minutes=reset_age_minutes
    )
    return User(
        group_id=None,
        user_id=user_id,
        nome=f"U{user_id}",
        sobrenome=None,
        user_name=f"user{user_id}",
        saldo=saldo,
        roubos=roubos,
        escudo=escudo,
        last_roubo_reset=last.isoformat(),
    )


class StubRng:
    """RNG determinístico: random() fixo, randint devolve `amount`."""

    def __init__(self, random_value, amount=1):
        self.random_value = random_value
        self.amount = amount
        self.calls = []

    def random(self):
        self.calls.append(("random",))
        return self.random_value

    def randint(self, a, b):
        self.calls.append(("randint", a, b))
        return self.amount


class ExplodingRng:
    def random(self):
        raise RuntimeError("rng falhou")

    def randint(self, a, b):  # pragma: no cover - não deve ser chamado
        raise AssertionError("randint não deveria ser chamado")


class TestTransferCap(unittest.TestCase):
    def test_cap_table(self):
        # Roubo/perda de 15% a 100% do saldo de quem perde: teto = saldo.
        casos = {0: 0, -5: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5,
                 99: 99, 100: 100, 101: 101, 1000: 1000}
        for saldo, esperado in casos.items():
            with self.subTest(saldo=saldo):
                self.assertEqual(robbery_transfer_cap(saldo), esperado)

    def test_probability_is_half(self):
        self.assertEqual(ROBBERY_SUCCESS_PROBABILITY, 0.5)


class TestUnshieldedOutcomes(unittest.TestCase):
    def test_success_transfers_15_to_100_percent_of_target(self):
        rng = StubRng(0.49, amount=40)
        attacker, target = make_user(1, saldo=100), make_user(2, saldo=80)
        _, _, msg = GameService(rng=rng).attempt_robbery(attacker, target)
        self.assertIn("bem-sucedido", msg)
        self.assertIn("40", msg)
        self.assertEqual((attacker.saldo, target.saldo), (140, 40))
        self.assertEqual(attacker.roubos, 4)  # exatamente 1 chance
        self.assertEqual(rng.calls, [("random",), ("randint", 12, 80)])  # 15%-100% de 80

    def test_probability_boundary_half_is_failure(self):
        # random() == 0.5 não é < 0.5 -> falha; atacante perde 15%-100%.
        rng = StubRng(0.5, amount=45)
        attacker, target = make_user(1, saldo=90), make_user(2, saldo=10)
        _, _, msg = GameService(rng=rng).attempt_robbery(attacker, target)
        self.assertIn("falhou", msg)
        self.assertEqual((attacker.saldo, target.saldo), (45, 55))
        self.assertEqual(attacker.roubos, 4)
        self.assertEqual(rng.calls, [("random",), ("randint", 14, 90)])  # 15%-100% de 90

    def test_minimum_transfer_is_15_percent(self):
        rng = StubRng(0.0, amount=1)  # abaixo do piso: clamp p/ 15% de 100
        attacker, target = make_user(1, saldo=100), make_user(2, saldo=100)
        GameService(rng=rng).attempt_robbery(attacker, target)
        self.assertEqual((attacker.saldo, target.saldo), (115, 85))

    def test_target_balance_one_success_takes_the_one_coin(self):
        # Borda saldo=1: faixa [1, 1], zera mas nunca negativa.
        attacker, target = make_user(1, saldo=50), make_user(2, saldo=1)
        GameService(rng=StubRng(0.1, amount=1)).attempt_robbery(attacker, target)
        self.assertEqual((attacker.saldo, target.saldo), (51, 0))
        self.assertEqual(attacker.roubos, 4)

    def test_attacker_balance_one_failure_loses_the_one_coin(self):
        attacker, target = make_user(1, saldo=1), make_user(2, saldo=50)
        GameService(rng=StubRng(0.9, amount=1)).attempt_robbery(attacker, target)
        self.assertEqual((attacker.saldo, target.saldo), (0, 51))
        self.assertEqual(attacker.roubos, 4)

    def test_both_balance_one(self):
        for value, esperado in [(0.1, (2, 0)), (0.9, (0, 2))]:
            with self.subTest(random=value):
                attacker, target = make_user(1, saldo=1), make_user(2, saldo=1)
                GameService(rng=StubRng(value, 1)).attempt_robbery(attacker, target)
                self.assertEqual((attacker.saldo, target.saldo), esperado)

    def test_out_of_contract_rng_is_clamped(self):
        for amount, esperado in [(9999, (200, 0)), (0, (115, 85)), (-5, (115, 85))]:
            with self.subTest(amount=amount):
                attacker, target = make_user(1, saldo=100), make_user(2, saldo=100)
                GameService(rng=StubRng(0.1, amount)).attempt_robbery(attacker, target)
                self.assertEqual((attacker.saldo, target.saldo), esperado)

    def test_rng_exception_leaves_state_intact(self):
        attacker, target = make_user(1, saldo=100), make_user(2, saldo=100)
        with self.assertRaises(RuntimeError):
            GameService(rng=ExplodingRng()).attempt_robbery(attacker, target)
        self.assertEqual((attacker.saldo, target.saldo, attacker.roubos), (100, 100, 5))

    def test_per_call_rng_overrides_constructor(self):
        service = GameService(rng=StubRng(0.9, amount=10))  # falharia
        attacker, target = make_user(1, saldo=100), make_user(2, saldo=100)
        _, _, msg = service.attempt_robbery(
            attacker, target, rng=StubRng(0.1, amount=10)
        )
        self.assertIn("bem-sucedido", msg)
        self.assertEqual((attacker.saldo, target.saldo), (115, 85))  # piso de 15%


class TestInvalidAttemptsConsumeNothing(unittest.TestCase):
    def assert_invalid(self, attacker, target, trecho):
        rng = StubRng(0.1, amount=1)
        antes = (attacker.saldo, attacker.roubos, target.saldo, target.escudo)
        _, _, msg = GameService(rng=rng).attempt_robbery(attacker, target)
        self.assertIn(trecho, msg)
        self.assertEqual(
            (attacker.saldo, attacker.roubos, target.saldo, target.escudo), antes
        )
        self.assertEqual(rng.calls, [])  # RNG nem é chamado

    def test_self_robbery(self):
        user = make_user(1, saldo=100)
        self.assert_invalid(user, user, "si mesmo")
        # Mesmo user_id em objetos distintos também é auto-roubo.
        self.assert_invalid(make_user(1), make_user(1), "si mesmo")

    def test_attacker_without_balance(self):
        for saldo in (0, -10):
            with self.subTest(saldo=saldo):
                self.assert_invalid(
                    make_user(1, saldo=saldo), make_user(2), "precisa ter saldo"
                )

    def test_target_without_balance_keeps_attacker_chance(self):
        # Bug original: alvo com saldo 0 consumia 1 chance do atacante.
        for saldo in (0, -10):
            with self.subTest(saldo=saldo):
                self.assert_invalid(
                    make_user(1), make_user(2, saldo=saldo), "não tem saldo"
                )

    def test_target_without_balance_does_not_consume_shield(self):
        # Validação precede o ramo do escudo (frente 4): nada é consumido.
        self.assert_invalid(
            make_user(1), make_user(2, saldo=0, escudo=2), "não tem saldo"
        )

    def test_no_chances_left(self):
        for roubos in (0, -1):
            with self.subTest(roubos=roubos):
                self.assert_invalid(
                    make_user(1, roubos=roubos), make_user(2), "não tem mais chances"
                )

    def test_invalid_attempt_does_not_trigger_time_reset(self):
        attacker = make_user(1, roubos=0, reset_age_minutes=10_000)
        target = make_user(1)  # auto-roubo
        antes = attacker.last_roubo_reset
        GameService(rng=StubRng(0.1)).attempt_robbery(attacker, target)
        self.assertEqual((attacker.roubos, attacker.last_roubo_reset), (0, antes))


class TestInvariantsSeededSweep(unittest.TestCase):
    def test_conservation_bounds_and_single_chance(self):
        saldos = [1, 2, 3, 4, 5, 7, 10, 99, 100, 101, 1000]
        outcomes = set()
        for saldo_a in saldos:
            for saldo_t in saldos:
                for seed in range(20):
                    attacker = make_user(1, saldo=saldo_a)
                    target = make_user(2, saldo=saldo_t)
                    service = GameService(rng=random.Random(seed))
                    _, _, msg = service.attempt_robbery(attacker, target)
                    with self.subTest(a=saldo_a, t=saldo_t, seed=seed):
                        # Conservação: soma constante, ninguém negativo.
                        self.assertEqual(attacker.saldo + target.saldo,
                                         saldo_a + saldo_t)
                        self.assertGreaterEqual(attacker.saldo, 0)
                        self.assertGreaterEqual(target.saldo, 0)
                        self.assertEqual(attacker.roubos, 4)
                        if "bem-sucedido" in msg:
                            outcomes.add("sucesso")
                            ganho = attacker.saldo - saldo_a
                            lo, hi = robbery_transfer_range(saldo_t)
                            self.assertTrue(lo <= ganho <= hi)
                            self.assertEqual(saldo_t - target.saldo, ganho)
                        else:
                            outcomes.add("falha")
                            perda = saldo_a - attacker.saldo
                            lo, hi = robbery_transfer_range(saldo_a)
                            self.assertTrue(lo <= perda <= hi)
                            self.assertEqual(target.saldo - saldo_t, perda)
        self.assertEqual(outcomes, {"sucesso", "falha"})

    def test_seeded_rng_is_reproducible(self):
        def run():
            service = GameService(rng=random.Random(42))
            results = []
            for _ in range(20):
                attacker, target = make_user(1), make_user(2)
                _, _, msg = service.attempt_robbery(attacker, target)
                results.append((attacker.saldo, target.saldo, msg))
            return results

        self.assertEqual(run(), run())

    def test_global_random_state_untouched(self):
        random.seed(123)
        estado = random.getstate()
        # Com RNG injetado e também com o padrão (instância própria).
        for service in (GameService(rng=random.Random(1)), GameService()):
            for _ in range(10):
                service.attempt_robbery(make_user(1), make_user(2))
        self.assertEqual(random.getstate(), estado)

    def test_success_rate_near_half_seeded(self):
        service = GameService(rng=random.Random(7))
        sucessos = 0
        total = 2000
        for _ in range(total):
            attacker, target = make_user(1), make_user(2)
            _, _, msg = service.attempt_robbery(attacker, target)
            sucessos += "bem-sucedido" in msg
        self.assertTrue(900 <= sucessos <= 1100, sucessos)


if __name__ == "__main__":
    unittest.main()
