"""Loja do Battle Royale (moeda virtual) — Frente 10.

Regras:
- Catálogo fechado; preço sempre do servidor (nunca do cliente).
- Compra em 2 etapas: ``prepare_purchase`` (cotação + token, sem mutação)
  -> ``confirm_purchase`` (debita e entrega junto) / ``cancel_purchase``.
  ``buy_shield`` é o comando explícito legado (/comprar_escudo <qtd>),
  mas SEM compra parcial silenciosa: ou entrega tudo, ou nada.
- Saldo insuficiente / quantidade inválida / teto / item único já possuído:
  erro estruturado e ZERO mutação (saldo, inventário e histórico intactos).
- Histórico de transações e inventário ficam no próprio ``user`` via
  atributos ``transacoes``/``inventario`` (criados se ausentes, para não
  exigir mudança em models.py; ver campos propostos na entrega).
- ``recharge_balance`` gratuito DESATIVADO: moeda só entra por pagamento
  confirmado (payments) ou prêmio do jogo — nunca do nada.
- Relógio injetável (``clock``) para testes determinísticos.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

try:  # preços/tetos existentes; fallback mantém o módulo testável isolado
    from battle_royale.core.config import SHIELD_PRICE, MAX_SHIELDS
except Exception:  # pragma: no cover
    SHIELD_PRICE, MAX_SHIELDS = 50, 3

MAX_QTY_PER_PURCHASE = 10
CONFIRM_TTL_SECONDS = 120
MAX_ROUBOS = 10          # teto de chances de roubo acumuladas
MAX_AMULETOS = 3


@dataclass(frozen=True)
class Item:
    id: str
    nome: str
    preco: int               # moedas virtuais, por unidade
    descricao: str
    max_total: Optional[int]  # teto possuído (None = sem teto além da qtd/compra)
    unico: bool = False       # cosmético: no máximo 1


CATALOG: Dict[str, Item] = {
    "escudo": Item("escudo", "Escudo", int(SHIELD_PRICE),
                   "Bloqueia 1 tentativa de roubo (consome 1).", int(MAX_SHIELDS)),
    "reset_ataques": Item("reset_ataques", "Reset de ataques", 100,
                          "Repõe suas chances de ataque do dia (teto: 2 resets/dia).", None),
    "participacao_extra": Item("participacao_extra", "Participação extra no sorteio", 30,
                               "+1 participação no sorteio de hoje (teto: 2 extras/dia).", None),
    "amuleto": Item("amuleto", "Amuleto da sorte", 80,
                    "Bloqueia 1 roubo quando você está sem escudo (consome 1, sem perda de moedas).",
                    MAX_AMULETOS),
    "titulo_dourado": Item("titulo_dourado", "Título dourado (cosmético)", 200,
                           "Cosmético único exibido no perfil/ranking.", 1, unico=True),
    "moldura_neon": Item("moldura_neon", "Moldura neon (cosmético)", 150,
                         "Cosmético único exibido no perfil/ranking.", 1, unico=True),
}
ALIASES = {"shield": "escudo"}  # sem chance_extra: ataques são 5/dia p/ todos


@dataclass
class Transaction:
    id: str
    user_id: int
    item_id: str
    quantidade: int
    preco_unitario: int
    total: int
    saldo_antes: int
    saldo_depois: int
    timestamp: str           # ISO-8601 (relógio injetável)
    tipo: str = "compra"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ShopResult:
    ok: bool
    code: str                # ok|invalid_quantity|unknown_item|insufficient_balance|
                             # cap_exceeded|already_owned|pending_not_found|
                             # pending_expired|pending_wrong_user|recharge_disabled
    message: str
    item: Optional[Item] = None
    quantidade: int = 0
    total: int = 0
    token: Optional[str] = None        # presente só na etapa 1
    expires_at: Optional[str] = None
    transaction: Optional[Transaction] = None


@dataclass
class _Pending:
    user_id: int
    item_id: str
    quantidade: int
    total: int
    expires_at: datetime


def _now_default() -> datetime:
    return datetime.now(timezone.utc)


class ShopService:
    def __init__(self, clock: Callable[[], datetime] = _now_default,
                 catalog: Optional[Dict[str, Item]] = None,
                 confirm_ttl_seconds: int = CONFIRM_TTL_SECONDS) -> None:
        self._clock = clock
        self.catalog = dict(catalog or CATALOG)
        self._ttl = timedelta(seconds=confirm_ttl_seconds)
        self._pending: Dict[str, _Pending] = {}
        # Tetos diários dos resets compráveis (admin pode ajustar).
        self.attacks_reset_cap = 2
        self.raffle_extra_cap = 2
        self.attacks_per_day = 5

    # ---- leitura -------------------------------------------------------
    def list_catalog(self) -> List[Item]:
        return list(self.catalog.values())

    def set_price(self, item_id: str, price: int) -> bool:
        item = self.catalog.get(item_id)
        if item is None or type(price) is not int or price <= 0:
            return False
        from dataclasses import replace as _replace
        self.catalog[item_id] = _replace(item, preco=price)
        return True

    def catalog_text(self) -> str:
        lines = ["🛒 Loja (moedas virtuais):"]
        for it in self.catalog.values():
            teto = f" (máx. {it.max_total})" if it.max_total else ""
            lines.append(f"- {it.id}: {it.nome} — {it.preco} moedas{teto}. {it.descricao}")
        lines.append("Comprar: /comprar <item> <quantidade> e depois confirme.")
        return "\n".join(lines)

    @staticmethod
    def _inventario(user) -> Dict[str, int]:
        inv = getattr(user, "inventario", None)
        if not isinstance(inv, dict):
            inv = {}
            try:
                user.inventario = inv
            except Exception:
                pass
        return inv

    @staticmethod
    def _transacoes(user) -> List[dict]:
        txs = getattr(user, "transacoes", None)
        if not isinstance(txs, list):
            txs = []
            try:
                user.transacoes = txs
            except Exception:
                pass
        return txs

    def owned(self, user, item_id: str) -> int:
        if item_id == "escudo":
            return int(getattr(user, "escudo", 0))
        return int(self._inventario(user).get(item_id, 0))

    def inventory(self, user) -> Dict[str, int]:
        """Inventário possuído (escudo vem de user.escudo, fonte única)."""
        inv = {k: int(v) for k, v in self._inventario(user).items() if int(v) > 0}
        if int(getattr(user, "escudo", 0)) > 0:
            inv["escudo"] = int(user.escudo)
        return inv

    def inventory_text(self, user) -> str:
        inv = self.inventory(user)
        if not inv:
            return "🎒 Inventário vazio."
        lines = ["🎒 Inventário:"]
        for item_id, qtd in sorted(inv.items()):
            nome = self.catalog[item_id].nome if item_id in self.catalog else item_id
            lines.append(f"- {nome} ({item_id}): {qtd}")
        return "\n".join(lines)

    def history(self, user, limit: int = 20) -> List[dict]:
        txs = self._transacoes(user)
        return list(txs[-max(0, int(limit)):]) if limit else list(txs)

    def history_text(self, user, limit: int = 10) -> str:
        txs = self.history(user, limit)
        if not txs:
            return "🧾 Nenhuma compra registrada."
        lines = ["🧾 Histórico de compras:"]
        for t in txs:
            lines.append(
                f"- {t['timestamp']} {t['item_id']} x{t['quantidade']} "
                f"= {t['total']} moedas (saldo {t['saldo_antes']} → {t['saldo_depois']})")
        return "\n".join(lines)

    # ---- validação (sem mutação) --------------------------------------
    def _resolve(self, item_id) -> Optional[Item]:
        if not isinstance(item_id, str):
            return None
        key = ALIASES.get(item_id.strip().lower(), item_id.strip().lower())
        return self.catalog.get(key)

    def _validate(self, user, item_id, quantity) -> Tuple[Optional[Item], Optional[ShopResult]]:
        item = self._resolve(item_id)
        if item is None:
            return None, ShopResult(False, "unknown_item",
                                    f"Item desconhecido: {item_id!r}. Veja /loja.")
        if isinstance(quantity, bool) or not isinstance(quantity, int) \
                or quantity <= 0 or quantity > MAX_QTY_PER_PURCHASE:
            return None, ShopResult(
                False, "invalid_quantity",
                f"Quantidade inválida: informe um inteiro de 1 a {MAX_QTY_PER_PURCHASE}.",
                item=item)
        if item.unico and self.owned(user, item.id) >= 1:
            return None, ShopResult(False, "already_owned",
                                    f"Você já possui {item.nome} (item único).", item=item)
        if item.unico and quantity > 1:
            return None, ShopResult(False, "invalid_quantity",
                                    f"{item.nome} é único: quantidade máxima 1.", item=item)
        if item.max_total is not None and self.owned(user, item.id) + quantity > item.max_total:
            return None, ShopResult(
                False, "cap_exceeded",
                f"Teto de {item.nome}: máximo {item.max_total}, você tem "
                f"{self.owned(user, item.id)} e pediu {quantity}. Nada foi comprado "
                f"(sem compra parcial).", item=item, quantidade=quantity)
        today = self._clock().date().isoformat()
        if item.id == "reset_ataques":
            used = int(getattr(user, "reset_ataques_hoje", 0)) \
                if getattr(user, "reset_ataques_data", None) == today else 0
            if used + quantity > self.attacks_reset_cap:
                return None, ShopResult(False, "daily_cap",
                    f"Teto diário: no máximo {self.attacks_reset_cap} reset(s) de "
                    "ataques por dia. Nada foi comprado.", item=item, quantidade=quantity)
        if item.id == "participacao_extra":
            used = int(getattr(user, "sorteio_extras_hoje", 0)) \
                if getattr(user, "sorteio_extras_data", None) == today else 0
            if used + quantity > self.raffle_extra_cap:
                return None, ShopResult(False, "daily_cap",
                    f"Teto diário: no máximo {self.raffle_extra_cap} participações "
                    "extras no sorteio por dia. Nada foi comprado.",
                    item=item, quantidade=quantity)
        total = item.preco * quantity
        if int(getattr(user, "saldo", 0)) < total:
            return None, ShopResult(
                False, "insufficient_balance",
                f"Saldo insuficiente: {quantity}× {item.nome} custa {total} moedas, "
                f"você tem {int(getattr(user, 'saldo', 0))}. Nada foi debitado.",
                item=item, quantidade=quantity, total=total)
        return item, None

    # ---- compra em 2 etapas -------------------------------------------
    def prepare_purchase(self, user, item_id, quantity: int = 1) -> ShopResult:
        """Etapa 1: cota e gera token. NÃO debita nem entrega nada."""
        item, err = self._validate(user, item_id, quantity)
        if err:
            return err
        total = item.preco * quantity
        expires = self._clock() + self._ttl
        token = uuid.uuid4().hex
        self._pending[token] = _Pending(int(user.user_id), item.id, quantity, total, expires)
        return ShopResult(
            True, "ok",
            f"Confirmar compra: {quantity}× {item.nome} por {total} moedas? "
            f"Saldo {int(user.saldo)} → {int(user.saldo) - total}. "
            f"Confirme em até {int(self._ttl.total_seconds())}s.",
            item=item, quantidade=quantity, total=total, token=token,
            expires_at=expires.isoformat())

    def confirm_purchase(self, user, token: str) -> ShopResult:
        """Etapa 2: revalida no estado atual e só então debita+entrega junto."""
        pending = self._pending.get(token) if isinstance(token, str) else None
        if pending is None:
            return ShopResult(False, "pending_not_found",
                              "Confirmação inválida ou já utilizada. Refaça /comprar.")
        if pending.user_id != int(user.user_id):
            # Não consome: outro jogador não pode queimar a confirmação do dono.
            return ShopResult(False, "pending_wrong_user",
                              "Esta confirmação pertence a outro jogador.")
        del self._pending[token]
        if self._clock() > pending.expires_at:
            return ShopResult(False, "pending_expired",
                              "Confirmação expirada. Refaça /comprar.")
        # Estado pode ter mudado entre as etapas: revalidar tudo.
        item, err = self._validate(user, pending.item_id, pending.quantidade)
        if err:
            return err
        return self._execute(user, item, pending.quantidade)

    def cancel_purchase(self, user, token: str) -> ShopResult:
        pending = self._pending.pop(token, None) if isinstance(token, str) else None
        if pending is None or pending.user_id != int(user.user_id):
            return ShopResult(False, "pending_not_found", "Nada pendente para cancelar.")
        return ShopResult(True, "ok", "Compra cancelada. Nada foi debitado.",
                          item=self.catalog.get(pending.item_id),
                          quantidade=pending.quantidade, total=pending.total)

    def buy(self, user, item_id, quantity: int = 1) -> ShopResult:
        """Atalho explícito (comando direto já é a confirmação). Sem parcial."""
        item, err = self._validate(user, item_id, quantity)
        if err:
            return err
        return self._execute(user, item, quantity)

    def _execute(self, user, item: Item, quantity: int) -> ShopResult:
        total = item.preco * quantity
        saldo_antes = int(user.saldo)
        # Ponto único de mutação: moeda sai e item entra na mesma operação,
        # depois de TODA a validação. Histórico registra antes/depois.
        user.saldo = saldo_antes - total
        today = self._clock().date().isoformat()
        if item.id == "escudo":
            user.escudo = int(user.escudo) + quantity
        elif item.id == "reset_ataques":
            if getattr(user, "reset_ataques_data", None) != today:
                user.reset_ataques_data, user.reset_ataques_hoje = today, 0
            user.reset_ataques_hoje += quantity
            user.roubos = self.attacks_per_day
        elif item.id == "participacao_extra":
            if getattr(user, "sorteio_extras_data", None) != today:
                user.sorteio_extras_data, user.sorteio_extras_hoje = today, 0
            user.sorteio_extras_hoje += quantity
            user.sorteio_extras = int(getattr(user, "sorteio_extras", 0)) + quantity
        else:
            inv = self._inventario(user)
            inv[item.id] = int(inv.get(item.id, 0)) + quantity
        tx = Transaction(
            id=uuid.uuid4().hex, user_id=int(user.user_id), item_id=item.id,
            quantidade=quantity, preco_unitario=item.preco, total=total,
            saldo_antes=saldo_antes, saldo_depois=int(user.saldo),
            timestamp=self._clock().isoformat())
        self._transacoes(user).append(tx.to_dict())
        return ShopResult(
            True, "ok",
            f"Compra realizada: +{quantity} {item.nome} por {total} moedas. "
            f"Saldo restante: {int(user.saldo)}.",
            item=item, quantidade=quantity, total=total, transaction=tx)

    # ---- compatibilidade com handlers atuais ---------------------------
    def buy_shield(self, user, quantity: int):
        """Legado /comprar_escudo <qtd>: comando explícito, sem parcial."""
        result = self.buy(user, "escudo", quantity)
        return user, result.message

    def recharge_balance(self, user, amount: int):
        """DESATIVADO: recarga gratuita criava moeda do nada. Sem mutação."""
        return user, ("Recarga desativada. Moedas são virtuais e entram apenas "
                      "jogando: boas-vindas, sorteio diário, roleta e resgate.")
