"""Roleta diária — Frente 13 (módulo novo, isolado).

Moeda 100% virtual, ganha jogando: sem dinheiro real, sem compra de giros,
sem conversão de prêmios para reais. Prêmios são apenas moedas do jogo.

Regras
------
- Custo: ``SPIN_COST`` = 20 moedas virtuais por giro.
- Limite: no máximo ``MAX_SPINS_PER_DAY`` = 3 giros por jogador por dia
  (dia = data UTC, mesma convenção de ``recebimentos_data`` em game.py).
  O 4º giro é recusado SEM cobrança e sem consumir o RNG.
- Saldo insuficiente (< custo): recusado sem giro, sem cobrança, sem
  incrementar o contador e sem consumir o RNG.
- Virada de dia: contador zera na primeira tentativa do novo dia.
- Todo giro aceito é registrado em ``RouletteState.history`` (e nos totais).

Tabela de prêmios publicada (probabilidades somam exatamente 100%)
-------------------------------------------------------------------
    Prêmio (moedas)   Probabilidade   Contribuição ao EV
             0               35%               0,00
            10               30%               3,00
            20               20%               4,00   (devolve o custo)
            50               10%               5,00
           100                4%               4,00
           200                1%               2,00
    ------------------------------------------------
    Total                   100%              18,00

Valor esperado (EV) e equilíbrio econômico
------------------------------------------
- EV do prêmio  = sum(probabilidade * prêmio) = 18 moedas/giro.
- Custo         = 20 moedas/giro  ->  RTP (return to player) = 18/20 = 90%.
- EV líquido    = 18 - 20 = -2 moedas/giro (sumidouro líquido).
- Por jogador/dia (3 giros): EV líquido = -6 moedas; aposta máxima
  60 moedas/dia e prêmio máximo 600 moedas/dia (3x200, prob. 1e-6).
- Como o EV líquido é negativo, o teto diário é finito e cada prêmio é
  finito, a roleta NÃO cria moeda infinita: no longo prazo ela retira
  ~10% do apostado de circulação, compensando fontes do jogo (ex.: saldo
  inicial). Ganhos individuais são variância, não emissão líquida.
- Variância do prêmio: E[X^2] = 0,30*100 + 0,20*400 + 0,10*2500
  + 0,04*10000 + 0,01*40000 = 1160; Var = 1160 - 18^2 = 836
  (desvio-padrão ~28,9 moedas/giro).

Integração proposta (NÃO implementada aqui — frentes 7/8/16)
------------------------------------------------------------
- Comando ``/roleta``: gira uma vez e responde com ``result.message``;
  ``/roleta tabela`` (ou ``/roleta_info``) responde ``format_prize_table()``
  sem girar/cobrar. Handler carrega User + RouletteState, chama
  ``RouletteService.spin(user, state)`` e persiste ambos só se
  ``result.ok`` (recusas não alteram saldo/contador; a virada de dia pode
  ter zerado o contador, então persistir o estado também na recusa por
  saldo é seguro e mantém a data atualizada).
- Persistência do contador: campos novos no User (frente 8/models) OU
  registro separado por (group_id, user_id) (frente 7/storage):
  ``roleta_data`` (str ISO ou None), ``roleta_giros_hoje`` (int),
  ``roleta_total_giros``/``roleta_total_apostado``/``roleta_total_ganho``
  (int) e ``roleta_historico`` (lista de dicts de ``SpinResult.to_dict()``).
  ``RouletteState.to_dict()/from_dict()`` já usa exatamente esses nomes.
- Atomicidade/concorrência: handler/storage devem salvar saldo+estado na
  mesma escrita (idealmente com lock por usuário), senão dois /roleta
  simultâneos poderiam furar o teto de 3/dia.

RNG e relógio são injetáveis (testes determinísticos, sem rede/Telegram).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from fractions import Fraction
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

SPIN_COST = 20
MAX_SPINS_PER_DAY = 3
HISTORY_LIMIT = 200  # registros mantidos; totais agregados nunca são cortados


@dataclass(frozen=True)
class Prize:
    coins: int
    probability_percent: int  # inteiro: soma exata auditável, sem float

    @property
    def probability(self) -> Fraction:
        return Fraction(self.probability_percent, 100)


# Ordem crescente de prêmio; faixas de sorteio (roll 0..99) são cumulativas:
# 0-34 -> 0 | 35-64 -> 10 | 65-84 -> 20 | 85-94 -> 50 | 95-98 -> 100 | 99 -> 200
PRIZES: Tuple[Prize, ...] = (
    Prize(coins=0, probability_percent=35),
    Prize(coins=10, probability_percent=30),
    Prize(coins=20, probability_percent=20),
    Prize(coins=50, probability_percent=10),
    Prize(coins=100, probability_percent=4),
    Prize(coins=200, probability_percent=1),
)


def validate_prize_table(prizes: Sequence[Prize] = PRIZES) -> None:
    if not prizes:
        raise ValueError("Tabela de prêmios vazia.")
    total = sum(p.probability_percent for p in prizes)
    if total != 100:
        raise ValueError(f"Probabilidades somam {total}%, não exatamente 100%.")
    for p in prizes:
        if isinstance(p.coins, bool) or not isinstance(p.coins, int) or p.coins < 0:
            raise ValueError(f"Prêmio inválido: {p.coins!r}")
        if not isinstance(p.probability_percent, int) or p.probability_percent <= 0:
            raise ValueError(f"Probabilidade inválida: {p.probability_percent!r}")


def expected_prize(prizes: Sequence[Prize] = PRIZES) -> Fraction:
    """EV exato do prêmio por giro (18 com a tabela publicada)."""
    validate_prize_table(prizes)
    return sum((p.probability * p.coins for p in prizes), Fraction(0))


def expected_net(cost: int = SPIN_COST, prizes: Sequence[Prize] = PRIZES) -> Fraction:
    """EV líquido do jogador por giro (18 - 20 = -2: sumidouro)."""
    return expected_prize(prizes) - cost


def return_to_player(cost: int = SPIN_COST, prizes: Sequence[Prize] = PRIZES) -> Fraction:
    return expected_prize(prizes) / cost


def prize_for_roll(roll: int, prizes: Sequence[Prize] = PRIZES) -> Prize:
    """Mapeia um sorteio uniforme em 0..99 para o prêmio (faixas cumulativas)."""
    validate_prize_table(prizes)
    if isinstance(roll, bool) or not isinstance(roll, int) or not 0 <= roll < 100:
        raise ValueError(f"roll deve ser int em 0..99, recebido {roll!r}")
    cumulative = 0
    for prize in prizes:
        cumulative += prize.probability_percent
        if roll < cumulative:
            return prize
    raise AssertionError("inalcançável: probabilidades somam 100")  # pragma: no cover


@dataclass
class RouletteState:
    """Estado persistível da roleta de UM jogador (proposta p/ storage)."""

    user_id: int
    group_id: Optional[int] = None
    spins_date: Optional[str] = None  # data UTC ISO do contador atual
    spins_today: int = 0
    total_spins: int = 0
    total_wagered: int = 0
    total_won: int = 0
    history: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "group_id": self.group_id,
            "user_id": self.user_id,
            "roleta_data": self.spins_date,
            "roleta_giros_hoje": max(0, int(self.spins_today)),
            "roleta_total_giros": max(0, int(self.total_spins)),
            "roleta_total_apostado": max(0, int(self.total_wagered)),
            "roleta_total_ganho": max(0, int(self.total_won)),
            "roleta_historico": list(self.history[-HISTORY_LIMIT:]),
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "RouletteState":
        return RouletteState(
            group_id=data.get("group_id"),
            user_id=int(data["user_id"]),
            spins_date=data.get("roleta_data"),
            spins_today=max(0, int(data.get("roleta_giros_hoje", 0))),
            total_spins=max(0, int(data.get("roleta_total_giros", 0))),
            total_wagered=max(0, int(data.get("roleta_total_apostado", 0))),
            total_won=max(0, int(data.get("roleta_total_ganho", 0))),
            history=list(data.get("roleta_historico") or []),
        )


@dataclass(frozen=True)
class SpinResult:
    ok: bool
    reason: str  # "ok" | "daily_limit" | "insufficient_balance"
    date: str
    cost_charged: int
    prize_coins: int
    balance_before: int
    balance_after: int
    spins_today: int
    spins_remaining: int
    roll: Optional[int]  # None em recusa (RNG não consumido)
    message: str

    @property
    def net(self) -> int:
        return self.prize_coins - self.cost_charged

    def to_dict(self) -> Dict[str, Any]:
        """Registro do resultado (o que entra no histórico persistido)."""
        return {
            "data": self.date,
            "custo": self.cost_charged,
            "premio": self.prize_coins,
            "liquido": self.net,
            "saldo_antes": self.balance_before,
            "saldo_depois": self.balance_after,
            "giros_hoje": self.spins_today,
            "roll": self.roll,
        }


def _day_str(now: Any) -> str:
    if isinstance(now, datetime):
        if now.tzinfo is not None:
            now = now.astimezone(timezone.utc)
        return now.date().isoformat()
    if isinstance(now, date):
        return now.isoformat()
    if isinstance(now, str):
        return date.fromisoformat(now).isoformat()  # valida o formato
    raise TypeError(f"now deve ser datetime/date/str ISO, recebido {type(now).__name__}")


class RouletteService:
    """Gira a roleta sobre um objeto com ``saldo``/``user_id`` (ex.: models.User).

    Não importa models/storage/handlers: a integração fica com as outras
    frentes. ``rng``: objeto com ``randrange(100)`` (ex.: random.Random(seed))
    ou ``random()`` em [0,1), ou callable retornando um desses. ``clock``:
    callable retornando datetime/date (padrão: agora em UTC).
    """

    def __init__(
        self,
        rng: Any = None,
        clock: Optional[Callable[[], Any]] = None,
        cost: int = SPIN_COST,
        max_spins_per_day: int = MAX_SPINS_PER_DAY,
        prizes: Sequence[Prize] = PRIZES,
    ) -> None:
        validate_prize_table(prizes)
        if isinstance(cost, bool) or not isinstance(cost, int) or cost <= 0:
            raise ValueError("cost deve ser int positivo (moedas virtuais).")
        if not isinstance(max_spins_per_day, int) or max_spins_per_day <= 0:
            raise ValueError("max_spins_per_day deve ser int positivo.")
        self.rng = rng if rng is not None else random.Random()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.cost = cost
        self.max_spins_per_day = max_spins_per_day
        self.prizes = tuple(prizes)

    def _draw_roll(self) -> int:
        rng = self.rng
        if hasattr(rng, "randrange"):
            roll = rng.randrange(100)
        elif hasattr(rng, "random"):
            roll = int(rng.random() * 100)
        elif callable(rng):
            value = rng()
            roll = value if isinstance(value, int) else int(value * 100)
        else:
            raise TypeError("rng precisa de randrange/random ou ser callable.")
        if isinstance(roll, bool) or not isinstance(roll, int) or not 0 <= roll < 100:
            raise ValueError(f"RNG retornou roll inválido: {roll!r}")
        return roll

    def spins_remaining_today(self, state: RouletteState, now: Any = None) -> int:
        today = _day_str(now if now is not None else self.clock())
        used = state.spins_today if state.spins_date == today else 0
        return max(0, self.max_spins_per_day - used)

    def spin(self, user: Any, state: RouletteState, now: Any = None) -> SpinResult:
        """Tenta um giro. Recusas não cobram, não contam e não sorteiam."""
        if int(user.user_id) != int(state.user_id):
            raise ValueError("RouletteState pertence a outro jogador.")
        saldo = user.saldo
        if isinstance(saldo, bool) or not isinstance(saldo, int):
            raise ValueError(f"saldo deve ser int, recebido {saldo!r}")
        today = _day_str(now if now is not None else self.clock())

        # Virada de dia: contador reseta (totais/histórico são preservados).
        if state.spins_date != today:
            state.spins_date = today
            state.spins_today = 0

        remaining = max(0, self.max_spins_per_day - state.spins_today)
        if state.spins_today >= self.max_spins_per_day:
            return SpinResult(
                ok=False, reason="daily_limit", date=today, cost_charged=0,
                prize_coins=0, balance_before=saldo, balance_after=saldo,
                spins_today=state.spins_today, spins_remaining=0, roll=None,
                message=(
                    f"🎡 Você já usou os {self.max_spins_per_day} giros de hoje. "
                    "Volte amanhã! (Nada foi cobrado.)"
                ),
            )
        if saldo < self.cost:
            return SpinResult(
                ok=False, reason="insufficient_balance", date=today, cost_charged=0,
                prize_coins=0, balance_before=saldo, balance_after=saldo,
                spins_today=state.spins_today, spins_remaining=remaining, roll=None,
                message=(
                    f"🎡 Saldo insuficiente: cada giro custa {self.cost} moedas "
                    f"virtuais e você tem {saldo}. Jogue para ganhar moedas. "
                    "(Nada foi cobrado.)"
                ),
            )

        # Sorteia ANTES de cobrar: se o RNG falhar, nada foi alterado.
        roll = self._draw_roll()
        prize = prize_for_roll(roll, self.prizes)

        user.saldo = saldo - self.cost + prize.coins
        state.spins_today += 1
        state.total_spins += 1
        state.total_wagered += self.cost
        state.total_won += prize.coins
        remaining = max(0, self.max_spins_per_day - state.spins_today)
        result = SpinResult(
            ok=True, reason="ok", date=today, cost_charged=self.cost,
            prize_coins=prize.coins, balance_before=saldo,
            balance_after=user.saldo, spins_today=state.spins_today,
            spins_remaining=remaining, roll=roll,
            message=(
                f"🎡 Roleta: -{self.cost} moedas, prêmio de {prize.coins} moedas "
                f"(líquido {prize.coins - self.cost:+d}). Saldo: {user.saldo}. "
                f"Giros hoje: {state.spins_today}/{self.max_spins_per_day}."
            ),
        )
        state.history.append(result.to_dict())
        del state.history[:-HISTORY_LIMIT]
        return result


def simulate(n: int, seed: Any = 13, prizes: Sequence[Prize] = PRIZES) -> Dict[str, Any]:
    """Simulação pura da distribuição (sem saldo/limite), com seed fixa.

    Retorna contagens por prêmio e média observada p/ conferir contra o EV.
    """
    if not isinstance(n, int) or n <= 0:
        raise ValueError("n deve ser int positivo.")
    rng = random.Random(seed)
    counts: Dict[int, int] = {p.coins: 0 for p in prizes}
    total = 0
    for _ in range(n):
        prize = prize_for_roll(rng.randrange(100), prizes)
        counts[prize.coins] += 1
        total += prize.coins
    return {
        "n": n,
        "seed": seed,
        "counts": counts,
        "frequencies": {coins: c / n for coins, c in counts.items()},
        "mean_prize": total / n,
        "expected_prize": float(expected_prize(prizes)),
    }


def format_prize_table(
    cost: int = SPIN_COST,
    max_spins_per_day: int = MAX_SPINS_PER_DAY,
    prizes: Sequence[Prize] = PRIZES,
) -> str:
    """Texto publicado da tabela (para /roleta tabela), sem girar/cobrar."""
    validate_prize_table(prizes)
    lines = [
        "🎡 Roleta (moedas virtuais do jogo, sem valor em dinheiro)",
        f"Custo: {cost} moedas por giro · Máximo: {max_spins_per_day} giros/dia",
        "Prêmios e probabilidades:",
    ]
    lines += [f"• {p.coins} moedas — {p.probability_percent}%" for p in prizes]
    ev = expected_prize(prizes)
    lines.append(
        f"Retorno esperado: {float(ev):.0f} moedas por giro "
        f"({float(return_to_player(cost, prizes)) * 100:.0f}% do custo; "
        f"líquido esperado {float(expected_net(cost, prizes)):+.0f}/giro)."
    )
    return "\n".join(lines)


validate_prize_table()  # falha cedo se a tabela publicada for editada errado
