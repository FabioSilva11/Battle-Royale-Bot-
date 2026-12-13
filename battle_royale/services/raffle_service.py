"""Sorteio diário GRATUITO do Battle Royale Bot (Frente 12).

Regras (resumo — ver também o relatório da frente):
- Participação gratuita: custo de entrada = 0. Não há venda de bilhete,
  não se debita saldo e o prêmio não é formado por contribuições dos
  jogadores.
- 1 participação por jogador, por grupo, por dia. Entrada dupla é
  recusada; entrada após o sorteio do dia (tardia) é recusada.
- Dia/fuso: o "dia" é a data no fuso America/Sao_Paulo, representado
  como UTC-3 fixo (o Brasil não observa horário de verão desde 2019).
  O fuso é injetável no construtor. Relógios ingênuos (sem tzinfo) são
  recusados para não criar ambiguidade de dia.
  Nota de integração: o limite diário de doações em game.py usa UTC;
  este módulo usa São Paulo de propósito (virada à meia-noite local).
  Se o integrador preferir uniformidade, basta injetar timezone.utc.
- Sorteio: um admin do grupo pode sortear o dia corrente (encerrando
  as entradas) ou dias passados ainda abertos; alternativamente,
  ``close_expired()`` sorteia na virada do dia todos os dias passados
  ainda abertos. Sorteio é idempotente: repetir devolve o mesmo
  vencedor/seed e ``prize_to_credit=0`` (sem crédito duplo).
- Sem participantes: ninguém ganha e nenhum prêmio é emitido.
- Prêmio: moedas virtuais do jogo, padrão 50, teto rígido de 100 por
  sorteio (1 sorteio/dia/grupo). Fonte: emissão limitada do sistema
  (cofre promocional do jogo) — não é dinheiro real, não é conversível
  e não sai do saldo de outros jogadores. Emissão máxima teórica:
  ``prize`` moedas por grupo por dia.
- Vencedor determinístico e verificável a partir da seed registrada:
  ids ordenados crescentemente; índice =
  int.from_bytes(SHA256(f"{seed}|{group_id}|{data_iso}|{ids_csv}")
                 .digest()[:8], "big") % len(ids).
  Qualquer pessoa com seed + lista de participantes registrada pode
  recalcular com ``compute_winner``/``verify_draw``. A seed é gerada
  no momento do sorteio (``secrets`` por padrão, RNG injetável) e
  fica gravada no registro — ela não existe antes do encerramento,
  logo não pode ser usada para escolher entradas.

Este módulo é puro (só stdlib), não importa handlers/models/storage e
não credita saldo: devolve ``prize_to_credit`` para o integrador
creditar ``User.saldo`` na mesma gravação em que persiste o sorteio.
Não é thread-safe; assume o processo único atual do bot.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Sequence, Tuple

# America/Sao_Paulo como UTC-3 fixo (sem horário de verão desde 2019).
# Fixo em vez de ZoneInfo para funcionar igual em qualquer SO, sem
# depender do pacote tzdata.
SAO_PAULO_TZ = timezone(timedelta(hours=-3), "America/Sao_Paulo")

ENTRY_COST = 0                 # gratuito: nunca debitar saldo p/ entrar
DEFAULT_PRIZE = 50             # moedas virtuais (= preço de 1 escudo)
MAX_PRIZE = 100                # teto rígido por sorteio
PRIZE_SOURCE = (
    "emissão limitada do sistema (cofre promocional do jogo); "
    "moeda virtual sem valor real, não conversível, "
    "não financiada pelos participantes"
)

STATUS_OPEN = "open"
STATUS_DRAWN = "drawn"
STATUS_NO_PARTICIPANTS = "closed_no_participants"


def compute_winner(seed: str, group_id: int, day: str,
                   entrant_ids: Sequence[int]) -> Optional[int]:
    """Vencedor determinístico (função pura, pública p/ verificação)."""
    ids = sorted(int(i) for i in entrant_ids)
    if not ids:
        return None
    payload = f"{seed}|{int(group_id)}|{day}|{','.join(str(i) for i in ids)}"
    digest = hashlib.sha256(payload.encode("utf-8")).digest()
    return ids[int.from_bytes(digest[:8], "big") % len(ids)]


@dataclass(frozen=True)
class Entry:
    user_id: int
    entered_at: str  # ISO 8601 com fuso, no fuso do sorteio

    def to_dict(self) -> dict:
        return {"user_id": self.user_id, "entered_at": self.entered_at}


@dataclass
class RaffleDay:
    group_id: int
    day: str  # data ISO no fuso do sorteio
    entries: List[Entry] = field(default_factory=list)
    status: str = STATUS_OPEN
    seed: Optional[str] = None
    winner_id: Optional[int] = None
    prize: int = 0
    drawn_at: Optional[str] = None
    drawn_by: Optional[str] = None  # "admin:<id>" ou "rollover"

    def entrant_ids(self) -> List[int]:
        return [e.user_id for e in self.entries]

    def to_dict(self) -> dict:
        return {
            "group_id": self.group_id,
            "day": self.day,
            "entries": [e.to_dict() for e in self.entries],
            "status": self.status,
            "seed": self.seed,
            "winner_id": self.winner_id,
            "prize": self.prize,
            "prize_source": PRIZE_SOURCE if self.prize else None,
            "entry_cost": ENTRY_COST,
            "drawn_at": self.drawn_at,
            "drawn_by": self.drawn_by,
        }

    @staticmethod
    def from_dict(data: dict) -> "RaffleDay":
        return RaffleDay(
            group_id=int(data["group_id"]),
            day=str(data["day"]),
            entries=[Entry(int(e["user_id"]), str(e["entered_at"]))
                     for e in data.get("entries", [])],
            status=str(data.get("status", STATUS_OPEN)),
            seed=data.get("seed"),
            winner_id=(int(data["winner_id"])
                       if data.get("winner_id") is not None else None),
            prize=int(data.get("prize", 0)),
            drawn_at=data.get("drawn_at"),
            drawn_by=data.get("drawn_by"),
        )


@dataclass(frozen=True)
class EnterResult:
    ok: bool
    reason: str  # ok | already_entered | raffle_closed | invalid_id
    group_id: int
    user_id: int
    day: str
    participants: int
    entry: Optional[Entry] = None


@dataclass(frozen=True)
class DrawResult:
    ok: bool
    # drawn | already_drawn | no_participants | not_admin |
    # future_day | no_raffle
    reason: str
    group_id: int
    day: str
    winner_id: Optional[int] = None
    seed: Optional[str] = None
    participants: int = 0
    prize: int = 0            # prêmio total do sorteio (registro)
    prize_to_credit: int = 0  # >0 só na 1ª vez: creditar isto, 1 vez
    drawn_by: Optional[str] = None


class DailyRaffle:
    """Sorteio diário gratuito, por grupo. Relógio e RNG injetáveis.

    clock: () -> datetime ciente de fuso (padrão: agora em UTC;
           convertido p/ o fuso do sorteio).
    seed_factory: () -> str (padrão: secrets.token_hex(16)).
    """

    def __init__(self, prize: int = DEFAULT_PRIZE,
                 tz: timezone = SAO_PAULO_TZ,
                 clock: Optional[Callable[[], datetime]] = None,
                 seed_factory: Optional[Callable[[], str]] = None):
        if not isinstance(prize, int) or isinstance(prize, bool) \
                or not (1 <= prize <= MAX_PRIZE):
            raise ValueError(f"prize deve ser int em 1..{MAX_PRIZE}")
        self.prize = prize
        self.tz = tz
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._seed_factory = seed_factory or (lambda: secrets.token_hex(16))
        self._days: Dict[Tuple[int, str], RaffleDay] = {}

    # -- tempo -------------------------------------------------------
    def _now(self, now: Optional[datetime]) -> datetime:
        moment = now if now is not None else self._clock()
        if moment.tzinfo is None:
            raise ValueError("relógio deve devolver datetime com tzinfo")
        return moment.astimezone(self.tz)

    def today(self, now: Optional[datetime] = None) -> str:
        return self._now(now).date().isoformat()

    # -- entrada -----------------------------------------------------
    def enter(self, group_id: int, user_id: int,
              now: Optional[datetime] = None, extra: bool = False) -> EnterResult:
        """Registra a participação gratuita de hoje. Sem custo, sem
        parâmetro de saldo: entrar nunca debita nada."""
        moment = self._now(now)
        day = moment.date().isoformat()
        if not isinstance(group_id, int) or isinstance(group_id, bool) \
                or not isinstance(user_id, int) \
                or isinstance(user_id, bool) or user_id <= 0 \
                or group_id == 0:
            return EnterResult(False, "invalid_id", group_id, user_id,
                               day, 0)
        raffle = self._days.setdefault((group_id, day),
                                       RaffleDay(group_id, day))
        if raffle.status != STATUS_OPEN:
            # Sorteio de hoje já feito pelo admin: entrada tardia.
            return EnterResult(False, "raffle_closed", group_id, user_id,
                               day, len(raffle.entries))
        if user_id in raffle.entrant_ids() and not extra:
            return EnterResult(False, "already_entered", group_id, user_id,
                               day, len(raffle.entries))
        entry = Entry(user_id, moment.isoformat())
        raffle.entries.append(entry)
        return EnterResult(True, "ok", group_id, user_id, day,
                           len(raffle.entries), entry)

    def participants(self, group_id: int,
                     day: Optional[str] = None,
                     now: Optional[datetime] = None) -> List[int]:
        raffle = self._days.get((group_id, day or self.today(now)))
        return raffle.entrant_ids() if raffle else []

    def get(self, group_id: int, day: str) -> Optional[RaffleDay]:
        return self._days.get((group_id, day))

    # -- sorteio -----------------------------------------------------
    def _draw(self, raffle: RaffleDay, moment: datetime,
              drawn_by: str) -> DrawResult:
        if raffle.status != STATUS_OPEN:
            return DrawResult(True, "already_drawn", raffle.group_id,
                              raffle.day, raffle.winner_id, raffle.seed,
                              len(raffle.entries), raffle.prize, 0,
                              raffle.drawn_by)
        raffle.drawn_at = moment.isoformat()
        raffle.drawn_by = drawn_by
        if not raffle.entries:
            raffle.status = STATUS_NO_PARTICIPANTS
            raffle.prize = 0
            return DrawResult(True, "no_participants", raffle.group_id,
                              raffle.day, None, None, 0, 0, 0, drawn_by)
        raffle.seed = str(self._seed_factory())
        raffle.winner_id = compute_winner(raffle.seed, raffle.group_id,
                                          raffle.day,
                                          raffle.entrant_ids())
        raffle.prize = self.prize
        raffle.status = STATUS_DRAWN
        return DrawResult(True, "drawn", raffle.group_id, raffle.day,
                          raffle.winner_id, raffle.seed,
                          len(raffle.entries), raffle.prize,
                          raffle.prize, drawn_by)

    def draw_by_admin(self, group_id: int, actor_id: int,
                      is_admin: bool, day: Optional[str] = None,
                      now: Optional[datetime] = None) -> DrawResult:
        """Sorteia hoje (ou um dia passado aberto). O handler DEVE
        verificar o admin no Telegram e passar is_admin=True; este
        módulo não confia em ids soltos nem guarda lista de admins."""
        moment = self._now(now)
        target = day or moment.date().isoformat()
        if not is_admin:
            return DrawResult(False, "not_admin", group_id, target)
        if date.fromisoformat(target) > moment.date():
            return DrawResult(False, "future_day", group_id, target)
        raffle = self._days.get((group_id, target))
        if raffle is None:
            if target != moment.date().isoformat():
                return DrawResult(False, "no_raffle", group_id, target)
            raffle = self._days.setdefault((group_id, target),
                                           RaffleDay(group_id, target))
        return self._draw(raffle, moment, f"admin:{actor_id}")

    def close_expired(self, now: Optional[datetime] = None
                      ) -> List[DrawResult]:
        """Virada do dia: sorteia todos os dias passados ainda abertos
        (todos os grupos). Idempotente; chamar a cada mensagem/cron."""
        moment = self._now(now)
        today = moment.date()
        results = []
        for (group_id, day), raffle in sorted(self._days.items()):
            if raffle.status == STATUS_OPEN \
                    and date.fromisoformat(day) < today:
                results.append(self._draw(raffle, moment, "rollover"))
        return results

    # -- verificação / persistência (proposta, sem storage aqui) -----
    @staticmethod
    def verify_draw(record: dict) -> bool:
        """Recalcula o vencedor de um registro to_dict() persistido."""
        if record.get("status") != STATUS_DRAWN:
            return record.get("winner_id") is None \
                and int(record.get("prize", 0)) == 0
        ids = [int(e["user_id"]) for e in record.get("entries", [])]
        return bool(ids) and record.get("seed") is not None and \
            compute_winner(str(record["seed"]), int(record["group_id"]),
                           str(record["day"]), ids) \
            == record.get("winner_id")

    def to_dict(self) -> dict:
        return {"prize": self.prize,
                "days": [r.to_dict() for _, r in sorted(self._days.items())]}

    @classmethod
    def from_dict(cls, data: dict, **kwargs) -> "DailyRaffle":
        service = cls(prize=int(data.get("prize", DEFAULT_PRIZE)), **kwargs)
        for record in data.get("days", []):
            raffle = RaffleDay.from_dict(record)
            service._days[(raffle.group_id, raffle.day)] = raffle
        return service
