#!/usr/bin/env python3
"""Frente 17 — simulacao da economia do Battle Royale Bot (moeda virtual).

Regras atuais copiadas (sem importar o bot) de:
  config.py: BASE_ROUBOS=5, reset 120min, MAX_SHIELDS=3, SHIELD_PRICE=50
  bot_handlers.py:49-51 boas-vindas saldo=100, escudo=1, roubos=5 (so se novo)
  game.py:76-98 doar: alvo <=2 recebimentos/dia, sem teto de valor, sem taxa
  game.py:100-153 roubar: atacante saldo>0; alvo saldo<=0 consome chance;
    escudo consome 1 e atacante perde randint(1, max(1, saldo//2)) p/ o alvo;
    sem escudo 50/50, ganho/perda randint(1, max(1, saldo_do_lado//2))
  shop.py:12-31 escudo 50, max 3 (unico sumidouro no codigo)
NAO existe roleta/sorteio/taxa nesta copia: sao parametros hipoteticos
(Params.roulette_*, raffle_*) para as frentes 10/12/13 adotarem com RTP<1.

Uso: PYTHONDONTWRITEBYTECODE=1 python3 simulation.py [--quick]
Deterministico: seeds fixas. Somente stdlib. Nenhuma chamada real.
"""
import argparse
import json
import random
import statistics
from dataclasses import dataclass, field

# ---------------------------------------------------------------- parametros
@dataclass
class Params:
    welcome: int = 100
    welcome_shield: int = 1
    shield_price: int = 50
    max_shields: int = 3
    robos_per_window: int = 5      # a cada 2h, nao acumula
    windows_per_day: int = 4       # hipotese: jogador ativo ~8h/dia
    donate_receipts_per_day: int = 2
    donate_fee_bps: int = 0        # atual: 0. Proposto: 1000 (10% queimado)
    donate_receive_cap_day: int = 0  # atual: 0=sem teto de valor. Prop.: 100
    welcome_lock_days: int = 0     # atual: 0. Prop.: 7 (boas-vindas nao doavel)
    rescue_amount: int = 0         # atual: 0. Prop.: 25/dia se saldo<25
    rescue_threshold: int = 25
    robbery_cap: int = 0           # atual: 0=sem teto. Prop.: 100 por roubo
    # hipoteticos (frentes 10/12/13): roleta e sorteio
    roulette_cost: int = 20
    roulette_prizes: tuple = ((0.50, 0), (0.30, 10), (0.15, 30),
                              (0.04, 100), (0.01, 300))  # EV=14 -> RTP 70%
    raffle_ticket: int = 10
    raffle_pool_bps: int = 9000    # 90% dos bilhetes viram premio, 10% queima


CURRENT = Params()
# lock "permanente": boas-vindas nunca doaveis (so saldo acima de 100);
# na implementacao real exige campo de saldo bloqueado separado.
# resgate 10 so com saldo==0: 25/dia p/ saldo<25 inflacionou (ver ECONOMIA).
PROPOSED = Params(donate_fee_bps=1000, donate_receive_cap_day=100,
                  welcome_lock_days=36500, rescue_amount=10,
                  rescue_threshold=1, robbery_cap=100)


@dataclass
class Player:
    pid: int
    saldo: int
    escudo: int = 1
    age_days: int = 0
    receipts_today: int = 0
    received_today: int = 0
    strategy: str = "random"       # random | richest | passive
    trapped_days: int = 0


@dataclass
class Ledger:
    faucets: int = 0               # boas-vindas + resgate + premios liquidos
    sinks: int = 0                 # escudos + taxas queimadas + giro liquido
    transfers: int = 0             # roubo/doacao (zero-sum, exceto taxa)
    robberies: int = 0
    shield_buys: int = 0
    donations: int = 0
    rescue_claims: int = 0


class Economy:
    def __init__(self, params: Params, seed: int):
        self.p, self.rng = params, random.Random(seed)
        self.players: list[Player] = []
        self.ledger = Ledger()
        self._next = 0

    # -- fontes / sumidouros -------------------------------------------------
    def add_player(self, strategy="random") -> Player:
        pl = Player(self._next, self.p.welcome, self.p.welcome_shield,
                    strategy=strategy)
        self._next += 1
        self.players.append(pl)
        self.ledger.faucets += self.p.welcome
        return pl

    def buy_shield(self, pl: Player) -> bool:
        if pl.escudo >= self.p.max_shields or pl.saldo < self.p.shield_price:
            return False
        pl.saldo -= self.p.shield_price
        pl.escudo += 1
        self.ledger.sinks += self.p.shield_price
        self.ledger.shield_buys += 1
        return True

    # -- transferencias ------------------------------------------------------
    def _cap(self, amount: int) -> int:
        return min(amount, self.p.robbery_cap) if self.p.robbery_cap else amount

    def rob(self, att: Player, tgt: Player) -> str:
        """Replica game.py:100-153. Retorna desfecho."""
        if att is tgt or att.saldo <= 0:
            return "blocked"               # saldo 0 = nao pode roubar
        if tgt.saldo <= 0:
            return "empty"                 # consome a chance, nada muda
        self.ledger.robberies += 1
        if tgt.escudo > 0:
            tgt.escudo -= 1
            loss = self._cap(min(att.saldo, self.rng.randint(
                1, max(1, att.saldo // 2))))
            att.saldo -= loss; tgt.saldo += loss
            self.ledger.transfers += loss
            return "shielded"
        if self.rng.random() < 0.5:
            amt = self._cap(min(tgt.saldo, self.rng.randint(
                1, max(1, tgt.saldo // 2))))
            tgt.saldo -= amt; att.saldo += amt
            self.ledger.transfers += amt
            return "win"
        loss = self._cap(min(att.saldo, self.rng.randint(
            1, max(1, att.saldo // 2))))
        att.saldo -= loss; tgt.saldo += loss
        self.ledger.transfers += loss
        return "lose"

    def donatable(self, donor: Player) -> int:
        locked = self.p.welcome if donor.age_days < self.p.welcome_lock_days else 0
        return max(0, donor.saldo - locked)

    def donate(self, donor: Player, tgt: Player, amount: int) -> int:
        """Replica game.py:76-98 + parametros propostos. Retorna creditado."""
        amount = min(amount, self.donatable(donor))
        if amount <= 0 or donor is tgt:
            return 0
        if tgt.receipts_today >= self.p.donate_receipts_per_day:
            return 0
        if self.p.donate_receive_cap_day:
            amount = min(amount, self.p.donate_receive_cap_day
                         - tgt.received_today)
            if amount <= 0:
                return 0
        fee = amount * self.p.donate_fee_bps // 10000
        donor.saldo -= amount
        tgt.saldo += amount - fee
        tgt.receipts_today += 1
        tgt.received_today += amount
        self.ledger.sinks += fee
        self.ledger.transfers += amount - fee
        self.ledger.donations += 1
        return amount - fee

    # -- hipoteticos: roleta / sorteio --------------------------------------
    def roulette_ev(self) -> float:
        return sum(prob * prize for prob, prize in self.p.roulette_prizes)

    def spin(self, pl: Player) -> bool:
        if pl.saldo < self.p.roulette_cost:
            return False
        pl.saldo -= self.p.roulette_cost
        self.ledger.sinks += self.p.roulette_cost
        r, acc = self.rng.random(), 0.0
        for prob, prize in self.p.roulette_prizes:
            acc += prob
            if r < acc:
                pl.saldo += prize
                self.ledger.faucets += prize
                break
        return True

    # -- invariantes ---------------------------------------------------------
    def supply(self) -> int:
        return sum(pl.saldo for pl in self.players)

    def check_invariants(self) -> None:
        assert all(pl.saldo >= 0 for pl in self.players), "saldo negativo"
        assert all(0 <= pl.escudo <= self.p.max_shields for pl in self.players)
        assert self.supply() == self.ledger.faucets - self.ledger.sinks, (
            f"conservacao: supply={self.supply()} faucets={self.ledger.faucets}"
            f" sinks={self.ledger.sinks}")


def gini(values):
    xs = sorted(values)
    n, total = len(xs), sum(xs)
    if n == 0 or total == 0:
        return 0.0
    return (2 * sum((i + 1) * x for i, x in enumerate(xs))) / (n * total) \
        - (n + 1) / n


def metrics(eco: Economy) -> dict:
    saldos = [pl.saldo for pl in eco.players]
    n = len(saldos)
    top10 = sum(sorted(saldos, reverse=True)[:10])
    return {
        "jogadores": n, "supply": eco.supply(),
        "faucets": eco.ledger.faucets, "sinks": eco.ledger.sinks,
        "media": round(statistics.mean(saldos), 1),
        "mediana": statistics.median(saldos),
        "max": max(saldos), "gini": round(gini(saldos), 3),
        "pct_zero": round(100 * sum(s == 0 for s in saldos) / n, 1),
        "pct_abaixo_10": round(100 * sum(s < 10 for s in saldos) / n, 1),
        "top10_share_pct": round(100 * top10 / eco.supply(), 1) if eco.supply() else 0,
        "player_days_saldo_zero": sum(pl.trapped_days for pl in eco.players),
        "roubos": eco.ledger.robberies, "escudos_comprados": eco.ledger.shield_buys,
        "doacoes": eco.ledger.donations, "resgates": eco.ledger.rescue_claims,
    }


# ------------------------------------------------------------------ cenarios
def run_population(params, seed=17, days=30, initial=200, inflow_per_day=5,
                   activity=0.7, shield_threshold=150):
    """Populacao honesta: 60% alvo aleatorio, 25% rouba o mais rico,
    15% passivo (so compra escudo). Compra escudo ate 1 se saldo>=limiar.
    Doacao honesta rara: 1%/dia um jogador rico doa 20 a um pobre (<10)."""
    eco = Economy(params, seed)
    rng = eco.rng
    for i in range(initial):
        eco.add_player("passive" if i % 20 >= 17 else
                       "richest" if i % 20 >= 12 else "random")
    for _day in range(days):
        for _ in range(inflow_per_day):
            eco.add_player()
        for pl in eco.players:
            pl.receipts_today = pl.received_today = 0
            pl.age_days += 1
            if pl.saldo == 0:
                pl.trapped_days += 1
            if params.rescue_amount and pl.saldo < params.rescue_threshold:
                pl.saldo += params.rescue_amount
                eco.ledger.faucets += params.rescue_amount
                eco.ledger.rescue_claims += 1
            if pl.escudo < 1 and pl.saldo >= shield_threshold:
                eco.buy_shield(pl)
        for _window in range(params.windows_per_day):
            order = eco.players[:]
            rng.shuffle(order)
            for att in order:
                if att.strategy == "passive" or rng.random() > activity:
                    continue
                for _ in range(params.robos_per_window):
                    if att.saldo <= 0:
                        break
                    if att.strategy == "richest":
                        tgt = max((p for p in eco.players if p is not att),
                                  key=lambda p: p.saldo)
                    else:
                        tgt = rng.choice(eco.players)
                    eco.rob(att, tgt)
        # doacao honesta esporadica (unica saida do saldo zero hoje)
        poor = [p for p in eco.players if p.saldo < 10]
        rich = [p for p in eco.players if p.saldo > 200]
        for tgt in poor:
            if rich and rng.random() < 0.05:
                eco.donate(rng.choice(rich), tgt, 20)
        eco.check_invariants()
    return metrics(eco)


def run_alt_farm(params, days=30, alts_per_day=2):
    """Exploit: conta principal + N contas novas/dia doando as boas-vindas.
    Teto atual = 2 recebimentos/dia, sem teto de valor -> 2*100/dia."""
    eco = Economy(params, seed=42)
    main = eco.add_player()
    main.age_days = 30
    for _ in range(days):
        main.receipts_today = main.received_today = 0
        for _ in range(alts_per_day):
            alt = eco.add_player()          # +100 de boas-vindas
            eco.donate(alt, main, alt.saldo)
        eco.check_invariants()
    return {"dias": days, "alts_por_dia": alts_per_day,
            "saldo_principal": main.saldo,
            "ganho_por_dia": round((main.saldo - params.welcome) / days, 1),
            "supply_total": eco.supply(), "faucets": eco.ledger.faucets,
            "sinks_taxa": eco.ledger.sinks}


def run_shield_collusion(params, trials=20000, seed=7):
    """Exploit 2: alt ataca principal COM escudo -> perda forcada do alt
    p/ o principal (game.py:118-124), contornando o teto de doacao.
    Compara ganho medio vs custo do escudo (50)."""
    eco = Economy(params, seed)
    gains = []
    for _ in range(trials):
        main = Player(0, 100, escudo=1, age_days=30)
        alt = Player(1, params.welcome, escudo=0)
        before = main.saldo
        eco.rob(alt, main)
        gains.append(main.saldo - before)
    return {"ganho_medio_por_escudo": round(statistics.mean(gains), 2),
            "custo_escudo": params.shield_price,
            "liquido_medio": round(statistics.mean(gains)
                                   - params.shield_price, 2)}


def run_zero_trap(params, seed=99, trials=20000):
    """Jogador pobre (saldo 5) roubando rico (500) sem escudo ate zerar
    ou dobrar; e rico (500) roubando pobre (5): EV assimetrico."""
    out = {}
    for label, att_saldo, tgt_saldo in (("pobre_rouba_rico", 5, 500),
                                        ("rico_rouba_pobre", 500, 5),
                                        ("iguais_100", 100, 100)):
        eco = Economy(params, seed)
        deltas = []
        for _ in range(trials):
            att = Player(0, att_saldo, escudo=0)
            tgt = Player(1, tgt_saldo, escudo=0)
            eco.rob(att, tgt)
            deltas.append(att.saldo - att_saldo)
        out[label] = {"ev_por_roubo": round(statistics.mean(deltas), 2),
                      "pct_zerou_num_roubo": round(
                          100 * sum(d == -att_saldo for d in deltas) / trials, 2)}
    return out


def run_roulette(params, seed=5, players=200, days=30, spins_per_day=5):
    eco = Economy(params, seed)
    for _ in range(players):
        eco.add_player()
    start = eco.supply()
    for _ in range(days):
        for pl in eco.players:
            for _ in range(spins_per_day):
                eco.spin(pl)
    eco.check_invariants()
    return {"custo_giro": params.roulette_cost, "ev_premio": eco.roulette_ev(),
            "rtp_pct": round(100 * eco.roulette_ev() / params.roulette_cost, 1),
            "supply_inicio": start, "supply_fim": eco.supply(),
            "pct_zero": metrics(eco)["pct_zero"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="prova pequena")
    args = ap.parse_args()
    if args.quick:
        print(json.dumps(run_population(CURRENT, days=3, initial=50,
                                        inflow_per_day=2), indent=1))
        return
    report = {
        "A_atual_fechada_sem_inflow": run_population(
            CURRENT, inflow_per_day=0),
        "B_atual_com_inflow_5dia": run_population(CURRENT),
        "C_proposta_com_inflow_5dia": run_population(PROPOSED),
        "D_alt_farm_atual": run_alt_farm(CURRENT),
        "E_alt_farm_proposta": run_alt_farm(PROPOSED),
        "F_conluio_escudo_atual": run_shield_collusion(CURRENT),
        "G_ev_roubo_atual": run_zero_trap(CURRENT),
        "H_ev_roubo_proposta_teto100": run_zero_trap(PROPOSED),
        "I_roleta_hipotetica_rtp72_5giros": run_roulette(CURRENT),
        "J_atual_baixa_atividade_2janelas": run_population(
            Params(windows_per_day=2)),
        "K_atual_ninguem_compra_escudo": run_population(
            CURRENT, shield_threshold=10**9),
        "L_alt_farm_so_taxa10": run_alt_farm(Params(donate_fee_bps=1000)),
        "M_alt_farm_so_teto_recebido100": run_alt_farm(
            Params(donate_receive_cap_day=100)),
        "N_roleta_custo10_rtp82_3giros": run_roulette(
            Params(roulette_cost=10, roulette_prizes=(
                (0.45, 0), (0.35, 5), (0.15, 20), (0.04, 50), (0.01, 150))),
            spins_per_day=3),
    }
    print(json.dumps(report, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
