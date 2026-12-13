"""Frente 17 — invariantes da economia. unittest stdlib, seeds fixas.
Rodar: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front17 -v
"""
import unittest

from tools.simulation import (CURRENT, PROPOSED, Economy, Params, Player,
                        run_alt_farm, run_population, run_shield_collusion)


class TestInvariantes(unittest.TestCase):
    def test_conservacao_e_sem_negativo_populacao(self):
        # run_population ja chama check_invariants() a cada dia
        m = run_population(CURRENT, days=10, initial=60, inflow_per_day=3)
        self.assertEqual(m["supply"], m["faucets"] - m["sinks"])
        m = run_population(PROPOSED, days=10, initial=60, inflow_per_day=3)
        self.assertEqual(m["supply"], m["faucets"] - m["sinks"])
        self.assertLessEqual(m["pct_zero"], 5.0)

    def test_reprodutivel_mesma_seed(self):
        a = run_population(CURRENT, days=5, initial=40, inflow_per_day=2)
        b = run_population(CURRENT, days=5, initial=40, inflow_per_day=2)
        self.assertEqual(a, b)

    def test_roubo_zero_sum_e_nunca_negativo(self):
        eco = Economy(CURRENT, seed=1)
        for att_saldo, tgt_saldo in ((1, 1), (1, 1000), (1000, 1), (3, 7)):
            for _ in range(2000):
                att = Player(0, att_saldo, escudo=0)
                tgt = Player(1, tgt_saldo, escudo=1)
                eco.rob(att, tgt)
                self.assertGreaterEqual(att.saldo, 0)
                self.assertGreaterEqual(tgt.saldo, 0)
                self.assertEqual(att.saldo + tgt.saldo, att_saldo + tgt_saldo)

    def test_saldo_zero_travado(self):
        eco = Economy(CURRENT, seed=2)
        pobre, rico = Player(0, 0, escudo=0), Player(1, 500, escudo=0)
        self.assertEqual(eco.rob(pobre, rico), "blocked")  # game.py:110
        self.assertEqual((pobre.saldo, rico.saldo), (0, 500))

    def test_doacao_teto_2_recebimentos_sem_teto_valor_atual(self):
        eco = Economy(CURRENT, seed=3)
        main = eco.add_player(); main.age_days = 30
        for _ in range(3):
            alt = eco.add_player()
            eco.donate(alt, main, 100)
        self.assertEqual(main.saldo, 300)  # 2x100 entraram, 3a bloqueada

    def test_alt_farm_atual_200_por_dia_e_proposta_zero(self):
        self.assertEqual(run_alt_farm(CURRENT)["ganho_por_dia"], 200.0)
        self.assertEqual(run_alt_farm(PROPOSED)["ganho_por_dia"], 0.0)
        # taxa de 10% sozinha NAO resolve (180/dia); teto 100/dia corta p/ 100
        self.assertEqual(run_alt_farm(Params(donate_fee_bps=1000))
                         ["ganho_por_dia"], 180.0)
        self.assertEqual(run_alt_farm(Params(donate_receive_cap_day=100))
                         ["ganho_por_dia"], 100.0)

    def test_conluio_escudo_nao_lucra_a_50(self):
        r = run_shield_collusion(CURRENT, trials=5000)
        self.assertLess(r["liquido_medio"], 0)
        self.assertAlmostEqual(r["ganho_medio_por_escudo"], 25.25, delta=1.5)

    def test_escudo_teto_3_e_sumidouro(self):
        eco = Economy(CURRENT, seed=4)
        pl = eco.add_player(); pl.saldo = 1000; pl.escudo = 0
        eco.ledger.faucets += 900
        for _ in range(5):
            eco.buy_shield(pl)
        self.assertEqual(pl.escudo, 3)
        self.assertEqual(eco.ledger.sinks, 150)
        eco.check_invariants()

    def test_roleta_rtp_menor_que_1_e_conserva(self):
        eco = Economy(CURRENT, seed=5)
        self.assertLess(eco.roulette_ev(), CURRENT.roulette_cost)
        pl = eco.add_player()
        for _ in range(50):
            eco.spin(pl)
            self.assertGreaterEqual(pl.saldo, 0)
        eco.check_invariants()

    def test_proposta_taxa_queima_e_teto_recebido(self):
        eco = Economy(PROPOSED, seed=6)
        donor, tgt = eco.add_player(), eco.add_player()
        donor.age_days = tgt.age_days = 30
        donor.saldo = 500; eco.ledger.faucets += 400
        credited = eco.donate(donor, tgt, 500)   # teto recebido 100/dia
        self.assertEqual(credited, 90)           # 100 - 10% queimado
        self.assertEqual(eco.ledger.sinks, 10)
        eco.check_invariants()


if __name__ == "__main__":
    unittest.main()
