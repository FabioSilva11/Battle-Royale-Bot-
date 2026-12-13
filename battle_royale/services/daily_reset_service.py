"""Reset diário em horário fixo (padrão 00:00 America/Boa_Vista).

Regras (Fabio):
- Horário/fuso configuráveis por env (DAILY_RESET_TIME/DAILY_RESET_TIMEZONE)
  e pelo admin (persistido no estado; vale a partir da próxima aplicação).
- Idempotente e persistido: guarda a data do último reset aplicado.
  Reiniciar o bot não reseta duas vezes no mesmo dia; se o bot estava
  desligado na hora do reset, aplica UMA vez ao voltar (catch-up), sem
  acumular dias perdidos.
- Reseta só o gratuito/diário: escudo gratuito reposto (0 -> 1, sem passar
  do máximo), participação no sorteio liberada, giros de roleta de volta
  ao limite diário, recebimentos de doação zerados e chances de roubo
  garantidas no valor base (convive com o reset de 2h, sem acumular).
- NÃO reseta saldo, cofre, inventário, histórico nem escudos/itens
  comprados: quem comprou escudo/chance extra não perde o que comprou
  (escudo acima de 1 e chances acima da base são preservados).
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Dict, Optional

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore

# Fallbacks de fuso fixo se o sistema não tiver tzdata (Brasil sem horário
# de verão desde 2019, então o offset fixo é correto para estes fusos).
_FIXED_OFFSETS = {
    "America/Boa_Vista": -4, "America/Manaus": -4, "America/Campo_Grande": -4,
    "America/Cuiaba": -4, "America/Porto_Velho": -4, "America/Rio_Branco": -5,
    "America/Sao_Paulo": -3, "America/Fortaleza": -3, "America/Recife": -3,
    "America/Belem": -3, "America/Bahia": -3, "UTC": 0,
}

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_reset_time(value: str) -> time:
    match = _TIME_RE.match(str(value or "").strip())
    if not match:
        raise ValueError(f"horário de reset inválido: {value!r} (use HH:MM, ex.: 00:00)")
    return time(int(match.group(1)), int(match.group(2)))


def load_timezone(name: str):
    name = str(name or "America/Boa_Vista").strip()
    if ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    if name in _FIXED_OFFSETS:
        return timezone(timedelta(hours=_FIXED_OFFSETS[name]), name)
    raise ValueError(f"fuso horário desconhecido: {name!r}")


class DailyResetService:
    def __init__(self, storage, state_store=None, clock: Optional[Callable[[], datetime]] = None,
                 reset_time: str = "00:00", timezone_name: str = "America/Boa_Vista",
                 base_roubos: int = 5, max_shields: int = 3):
        self.storage = storage
        self._store = state_store
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._state: Dict[str, Any] = {}
        if state_store is not None:
            loaded = state_store.load({})
            if isinstance(loaded, dict):
                self._state = dict(loaded)
        # Admin pode ter reconfigurado horário/fuso (persistido vence o env).
        self.reset_time = parse_reset_time(self._state.get("reset_time") or reset_time)
        self.timezone_name = str(self._state.get("timezone") or timezone_name)
        self.tz = load_timezone(self.timezone_name)
        self.base_roubos = int(base_roubos)
        self.max_shields = int(max_shields)

    # ---------- agenda ----------
    @property
    def last_reset_date(self) -> Optional[str]:
        value = self._state.get("last_reset_date")
        return value if isinstance(value, str) else None

    def _now_local(self, now: Optional[datetime] = None) -> datetime:
        moment = now if now is not None else self._clock()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(self.tz)

    def due_date(self, now: Optional[datetime] = None) -> date:
        """Data do reset mais recente que já deveria ter sido aplicado."""
        local = self._now_local(now)
        if local.time() >= self.reset_time:
            return local.date()
        return local.date() - timedelta(days=1)

    def next_reset_at(self, now: Optional[datetime] = None) -> datetime:
        local = self._now_local(now)
        candidate = datetime.combine(local.date(), self.reset_time, tzinfo=self.tz)
        if local >= candidate:
            candidate += timedelta(days=1)
        return candidate

    def time_until_next(self, now: Optional[datetime] = None) -> timedelta:
        return self.next_reset_at(now) - self._now_local(now)

    def format_next_reset(self, now: Optional[datetime] = None) -> str:
        nxt = self.next_reset_at(now)
        delta = self.time_until_next(now)
        total_min = max(0, int(delta.total_seconds() // 60))
        hours, mins = divmod(total_min, 60)
        falta = f"{hours}h{mins:02d}min" if hours else f"{mins}min"
        return (f"♻️ Reset diário: {nxt.strftime('%d/%m %H:%M')} "
                f"({self.timezone_name}), em {falta}.")

    def set_schedule(self, reset_time: str, timezone_name: Optional[str] = None) -> None:
        """Admin reconfigura horário/fuso; persiste e vale daqui em diante."""
        new_time = parse_reset_time(reset_time)
        new_tz_name = str(timezone_name or self.timezone_name).strip()
        new_tz = load_timezone(new_tz_name)  # valida antes de mutar
        self.reset_time, self.timezone_name, self.tz = new_time, new_tz_name, new_tz
        self._state["reset_time"] = new_time.strftime("%H:%M")
        self._state["timezone"] = new_tz_name
        self._save_state()

    # ---------- aplicação ----------
    def _save_state(self) -> None:
        if self._store is not None:
            self._store.save(self._state)

    def apply_if_due(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        """Aplica o reset se devido; idempotente (1x por data, com catch-up)."""
        due = self.due_date(now)
        last = self.last_reset_date
        if last is not None:
            try:
                if date.fromisoformat(last) >= due:
                    return {"applied": False, "date": due.isoformat(), "users": 0}
            except ValueError:
                pass  # estado corrompido: reaplica uma vez e regrava a data
        moment = self._now_local(now)

        def _reset_all(users):
            for user in users.values():
                if user.escudo <= 0 and self.max_shields > 0:
                    user.escudo = 1  # escudo gratuito diário, sem passar do teto
                user.roubos = self.base_roubos  # 5/dia p/ todos, sem acumular
                user.last_roubo_reset = moment.astimezone(timezone.utc).isoformat()
                user.recebimentos_hoje = 0
                user.recebimentos_valor_hoje = 0
                user.recebimentos_data = due.isoformat()
                user.roleta_giros_hoje = 0
                user.reset_ataques_hoje = 0
                user.reset_ataques_data = due.isoformat()
                user.sorteio_extras = 0
                user.sorteio_extras_hoje = 0
                user.sorteio_extras_data = due.isoformat()
                user.roleta_data = None
                user.ataques_alvos_hoje = []
                user.ataques_data = due.isoformat()
                user.vingancas_disponiveis = []
                user.vingancas_data = due.isoformat()
                if getattr(user, "raffle_last_date", None) != due.isoformat():
                    user.raffle_last_date = None
            return len(users)

        count = self.storage.transact_users(_reset_all)
        self._state["last_reset_date"] = due.isoformat()
        self._state["reset_time"] = self.reset_time.strftime("%H:%M")
        self._state["timezone"] = self.timezone_name
        self._save_state()
        return {"applied": True, "date": due.isoformat(), "users": int(count or 0)}
