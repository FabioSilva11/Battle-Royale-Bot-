"""Administrador (frente 11) — Battle Royale Bot, moeda virtual.

Autonomia: este módulo NÃO importa shop/handlers/models/storage/config
(evita acoplar e evita carregar segredos). Integração é por injeção:

- ``ADMIN_IDS``: injetado no construtor ou lido da env ``ADMIN_IDS``
  (ex.: ``"111,222"``). Vazio/ausente = nenhum admin (fail-closed).
- Tesouro virtual: recebe a taxa de 10% pelo contrato da frente 14,
  ``credit_tax(valor)``, onde ``valor`` JÁ é o montante da taxa
  (10% calculado por quem cobra). Para quem preferir passar o valor
  bruto da transação, há ``credit_tax_from(valor_bruto)``, que credita
  ``floor(10%)`` e devolve o montante creditado.
- Preços: tabela própria (``escudo`` começa em 50, espelhando o padrão
  atual da loja); a loja deve passar a ler ``get_price("escudo")`` —
  proposta de integração, sem editar shop.py aqui.
- Banimento: conjunto próprio; handlers devem consultar ``is_banned``.
- Relatório: jogadores/moedas vêm de ``users_provider`` injetado
  (callable sem args) ou do argumento ``users`` de ``report``; aceita
  mapping id->usuário, iterável de objetos com ``.saldo`` ou de dicts
  com ``"saldo"`` (compatível com models.User/storage sem importá-los).
- Auditoria: TODA ação de admin (inclusive tentativas inválidas de um
  admin) gera registro {quando, quem, acao, alvo, antes, depois,
  resultado, detalhe}. Não-admin é recusado SEM nenhum efeito —
  nem registro de auditoria, nem mudança de estado.
  ``credit_tax`` também é auditado, com quem="sistema:taxa", para o
  tesouro ser reconciliável.

Relógio injetável (``clock``: callable -> datetime) p/ testes.
Persistência: ``to_state()``/``from_state()`` (dict JSON-serializável);
onde gravar é proposta no relatório da frente, não feito aqui.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple

TAX_RATE_PERCENT = 10
DEFAULT_PRICES: Dict[str, int] = {"escudo": 50}
SISTEMA_TAXA = "sistema:taxa"


def parse_admin_ids(raw: Optional[str]) -> frozenset:
    """'111, 222;333' -> {111, 222, 333}; inválidos são ignorados."""
    if not raw:
        return frozenset()
    ids = set()
    for part in str(raw).replace(";", ",").replace(" ", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ids.add(int(part))
        except ValueError:
            continue
    return frozenset(ids)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


class AdminService:
    def __init__(
        self,
        admin_ids: Optional[Iterable[int]] = None,
        *,
        clock: Optional[Callable[[], datetime]] = None,
        prices: Optional[Mapping[str, int]] = None,
        treasury: int = 0,
        banned: Optional[Iterable[int]] = None,
        audit: Optional[Iterable[Dict[str, Any]]] = None,
        users_provider: Optional[Callable[[], Any]] = None,
        robbery_success_percent: int = 50,
        shield_break_percent: int = 20,
        attacks_per_day: int = 5,
        attacks_reset_cap: int = 2,
        raffle_extra_cap: int = 2,
        loan_max_interest_percent: int = 30,
    ) -> None:
        if admin_ids is None:
            admin_ids = parse_admin_ids(os.getenv("ADMIN_IDS"))
        self._admin_ids = frozenset(int(a) for a in admin_ids)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._prices: Dict[str, int] = dict(DEFAULT_PRICES)
        if prices:
            for k, v in prices.items():
                if _is_int(v) and v > 0:
                    self._prices[str(k).strip().lower()] = v
        if not _is_int(treasury) or treasury < 0:
            raise ValueError("tesouro inicial deve ser inteiro >= 0")
        self._treasury = treasury
        self._banned = {int(b) for b in (banned or [])}
        self._audit = [dict(e) for e in (audit or [])]
        self._users_provider = users_provider
        self._robbery_success_percent = (
            robbery_success_percent if _is_int(robbery_success_percent)
            and 10 <= robbery_success_percent <= 90 else 50)
        self._shield_break_percent = (
            shield_break_percent if _is_int(shield_break_percent)
            and 5 <= shield_break_percent <= 80 else 20)
        self._attacks_per_day = (
            attacks_per_day if _is_int(attacks_per_day)
            and 1 <= attacks_per_day <= 20 else 5)
        self._attacks_reset_cap = (
            attacks_reset_cap if _is_int(attacks_reset_cap)
            and 0 <= attacks_reset_cap <= 3 else 2)
        self._raffle_extra_cap = (
            raffle_extra_cap if _is_int(raffle_extra_cap)
            and 0 <= raffle_extra_cap <= 5 else 2)
        self._loan_max_interest_percent = (
            loan_max_interest_percent if _is_int(loan_max_interest_percent)
            and 0 <= loan_max_interest_percent <= 30 else 30)

    # ---------- autorização ----------
    def is_admin(self, user_id: Any) -> bool:
        return _is_int(user_id) and user_id in self._admin_ids

    @property
    def admin_ids(self) -> frozenset:
        return self._admin_ids

    # ---------- auditoria ----------
    def _now(self) -> str:
        return self._clock().isoformat()

    def _record(self, quem, acao, alvo, antes, depois, resultado, detalhe=""):
        self._audit.append({
            "quando": self._now(), "quem": quem, "acao": acao,
            "alvo": alvo, "antes": antes, "depois": depois,
            "resultado": resultado, "detalhe": detalhe,
        })

    def audit_entries(self, actor_id: int) -> Tuple[bool, Any]:
        """Leitura da auditoria também exige admin (e é auditada)."""
        if not self.is_admin(actor_id):
            return False, "Acesso negado: apenas administradores."
        entries = [dict(e) for e in self._audit]
        self._record(actor_id, "ler_auditoria", None, len(entries),
                     len(entries), "ok")
        return True, entries

    # ---------- tesouro (contrato frente 14) ----------
    @property
    def treasury(self) -> int:
        return self._treasury

    def credit_tax(self, valor: int) -> int:
        """Credita ``valor`` (montante da taxa de 10%, já calculado).

        Devolve o novo saldo do tesouro. Valor inválido levanta
        ValueError sem efeito (quem cobra não deve perder a taxa em
        silêncio nem creditar lixo)."""
        if not _is_int(valor) or valor < 0:
            raise ValueError("credit_tax: valor deve ser inteiro >= 0")
        antes = self._treasury
        self._treasury += valor
        self._record(SISTEMA_TAXA, "credit_tax", "tesouro", antes,
                     self._treasury, "ok", f"taxa={valor}")
        return self._treasury

    def credit_tax_from(self, valor_bruto: int) -> int:
        """Alternativa: recebe o bruto, credita floor(10%), devolve a taxa."""
        if not _is_int(valor_bruto) or valor_bruto < 0:
            raise ValueError("credit_tax_from: valor deve ser inteiro >= 0")
        taxa = valor_bruto * TAX_RATE_PERCENT // 100
        self.credit_tax(taxa)
        return taxa

    # ---------- probabilidade do roubo (nunca garantido) ----------
    @property
    def robbery_success_percent(self) -> int:
        return self._robbery_success_percent

    def set_robbery_success_percent(self, actor_id: int, percent: int):
        if not self.is_admin(actor_id):
            return False, "Acesso negado: apenas administradores."
        antes = self._robbery_success_percent
        if not _is_int(percent) or not 10 <= percent <= 90:
            self._record(actor_id, "probabilidade_roubo", None, antes, antes,
                         "erro", "fora_de_10_90")
            return False, "Probabilidade deve ser inteiro entre 10 e 90 (%). O roubo nunca é garantido."
        self._robbery_success_percent = percent
        self._record(actor_id, "probabilidade_roubo", None, antes, percent, "ok")
        return True, (f"Chance de sucesso do roubo sem escudo: {percent}% "
                      f"(falha: {100 - percent}%, com perda para o alvo).")

    @property
    def shield_break_percent(self) -> int:
        return self._shield_break_percent

    def set_shield_break_percent(self, actor_id: int, percent: int):
        if not self.is_admin(actor_id):
            return False, "Acesso negado: apenas administradores."
        antes = self._shield_break_percent
        if not _is_int(percent) or not 5 <= percent <= 80:
            self._record(actor_id, "quebra_escudo", None, antes, antes,
                         "erro", "fora_de_5_80")
            return False, "Probabilidade de quebrar escudo deve ser inteiro entre 5 e 80 (%)."
        self._shield_break_percent = percent
        self._record(actor_id, "quebra_escudo", None, antes, percent, "ok")
        return True, (f"Chance de quebrar o escudo e roubar: {percent}% "
                      f"(bloqueado: {100 - percent}%).")

    @property
    def attacks_per_day(self) -> int:
        return self._attacks_per_day

    def set_attacks_per_day(self, actor_id: int, value: int):
        if not self.is_admin(actor_id):
            return False, "Acesso negado: apenas administradores."
        antes = self._attacks_per_day
        if not _is_int(value) or not 1 <= value <= 20:
            self._record(actor_id, "ataques_dia", None, antes, antes, "erro", "fora_de_1_20")
            return False, "Ataques por dia deve ser inteiro entre 1 e 20 (padrão 5)."
        self._attacks_per_day = value
        self._record(actor_id, "ataques_dia", None, antes, value, "ok")
        return True, f"Ataques por dia: {value} para todo mundo, reset à meia-noite."

    @property
    def attacks_reset_cap(self) -> int:
        return self._attacks_reset_cap

    @property
    def raffle_extra_cap(self) -> int:
        return self._raffle_extra_cap

    @property
    def loan_max_interest_percent(self) -> int:
        return self._loan_max_interest_percent

    def set_loan_max_interest_percent(self, actor_id: int, percent: int):
        if not self.is_admin(actor_id):
            return False, "Acesso negado: apenas administradores."
        antes = self._loan_max_interest_percent
        if not _is_int(percent) or not 0 <= percent <= 30:
            self._record(actor_id, "juros_emprestimo", None, antes, antes,
                         "erro", "fora_de_0_30")
            return False, "Teto de juros do empréstimo: inteiro entre 0 e 30 (%)."
        self._loan_max_interest_percent = percent
        self._record(actor_id, "juros_emprestimo", None, antes, percent, "ok")
        return True, f"Teto de juros de empréstimo: {percent}% (juros simples, sem compor)."

    def set_daily_cap(self, actor_id: int, kind: str, value: int):
        if not self.is_admin(actor_id):
            return False, "Acesso negado: apenas administradores."
        limits = {"reset_ataques": (3, "_attacks_reset_cap"),
                  "participacao_extra": (5, "_raffle_extra_cap")}
        if kind not in limits or not _is_int(value) or not 0 <= value <= limits[kind][0]:
            return False, f"Teto inválido para {kind}."
        antes = getattr(self, limits[kind][1])
        setattr(self, limits[kind][1], value)
        self._record(actor_id, f"teto_{kind}", None, antes, value, "ok")
        return True, f"Teto diário de {kind}: {value}/dia."

    def spend_treasury(self, amount: int) -> int:
        """Financia prêmio (sorteio/roleta) pelo tesouro; devolve quanto saiu."""
        if not _is_int(amount) or amount <= 0:
            return 0
        paid = min(amount, self._treasury)
        self._treasury -= paid
        return paid

    # ---------- preços ----------
    @property
    def prices(self) -> Dict[str, int]:
        return dict(self._prices)

    def get_price(self, item: str) -> Optional[int]:
        return self._prices.get(str(item).strip().lower())

    def set_price(self, actor_id: int, item: str, price: int) -> Tuple[bool, str]:
        if not self.is_admin(actor_id):
            return False, "Acesso negado: apenas administradores."
        nome = str(item or "").strip().lower()
        antes = self._prices.get(nome)
        if not nome or not _is_int(price) or price <= 0:
            self._record(actor_id, "ajustar_preco", nome or None, antes,
                         antes, "erro", f"preco_invalido={price!r}")
            return False, "Preço inválido: informe item e inteiro > 0."
        self._prices[nome] = price
        self._record(actor_id, "ajustar_preco", nome, antes, price, "ok")
        return True, f"Preço de '{nome}': {antes} -> {price} moedas."

    # ---------- banimento ----------
    def is_banned(self, user_id: Any) -> bool:
        return _is_int(user_id) and user_id in self._banned

    @property
    def banned_ids(self) -> frozenset:
        return frozenset(self._banned)

    def ban(self, actor_id: int, user_id: int, motivo: str = "") -> Tuple[bool, str]:
        if not self.is_admin(actor_id):
            return False, "Acesso negado: apenas administradores."
        antes = self.is_banned(user_id)
        if not _is_int(user_id):
            self._record(actor_id, "banir", user_id, antes, antes,
                         "erro", "user_id_invalido")
            return False, "user_id inválido."
        if self.is_admin(user_id):
            self._record(actor_id, "banir", user_id, antes, antes,
                         "erro", "alvo_e_admin")
            return False, "Não é possível banir um administrador."
        self._banned.add(user_id)
        self._record(actor_id, "banir", user_id, antes, True, "ok",
                     str(motivo or ""))
        return True, f"Jogador {user_id} banido."

    def unban(self, actor_id: int, user_id: int) -> Tuple[bool, str]:
        if not self.is_admin(actor_id):
            return False, "Acesso negado: apenas administradores."
        antes = self.is_banned(user_id)
        if not _is_int(user_id):
            self._record(actor_id, "desbanir", user_id, antes, antes,
                         "erro", "user_id_invalido")
            return False, "user_id inválido."
        self._banned.discard(user_id)
        self._record(actor_id, "desbanir", user_id, antes, False, "ok")
        return True, f"Jogador {user_id} desbanido."

    # ---------- relatório ----------
    @staticmethod
    def _saldo_of(u: Any) -> int:
        v = u.get("saldo", 0) if isinstance(u, Mapping) else getattr(u, "saldo", 0)
        return v if _is_int(v) and v > 0 else 0

    def report(self, actor_id: int, users: Any = None) -> Tuple[bool, Any]:
        if not self.is_admin(actor_id):
            return False, "Acesso negado: apenas administradores."
        if users is None and self._users_provider is not None:
            users = self._users_provider()
        if users is None:
            lista = []
        elif isinstance(users, Mapping):
            lista = list(users.values())
        else:
            lista = list(users)
        circulacao = sum(self._saldo_of(u) for u in lista)
        dados = {
            "jogadores": len(lista),
            "moedas_em_circulacao": circulacao,
            "tesouro": self._treasury,
            "total": circulacao + self._treasury,
            "banidos": len(self._banned),
            "precos": dict(self._prices),
            "gerado_em": self._now(),
        }
        self._record(actor_id, "relatorio", None, None, None, "ok",
                     f"jogadores={dados['jogadores']} "
                     f"circulacao={circulacao} tesouro={self._treasury}")
        return True, dados

    def format_report(self, actor_id: int, users: Any = None) -> Tuple[bool, str]:
        ok, dados = self.report(actor_id, users)
        if not ok:
            return False, dados
        precos = ", ".join(f"{k}={v}" for k, v in sorted(dados["precos"].items()))
        return True, (
            "📊 Relatório do administrador\n"
            f"Jogadores: {dados['jogadores']}\n"
            f"Moedas em circulação: {dados['moedas_em_circulacao']}\n"
            f"Tesouro (taxas 10%): {dados['tesouro']}\n"
            f"Total: {dados['total']}\n"
            f"Banidos: {dados['banidos']}\n"
            f"Preços: {precos}"
        )

    # ---------- persistência (proposta: gravar to_state em JSON) ----------
    def to_state(self) -> Dict[str, Any]:
        return {
            "treasury": self._treasury,
            "prices": dict(self._prices),
            "banned": sorted(self._banned),
            "audit": [dict(e) for e in self._audit],
            "robbery_success_percent": self._robbery_success_percent,
            "shield_break_percent": self._shield_break_percent,
            "attacks_per_day": self._attacks_per_day,
            "attacks_reset_cap": self._attacks_reset_cap,
            "raffle_extra_cap": self._raffle_extra_cap,
            "loan_max_interest_percent": self._loan_max_interest_percent,
        }

    @classmethod
    def from_state(cls, state: Mapping[str, Any], **kw) -> "AdminService":
        return cls(
            treasury=int(state.get("treasury", 0)),
            prices=state.get("prices") or {},
            banned=state.get("banned") or [],
            audit=state.get("audit") or [],
            robbery_success_percent=state.get("robbery_success_percent", 50),
            shield_break_percent=state.get("shield_break_percent", 20),
            attacks_per_day=state.get("attacks_per_day", 5),
            attacks_reset_cap=state.get("attacks_reset_cap", 2),
            raffle_extra_cap=state.get("raffle_extra_cap", 2),
            loan_max_interest_percent=state.get("loan_max_interest_percent", 30),
            **kw,
        )
