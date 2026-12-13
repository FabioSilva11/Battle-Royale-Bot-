"""Frente 4 — roubo COM escudo.

Regra (README): alvo com escudo bloqueia o roubo, consome 1 escudo e o
atacante perde moedas para o alvo. Perda entre 15% e 100% do saldo
do atacante (pode zerar, nunca negativar). Moedas conservadas, 1 chance consumida,
escudo nunca negativo nem acima do máximo após o consumo.
"""
import random
import unittest
from datetime import datetime, timezone

from battle_royale.core.config import MAX_SHIELDS
from battle_royale.services.game_service import GameService
from battle_royale.domain.user import User


def make_user(user_id, saldo, escudo, roubos=5):
    # last_roubo_reset recente: impede o reset de chances de mascarar
    # a contagem de chances consumidas pela tentativa.
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    return User(
        group_id=1,
        user_id=user_id,
        nome=None,
        sobrenome=None,
        user_name=f"user{user_id}",
        saldo=saldo,
        roubos=roubos,
        escudo=escudo,
        last_roubo_reset=now,
    )


class FixedRng:
    """RNG determinístico: devolve o limite pedido e registra as chamadas."""

    def __init__(self, pick):
        self.pick = pick  # "lower" ou "upper"
        self.calls = []

    def random(self):
        return 0.99  # desfecho bloqueado (80%): não quebra o escudo

    def randint(self, lower, upper):
        self.calls.append((lower, upper))
        return lower if self.pick == "lower" else upper


class _BlockedRandom(random.Random):
    def random(self):
        return 0.99


class ShieldRobberyTest(unittest.TestCase):
    def attempt(self, attacker, target, rng):
        total_before = attacker.saldo + target.saldo
        roubos_before = attacker.roubos
        _, _, msg = GameService(rng=rng).attempt_robbery(attacker, target)
        # Conservação de moedas e exatamente 1 chance consumida.
        self.assertEqual(attacker.saldo + target.saldo, total_before)
        self.assertEqual(attacker.roubos, roubos_before - 1)
        self.assertGreaterEqual(attacker.saldo, 0)
        self.assertGreaterEqual(target.escudo, 0)
        return msg

    def test_max_shield_upper_loss_bound(self):
        rng = FixedRng("upper")
        attacker = make_user(1, saldo=100, escudo=0)
        target = make_user(2, saldo=50, escudo=MAX_SHIELDS)
        msg = self.attempt(attacker, target, rng)
        self.assertEqual(rng.calls, [(15, 100)])  # 15%-100% do saldo
        self.assertEqual((attacker.saldo, target.saldo), (0, 150))
        self.assertEqual(target.escudo, MAX_SHIELDS - 1)
        self.assertIn("bloqueado", msg)
        self.assertIn("tentou quebrar", msg)
        self.assertIn("consumiu 1 escudo", msg)
        self.assertIn("perdeu 100 moedas", msg)

    def test_lower_loss_bound(self):
        rng = FixedRng("lower")
        attacker = make_user(1, saldo=100, escudo=0)
        target = make_user(2, saldo=50, escudo=1)
        msg = self.attempt(attacker, target, rng)
        self.assertEqual(rng.calls, [(15, 100)])
        self.assertEqual((attacker.saldo, target.saldo), (85, 65))
        self.assertEqual(target.escudo, 0)  # nunca negativo
        self.assertIn("perdeu 15 moedas", msg)

    def test_attacker_balance_one_loses_the_minimum(self):
        rng = FixedRng("upper")
        attacker = make_user(1, saldo=1, escudo=0, roubos=1)
        target = make_user(2, saldo=50, escudo=1)
        msg = self.attempt(attacker, target, rng)
        self.assertEqual(rng.calls, [(1, 1)])  # mínimo de 1, sem negativar
        self.assertEqual((attacker.saldo, target.saldo), (0, 51))
        self.assertEqual(attacker.roubos, 0)
        self.assertIn("perdeu 1 moeda ", msg)

    def test_small_balances_can_lose_everything(self):
        for saldo in (2, 3):
            with self.subTest(saldo=saldo):
                rng = FixedRng("upper")
                attacker = make_user(1, saldo=saldo, escudo=0)
                target = make_user(2, saldo=50, escudo=2)
                self.attempt(attacker, target, rng)
                self.assertEqual(rng.calls, [(1, saldo)])  # 15%-100%
                self.assertEqual(attacker.saldo, 0)  # perdeu tudo, sem negativar
                self.assertEqual(target.escudo, 1)

    def test_shield_above_max_is_normalized_before_consuming(self):
        attacker = make_user(1, saldo=100, escudo=0)
        target = make_user(2, saldo=50, escudo=MAX_SHIELDS + 96)
        self.attempt(attacker, target, FixedRng("lower"))
        self.assertEqual(target.escudo, MAX_SHIELDS - 1)

    def test_repeated_attempts_consume_one_shield_and_chance_each(self):
        # Atacantes diferentes: a mesma pessoa não rouba o mesmo alvo
        # 2x no mesmo dia (regra anti-repetição).
        target = make_user(2, saldo=50, escudo=MAX_SHIELDS)
        game = GameService(rng=_BlockedRandom(7))
        for i, expected_shield in enumerate(range(MAX_SHIELDS - 1, -1, -1)):
            attacker = make_user(10 + i, saldo=1000, escudo=0)
            total_before = attacker.saldo + target.saldo
            roubos_before = attacker.roubos
            game.attempt_robbery(attacker, target)
            self.assertEqual(target.escudo, expected_shield)
            self.assertEqual(attacker.roubos, roubos_before - 1)
            self.assertEqual(attacker.saldo + target.saldo, total_before)

    def test_seeded_sweep_invariants_and_determinism(self):
        for seed in range(50):
            for saldo in (1, 2, 3, 7, 100, 101):
                results = []
                for _ in range(2):  # mesma seed -> mesmo resultado
                    attacker = make_user(1, saldo=saldo, escudo=0)
                    target = make_user(2, saldo=40, escudo=1)
                    msg = self.attempt(attacker, target, _BlockedRandom(seed))
                    loss = saldo - attacker.saldo
                    self.assertGreaterEqual(loss, 1)
                    self.assertLessEqual(loss, saldo)
                    self.assertEqual(target.saldo, 40 + loss)
                    self.assertEqual(target.escudo, 0)
                    results.append((loss, msg))
                self.assertEqual(results[0], results[1])

    def test_default_rng_still_works(self):
        attacker = make_user(1, saldo=100, escudo=0)
        target = make_user(2, saldo=50, escudo=1)
        total_before = attacker.saldo + target.saldo
        GameService().attempt_robbery(attacker, target)
        self.assertEqual(attacker.saldo + target.saldo, total_before)
        self.assertEqual(target.escudo, 0)
        self.assertEqual(attacker.roubos, 4)


if __name__ == "__main__":
    unittest.main()
