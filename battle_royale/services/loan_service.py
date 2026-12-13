"""Empréstimo entre jogadores com juros + débito automático.

Regras (Fabio, 2026-12-13), moeda 100% virtual:
- Oferta com /emprestar (juros padrão 10%, teto do admin até 30%);
  devedor aceita/recusa no privado; oferta expira em 24h.
- Ao aceitar, o principal sai do credor e entra no devedor; devido =
  principal + juros simples (arredondado p/ cima), vencimento em 7
  dias, sem juros compostos nem multa que compõe.
- DÉBITO AUTOMÁTICO: assim que o saldo do devedor alcança o restante
  devido, debita na hora e credita o credor (verificado após cada
  comando e no reset diário, idempotente e transacional). Vencido, o
  débito também alcança o cofre — esconder moeda no cofre não quita
  nem evita a dívida.
- Um empréstimo ativo por devedor; teto de ativos por credor; sem
  auto-empréstimo; mesmo grupo-casa; principal entre mínimo e teto
  (anti-funil: empréstimo não vira doação disfarçada sem limite).
- Devedor vencido não compra, não gira roleta, não doa, não saca
  p/ cofre nem retira do cofre até quitar (anti-calote). Com dívida
  ativa (mesmo em dia) não doa, não gira roleta nem esconde no cofre.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

import battle_royale.core.config as _config
from battle_royale.data.loan_repository import LoanRepository
from battle_royale.domain.loan import (
    STATUS_ACTIVE, STATUS_EXPIRED, STATUS_PAID, STATUS_PENDING,
    STATUS_REFUSED, Loan,
)

MAX_PENDING_PER_CREDITOR = 5


@dataclass
class LoanResult:
    ok: bool
    message: str
    loan: Optional[Loan] = None
    events: List[Dict[str, Any]] = field(default_factory=list)


def _record(user, tipo: str, valor: int, detalhe: str, now: datetime) -> None:
    user.transacoes = (list(user.transacoes) + [{
        "tipo": tipo, "valor": int(valor), "detalhe": detalhe,
        "saldo_depois": int(user.saldo),
        "timestamp": now.astimezone(timezone.utc).isoformat(),
    }])[-200:]


class LoanService:
    def __init__(self, storage, clock: Optional[Callable[[], datetime]] = None,
                 max_interest_percent: Optional[Callable[[], int]] = None,
                 default_interest_percent: int = _config.LOAN_DEFAULT_INTEREST_PERCENT,
                 term_days: int = _config.LOAN_TERM_DAYS,
                 offer_ttl_hours: int = _config.LOAN_OFFER_TTL_HOURS,
                 max_active_per_creditor: int = _config.LOAN_MAX_ACTIVE_PER_CREDITOR,
                 max_principal: int = _config.LOAN_MAX_PRINCIPAL,
                 min_principal: int = _config.LOAN_MIN_PRINCIPAL):
        self.repo = LoanRepository(storage)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._max_interest = max_interest_percent or (
            lambda: _config.LOAN_MAX_INTEREST_PERCENT)
        self.default_interest_percent = int(default_interest_percent)
        self.term_days = int(term_days)
        self.offer_ttl = timedelta(hours=int(offer_ttl_hours))
        self.max_active_per_creditor = int(max_active_per_creditor)
        self.max_principal = int(max_principal)
        self.min_principal = int(min_principal)

    # ---------- infra ----------
    @property
    def available(self) -> bool:
        return self.repo.available

    def _now(self, now: Optional[datetime] = None) -> datetime:
        moment = now if now is not None else self._clock()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc)

    def interest_cap(self) -> int:
        try:
            cap = int(self._max_interest())
        except Exception:
            cap = _config.LOAN_MAX_INTEREST_PERCENT
        return max(0, min(30, cap))

    @staticmethod
    def _expire_offers(loans: List[Loan], now: datetime) -> None:
        for loan in loans:
            if loan.is_offer_expired(now):
                loan.status = STATUS_EXPIRED
                loan.closed_at = now

    def _settle(self, users, loan: Loan, amount: int, now: datetime,
                tipo: str) -> Dict[str, Any]:
        """Move ``amount`` do devedor (saldo, depois cofre) p/ o credor."""
        debtor = users[loan.debtor_id]
        creditor = users[loan.creditor_id]
        from_saldo = min(debtor.saldo, amount)
        from_cofre = amount - from_saldo
        debtor.saldo -= from_saldo
        debtor.cofre -= from_cofre
        creditor.saldo += amount
        loan.paid_amount += amount
        if loan.remaining <= 0:
            loan.status = STATUS_PAID
            loan.closed_at = now
        detalhe = f"empréstimo {loan.id}"
        _record(debtor, tipo, -amount, detalhe, now)
        _record(creditor, tipo, amount, detalhe, now)
        return {"loan_id": loan.id, "creditor_id": loan.creditor_id,
                "debtor_id": loan.debtor_id, "amount": amount,
                "remaining": loan.remaining, "paid_off": loan.remaining <= 0}

    def _auto_debit_in(self, users, loans, now: datetime) -> List[Dict[str, Any]]:
        """Débito automático: saldo alcançou o restante -> debita tudo."""
        events = []
        for loan in loans:
            if loan.status != STATUS_ACTIVE or loan.remaining <= 0:
                continue
            debtor = users.get(loan.debtor_id)
            if debtor is None or loan.creditor_id not in users:
                continue
            if debtor.saldo >= loan.remaining or (
                    loan.is_overdue(now)
                    and debtor.saldo + debtor.cofre >= loan.remaining):
                events.append(self._settle(
                    users, loan, loan.remaining, now, "emprestimo_debito_automatico"))
        return events

    # ---------- consultas ----------
    def loans_for(self, user_id: int, now: Optional[datetime] = None) -> List[Loan]:
        if not self.available:
            return []
        moment = self._now(now)
        loans = [l for l in self.repo.load_loans()
                 if user_id in (l.creditor_id, l.debtor_id)]
        for loan in loans:  # expiração só na leitura, sem gravar
            if loan.is_offer_expired(moment):
                loan.status = STATUS_EXPIRED
        return sorted(loans, key=lambda l: (l.created_at or moment), reverse=True)

    def active_debt(self, user_id: int) -> Optional[Loan]:
        for loan in self.loans_for(user_id):
            if loan.debtor_id == user_id and loan.status == STATUS_ACTIVE:
                return loan
        return None

    def has_active_debt(self, user_id: int) -> bool:
        return self.active_debt(user_id) is not None

    def has_overdue_debt(self, user_id: int,
                         now: Optional[datetime] = None) -> bool:
        loan = self.active_debt(user_id)
        return bool(loan and loan.is_overdue(self._now(now)))

    def debts_by_user(self) -> Dict[int, int]:
        """Restante devido por devedor (ranking líquido)."""
        out: Dict[int, int] = {}
        if not self.available:
            return out
        for loan in self.repo.load_loans():
            if loan.status == STATUS_ACTIVE and loan.remaining > 0:
                out[loan.debtor_id] = out.get(loan.debtor_id, 0) + loan.remaining
        return out

    def format_loans(self, user_id: int, now: Optional[datetime] = None) -> str:
        moment = self._now(now)
        loans = [l for l in self.loans_for(user_id, moment)
                 if l.status in (STATUS_PENDING, STATUS_ACTIVE)]
        if not loans:
            return ("💸 Nenhum empréstimo pendente ou ativo. "
                    "Oferecer: /emprestar <valor> @usuario [juros%]")
        lines = ["💸 Seus empréstimos (moedas virtuais):"]
        for loan in loans:
            if loan.status == STATUS_PENDING:
                papel = "você ofereceu" if loan.creditor_id == user_id else "ofereceram p/ você"
                outro = loan.debtor_id if loan.creditor_id == user_id else loan.creditor_id
                lines.append(
                    f"- {loan.id} [{papel}] principal {loan.principal}, "
                    f"juros {loan.interest_percent}% -> devido {loan.total_due} "
                    f"(outro: user_id {outro}; expira em 24h da oferta)")
            else:
                papel = "você emprestou" if loan.creditor_id == user_id else "você deve"
                outro = loan.debtor_id if loan.creditor_id == user_id else loan.creditor_id
                venc = loan.due_at.strftime("%d/%m") if loan.due_at else "?"
                estado = "VENCIDO" if loan.is_overdue(moment) else f"vence {venc}"
                lines.append(
                    f"- {loan.id} [{papel}] restante {loan.remaining} de "
                    f"{loan.total_due} (principal {loan.principal} + "
                    f"{loan.interest_percent}% de juros; outro: user_id {outro}; {estado})")
        lines.append("Aceitar/recusar/pagar no privado: /aceitar_emprestimo, "
                     "/recusar_emprestimo, /pagar_emprestimo [valor]. "
                     "Débito automático quando o saldo alcançar o restante.")
        return "\n".join(lines)

    # ---------- oferta ----------
    def create_offer(self, creditor_id: int, debtor_id: int, amount: int,
                     interest_percent: Optional[int] = None,
                     now: Optional[datetime] = None) -> LoanResult:
        if not self.available:
            return LoanResult(False, "Empréstimos indisponíveis neste armazenamento.")
        moment = self._now(now)
        percent = (self.default_interest_percent if interest_percent is None
                   else interest_percent)
        if creditor_id == debtor_id:
            return LoanResult(False, "Você não pode emprestar para si mesmo.")
        if not isinstance(amount, int) or isinstance(amount, bool) \
                or not self.min_principal <= amount <= self.max_principal:
            return LoanResult(False, f"Valor do empréstimo: entre "
                              f"{self.min_principal} e {self.max_principal} moedas.")
        cap = self.interest_cap()
        if not isinstance(percent, int) or isinstance(percent, bool) \
                or not 0 <= percent <= cap:
            return LoanResult(False, f"Juros: inteiro entre 0% e {cap}% "
                              f"(padrão {self.default_interest_percent}%).")

        def _fn(users, loans):
            self._expire_offers(loans, moment)
            creditor, debtor = users.get(creditor_id), users.get(debtor_id)
            if creditor is None or debtor is None:
                return LoanResult(False, "Jogador não encontrado neste grupo.")
            if creditor.group_id is None or str(creditor.group_id) != str(debtor.group_id):
                return LoanResult(False, "Empréstimo só entre jogadores do mesmo grupo.")
            if creditor.banned or debtor.banned:
                return LoanResult(False, "Jogador banido não participa de empréstimo.")
            if creditor.saldo < amount:
                return LoanResult(False, f"Saldo insuficiente para emprestar "
                                  f"{amount} (seu saldo: {creditor.saldo}).")
            if any(l.debtor_id == creditor_id and l.status == STATUS_ACTIVE
                   for l in loans):
                return LoanResult(False, "Você tem empréstimo ativo como devedor: "
                                  "quite antes de emprestar.")
            if any(l.debtor_id == debtor_id and l.status == STATUS_ACTIVE
                   for l in loans):
                return LoanResult(False, "Essa pessoa já tem um empréstimo ativo "
                                  "(um por devedor).")
            active_creditor = [l for l in loans if l.creditor_id == creditor_id
                               and l.status == STATUS_ACTIVE]
            if len(active_creditor) >= self.max_active_per_creditor:
                return LoanResult(False, f"Teto de {self.max_active_per_creditor} "
                                  "empréstimos ativos por credor atingido.")
            pending = [l for l in loans if l.creditor_id == creditor_id
                       and l.status == STATUS_PENDING]
            if len(pending) >= MAX_PENDING_PER_CREDITOR:
                return LoanResult(False, "Muitas ofertas pendentes suas; "
                                  "aguarde aceitarem/expirarem (24h).")
            if any(l.debtor_id == debtor_id for l in pending):
                return LoanResult(False, "Você já tem uma oferta pendente para "
                                  "essa pessoa.")
            loan = Loan.new_offer(creditor_id, debtor_id, creditor.group_id,
                                  amount, percent, moment, self.offer_ttl)
            loans.append(loan)
            return LoanResult(True,
                              f"💸 Oferta {loan.id}: emprestar {amount} moedas a "
                              f"{debtor.user_name or debtor_id} com {percent}% de "
                              f"juros (devido total {loan.total_due}, vencimento "
                              f"{self.term_days} dias após aceitar, débito "
                              "automático quando o saldo alcançar o restante). "
                              "O devedor aceita/recusa no privado do bot "
                              "(/aceitar_emprestimo). Oferta expira em 24h.",
                              loan=loan)
        return self.repo.transact(_fn)

    # ---------- aceitar / recusar ----------
    def _find_pending(self, loans, debtor_id, loan_id):
        pending = [l for l in loans if l.status == STATUS_PENDING
                   and (l.debtor_id == debtor_id or l.creditor_id == debtor_id)]
        if loan_id:
            for loan in pending:
                if loan.id.lower() == str(loan_id).strip().lower():
                    return loan, None
            return None, f"Oferta {loan_id} não encontrada (pode ter expirado)."
        mine = [l for l in pending if l.debtor_id == debtor_id]
        if len(mine) == 1:
            return mine[0], None
        if not mine:
            return None, "Nenhuma oferta de empréstimo pendente para você."
        return None, ("Você tem várias ofertas; informe o código: "
                      "/aceitar_emprestimo <código> (veja /emprestimos).")

    def accept(self, debtor_id: int, loan_id: Optional[str] = None,
               now: Optional[datetime] = None) -> LoanResult:
        if not self.available:
            return LoanResult(False, "Empréstimos indisponíveis neste armazenamento.")
        moment = self._now(now)

        def _fn(users, loans):
            self._expire_offers(loans, moment)
            loan, error = self._find_pending(loans, debtor_id, loan_id)
            if loan is None:
                return LoanResult(False, error)
            if loan.debtor_id != debtor_id:
                return LoanResult(False, "Só o devedor pode aceitar a oferta.")
            creditor, debtor = users.get(loan.creditor_id), users.get(debtor_id)
            if creditor is None or debtor is None:
                return LoanResult(False, "Jogador não encontrado.")
            if any(l.debtor_id == debtor_id and l.status == STATUS_ACTIVE
                   for l in loans):
                return LoanResult(False, "Você já tem um empréstimo ativo "
                                  "(um por devedor). Quite antes de aceitar outro.")
            if creditor.saldo < loan.principal:
                return LoanResult(False, "O credor não tem mais saldo para "
                                  "esse empréstimo. Oferta mantida até expirar.")
            creditor.saldo -= loan.principal
            debtor.saldo += loan.principal
            loan.status = STATUS_ACTIVE
            loan.accepted_at = moment
            loan.due_at = moment + timedelta(days=self.term_days)
            _record(creditor, "emprestimo_concedido", -loan.principal,
                    f"empréstimo {loan.id}", moment)
            _record(debtor, "emprestimo_recebido", loan.principal,
                    f"empréstimo {loan.id}", moment)
            events = self._auto_debit_in(users, loans, moment)
            msg = (f"💸 Empréstimo {loan.id} aceito: +{loan.principal} moedas. "
                   f"Devido total {loan.total_due} "
                   f"(juros {loan.interest_percent}%), vencimento em "
                   f"{self.term_days} dias. Assim que seu saldo alcançar o "
                   "restante, o débito é automático.")
            if loan.status == STATUS_PAID:
                msg += " Seu saldo já alcançava o total: débito automático feito e dívida quitada."
            return LoanResult(True, msg, loan=loan, events=events)
        return self.repo.transact(_fn)

    def refuse(self, user_id: int, loan_id: Optional[str] = None,
               now: Optional[datetime] = None) -> LoanResult:
        if not self.available:
            return LoanResult(False, "Empréstimos indisponíveis neste armazenamento.")
        moment = self._now(now)

        def _fn(users, loans):
            self._expire_offers(loans, moment)
            loan, error = self._find_pending(loans, user_id, loan_id)
            if loan is None:
                # Credor cancelando a própria oferta sem código.
                mine = [l for l in loans if l.status == STATUS_PENDING
                        and l.creditor_id == user_id]
                if not loan_id and len(mine) == 1:
                    loan = mine[0]
                else:
                    return LoanResult(False, error)
            loan.status = STATUS_REFUSED
            loan.closed_at = moment
            quem = "devedor recusou" if loan.debtor_id == user_id else "credor cancelou"
            return LoanResult(True, f"Oferta {loan.id} encerrada ({quem}). "
                              "Nenhuma moeda mudou de mãos.", loan=loan)
        return self.repo.transact(_fn)

    # ---------- pagamento manual + débito automático ----------
    def pay(self, debtor_id: int, amount: Optional[int] = None,
            now: Optional[datetime] = None) -> LoanResult:
        if not self.available:
            return LoanResult(False, "Empréstimos indisponíveis neste armazenamento.")
        moment = self._now(now)

        def _fn(users, loans):
            loan = next((l for l in loans if l.debtor_id == debtor_id
                         and l.status == STATUS_ACTIVE), None)
            if loan is None:
                return LoanResult(False, "Você não tem empréstimo ativo para pagar.")
            debtor = users.get(debtor_id)
            if debtor is None or loan.creditor_id not in users:
                return LoanResult(False, "Jogador não encontrado.")
            pay_amount = loan.remaining if amount is None else amount
            if not isinstance(pay_amount, int) or isinstance(pay_amount, bool) \
                    or pay_amount <= 0:
                return LoanResult(False, "Valor de pagamento inválido.")
            pay_amount = min(pay_amount, loan.remaining)
            if debtor.saldo + debtor.cofre < pay_amount:
                return LoanResult(False, f"Saldo+cofre insuficiente: "
                                  f"{debtor.saldo + debtor.cofre} < {pay_amount}.")
            event = self._settle(users, loan, pay_amount, moment,
                                 "emprestimo_pagamento")
            msg = (f"💸 Pagamento de {pay_amount} moedas do empréstimo "
                   f"{loan.id}. Restante: {loan.remaining}.")
            if loan.remaining <= 0:
                msg += " Dívida quitada! 🎉"
            return LoanResult(True, msg, loan=loan, events=[event])
        return self.repo.transact(_fn)

    def auto_debit_all(self, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Varre dívidas ativas e debita quem já alcança o restante.

        Idempotente: rodar de novo sem mudança de saldo não debita nada.
        """
        if not self.available:
            return []
        moment = self._now(now)
        captured: List[Dict[str, Any]] = []

        def _fn(users, loans):
            self._expire_offers(loans, moment)
            captured.extend(self._auto_debit_in(users, loans, moment))
            return captured
        self.repo.transact(_fn)
        return captured
