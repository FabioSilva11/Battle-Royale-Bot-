#!/usr/bin/env python3
"""Balanceamento: EV de ataques + simulação de 30 dias (estratégias mistas).

Uso: PYTHONDONTWRITEBYTECODE=1 python3 -m tools.balance_simulation
Determinístico (seed fixa), só stdlib, sem rede.
"""
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from battle_royale.domain.user import User
from battle_royale.services.game_service import GameService
from battle_royale.services.roulette_service import PRIZES, SPIN_COST


def ev_attack(attacker_saldo, target_saldo, escudo, n=100_000, seed=1):
    game = GameService(rng=random.Random(seed))
    total = 0
    for _ in range(n):
        a = User(-1, 1, "A", None, "a", saldo=attacker_saldo, escudo=0, roubos=5)
        b = User(-1, 2, "B", None, "b", saldo=target_saldo, escudo=escudo, roubos=5)
        a, b, _ = game.attempt_robbery(a, b)
        total += a.saldo - attacker_saldo
    return total / n


def simulate_days(days=30, players=100, seed=7):
    """Estratégias: 40% atacantes, 30% poupadores (cofre), 30% roleta/loja."""
    rng = random.Random(seed)
    game = GameService(rng=rng)
    users = [User(-1, i + 1, f"P{i}", None, f"p{i}", saldo=100, escudo=1, roubos=5)
             for i in range(players)]
    treasury = minted = sunk = 0
    for u in users[:20]:
        u.saldo = 1000  # ricos: 10 compram reset todo dia, 10 não
    for _day in range(days):
        for u in users:  # reset diário
            u.roubos = 5
            if u.escudo == 0:
                u.escudo = 1
        # sorteio gratuito: 50/dia p/ 1 vencedor, financiado pelo tesouro
        winner = rng.choice(users)
        paid = min(50, treasury)
        treasury -= paid
        minted += 50 - paid
        winner.saldo += 50
        for i, u in enumerate(users):
            strategy = i % 10
            if i < 10 and u.saldo >= 100:  # compra reset de ataques (teto 2/dia)
                u.saldo -= 100
                treasury += 100
                u.roubos += 5
                strategy = 0  # e ataca com as chances repostas
            if strategy < 4:  # atacante: usa os 5 ataques
                for _ in range(5):
                    target = rng.choice(users)
                    if target is u or target.saldo <= 0 or u.saldo <= 0:
                        continue
                    game.attempt_robbery(u, target)
            elif strategy < 7:  # poupador: guarda 20% no cofre (taxa 10%)
                amount = u.saldo // 5
                if amount >= 10:
                    fee = -(-amount // 10)
                    u.saldo -= amount
                    u.cofre += amount - fee
                    treasury += fee
            else:  # roleta 1x + escudo se sem
                if u.saldo >= SPIN_COST:
                    u.saldo -= SPIN_COST
                    treasury += SPIN_COST
                    roll, acc, prize = rng.random(), 0.0, 0
                    for p in PRIZES:
                        acc += p.probability
                        if roll < acc:
                            prize = p.coins
                            break
                    paid = min(prize, treasury)
                    treasury -= paid
                    minted += prize - paid
                    u.saldo += prize
                if u.escudo == 0 and u.saldo >= 50:
                    u.saldo -= 50
                    u.escudo += 1
                    sunk += 50
            if u.saldo == 0:  # resgate diário
                u.saldo += 10
                minted += 10
    saldos = [u.saldo + u.cofre for u in users]
    return {
        "dias": days, "jogadores": players,
        "saldo_medio_final": round(statistics.mean(saldos), 1),
        "mediana": statistics.median(saldos),
        "zerados": sum(1 for s in saldos if s == 0),
        "tesouro": treasury, "cunhado_liquido": minted, "sumidouro_loja": sunk,
        "total_sistema": sum(saldos) + treasury,
        "inicial": players * 100 + 20 * 900,
        "rico_compra_reset_media": round(statistics.mean(
            u.saldo + u.cofre for u in users[:10]), 1),
        "rico_nao_compra_media": round(statistics.mean(
            u.saldo + u.cofre for u in users[10:20]), 1),
    }


def main():
    print("EV por ataque (100 mil ataques/cenário, seed fixa):")
    for label, a, b, esc in [
            ("sem escudo 100x100", 100, 100, 0),
            ("pobre 20 -> rico 200", 20, 200, 0),
            ("rico 200 -> pobre 20 (farmar novato)", 200, 20, 0),
            ("contra escudo 100x100", 100, 100, 1)]:
        print(f"  {label}: EV atacante {ev_attack(a, b, esc):+.2f} moedas")
    ev_prize = sum(p.coins * p.probability for p in PRIZES)
    print(f"Roleta: custo {SPIN_COST}, prêmio esperado {ev_prize:.1f}, "
          f"RTP {ev_prize / SPIN_COST:.0%}, EV líquido {ev_prize - SPIN_COST:+.1f}/giro")
    print("Simulação 30 dias:", simulate_days())


if __name__ == "__main__":
    main()
