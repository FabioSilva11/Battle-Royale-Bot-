"""Anti-repetição + vingança (contra-ataque), regras do Fabio.

- A mesma pessoa não rouba a mesma pessoa 2x no mesmo dia.
- Quem foi atacado (tenha o ataque dado certo ou não) ganha 1
  contra-ataque contra o atacante, válido até a meia-noite, sem gastar
  os 5 ataques diários e podendo ser tentado mesmo com saldo zerado.
- Vingança não gera nova vingança (sem pingue-pongue).
"""
import unittest
from datetime import datetime, timedelta, timezone

from battle_royale.domain.user import User
from battle_royale.services.game_service import GameService


def make_user(user_id, saldo=100, escudo=0, roubos=5):
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    return User(group_id=1, user_id=user_id, nome=None, sobrenome=None,
                user_name=f"user{user_id}", saldo=saldo, escudo=escudo,
                roubos=roubos, last_roubo_reset=now)


class StubRng:
    def __init__(self, random_value, amount=50):
        self.random_value = random_value
        self.amount = amount

    def random(self):
        return self.random_value

    def randint(self, a, b):
        return max(a, min(b, self.amount))


class TestAntiRepeticaoEVinganca(unittest.TestCase):
    def test_nao_rouba_mesma_pessoa_duas_vezes_no_dia(self):
        game = GameService(rng=StubRng(0.1))
        attacker, target = make_user(1), make_user(2)
        game.attempt_robbery(attacker, target)
        roubos = attacker.roubos
        _, _, msg = game.attempt_robbery(attacker, target)
        self.assertIn("já roubou essa pessoa hoje", msg)
        self.assertEqual(attacker.roubos, roubos)  # tentativa barrada não gasta chance
        # Outra pessoa pode atacar o mesmo alvo no mesmo dia.
        outro = make_user(3)
        _, _, msg = game.attempt_robbery(outro, target)
        self.assertNotIn("já roubou essa pessoa hoje", msg)

    def test_vitima_ganha_vinganca_e_contra_ataca_sem_gastar_ataques(self):
        game = GameService(rng=StubRng(0.1))  # ataque dá certo
        attacker, target = make_user(1), make_user(2)
        game.attempt_robbery(attacker, target)
        self.assertIn(1, target.vingancas_disponiveis)
        roubos_antes = target.roubos
        _, _, msg = game.attempt_robbery(target, attacker, revenge=True)
        self.assertIn("bem-sucedido", msg)
        self.assertEqual(target.roubos, roubos_antes)  # não gastou os 5 ataques
        self.assertNotIn(1, target.vingancas_disponiveis)  # consumiu
        # Sem pingue-pongue: o atacante original não ganha vingança da vingança.
        self.assertNotIn(2, attacker.vingancas_disponiveis)
        # E não dá para vingar de novo.
        _, _, msg = game.attempt_robbery(target, attacker, revenge=True)
        self.assertIn("não tem vingança", msg)

    def test_vinganca_mesmo_com_saldo_zerado(self):
        game = GameService(rng=StubRng(0.1, amount=9999))  # rouba 100% e zera
        attacker, target = make_user(1), make_user(2)
        game.attempt_robbery(attacker, target)
        self.assertEqual(target.saldo, 0)
        _, _, msg = game.attempt_robbery(target, attacker, revenge=True)
        self.assertIn("bem-sucedido", msg)
        self.assertGreater(target.saldo, 0)

    def test_vinganca_de_ontem_expirou(self):
        game = GameService(rng=StubRng(0.1))
        attacker, target = make_user(1), make_user(2)
        ontem = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
        target.vingancas_data = ontem
        target.vingancas_disponiveis = [1]
        _, _, msg = game.attempt_robbery(target, attacker, revenge=True)
        self.assertIn("não tem vingança", msg)

    def test_ataque_bloqueado_por_escudo_tambem_da_vinganca(self):
        game = GameService(rng=StubRng(0.99))  # bloqueado pelo escudo
        attacker, target = make_user(1), make_user(2, escudo=1)
        game.attempt_robbery(attacker, target)
        self.assertIn(1, target.vingancas_disponiveis)


if __name__ == "__main__":
    unittest.main()
