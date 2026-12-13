"""Empréstimo entre jogadores (moeda 100% virtual).

Modelo puro (sem I/O, sem telebot): um empréstimo nasce como oferta
(``pending``), o devedor aceita no privado (``active``) e o principal
muda de mãos; o total devido é principal + juros simples (sem juros
compostos), com o juro arredondado para cima em moedas inteiras.
Quitado vira ``paid``; oferta recusada/expirada vira ``refused`` /
``expired``. Vencido é derivado (``active`` e agora > vencimento),
nunca um status gravado que possa dessincronizar do relógio.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

STATUS_PENDING = "pending"
STATUS_ACTIVE = "active"
STATUS_PAID = "paid"
STATUS_REFUSED = "refused"
STATUS_EXPIRED = "expired"
STATUSES = {STATUS_PENDING, STATUS_ACTIVE, STATUS_PAID,
            STATUS_REFUSED, STATUS_EXPIRED}


def _parse_dt(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.astimezone(timezone.utc).isoformat() if value else None


def compute_interest(principal: int, interest_percent: int) -> int:
    """Juros simples total, arredondado para cima (moedas inteiras)."""
    if principal <= 0 or interest_percent <= 0:
        return 0
    return int(math.ceil(principal * interest_percent / 100))


@dataclass
class Loan:
    id: str
    creditor_id: int
    debtor_id: int
    group_id: Optional[int]
    principal: int
    interest_percent: int
    interest_amount: int
    total_due: int
    paid_amount: int = 0
    status: str = STATUS_PENDING
    created_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None   # oferta expira (24h)
    accepted_at: Optional[datetime] = None
    due_at: Optional[datetime] = None       # vencimento (7 dias)
    closed_at: Optional[datetime] = None

    @classmethod
    def new_offer(cls, creditor_id: int, debtor_id: int, group_id,
                  principal: int, interest_percent: int, now: datetime,
                  offer_ttl: timedelta) -> "Loan":
        interest = compute_interest(principal, interest_percent)
        return cls(
            id="L-" + uuid.uuid4().hex[:8],
            creditor_id=int(creditor_id), debtor_id=int(debtor_id),
            group_id=group_id, principal=int(principal),
            interest_percent=int(interest_percent),
            interest_amount=interest, total_due=int(principal) + interest,
            status=STATUS_PENDING, created_at=now,
            expires_at=now + offer_ttl,
        )

    @property
    def remaining(self) -> int:
        return max(0, self.total_due - self.paid_amount)

    def is_overdue(self, now: datetime) -> bool:
        return (self.status == STATUS_ACTIVE and self.due_at is not None
                and now > self.due_at and self.remaining > 0)

    def is_offer_expired(self, now: datetime) -> bool:
        return (self.status == STATUS_PENDING and self.expires_at is not None
                and now > self.expires_at)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "creditor_id": self.creditor_id,
            "debtor_id": self.debtor_id, "group_id": self.group_id,
            "principal": self.principal,
            "interest_percent": self.interest_percent,
            "interest_amount": self.interest_amount,
            "total_due": self.total_due, "paid_amount": self.paid_amount,
            "status": self.status, "created_at": _iso(self.created_at),
            "expires_at": _iso(self.expires_at),
            "accepted_at": _iso(self.accepted_at),
            "due_at": _iso(self.due_at), "closed_at": _iso(self.closed_at),
        }

    @classmethod
    def from_dict(cls, data: Any) -> Optional["Loan"]:
        """Registro inválido -> None (fail-closed, nunca inventa dívida)."""
        if not isinstance(data, dict):
            return None
        try:
            principal = int(data["principal"])
            percent = int(data["interest_percent"])
            creditor = int(data["creditor_id"])
            debtor = int(data["debtor_id"])
        except (KeyError, TypeError, ValueError):
            return None
        if principal <= 0 or creditor <= 0 or debtor <= 0 or creditor == debtor:
            return None
        if not 0 <= percent <= 100:
            return None
        status = data.get("status")
        if status not in STATUSES:
            return None
        interest = compute_interest(principal, percent)
        total = principal + interest
        # Total/juros gravados divergentes do cálculo são ignorados:
        # a regra (principal + juros simples) vence o dado adulterado.
        paid = data.get("paid_amount", 0)
        paid = paid if isinstance(paid, int) and not isinstance(paid, bool) else 0
        paid = min(total, max(0, paid))
        loan_id = data.get("id")
        if not isinstance(loan_id, str) or not loan_id.strip():
            return None
        return cls(
            id=loan_id.strip(), creditor_id=creditor, debtor_id=debtor,
            group_id=data.get("group_id"), principal=principal,
            interest_percent=percent, interest_amount=interest,
            total_due=total, paid_amount=paid, status=status,
            created_at=_parse_dt(data.get("created_at")),
            expires_at=_parse_dt(data.get("expires_at")),
            accepted_at=_parse_dt(data.get("accepted_at")),
            due_at=_parse_dt(data.get("due_at")),
            closed_at=_parse_dt(data.get("closed_at")),
        )
