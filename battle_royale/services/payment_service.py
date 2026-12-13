"""Pagamentos legados — DESATIVADOS (frente 15).

Historico do exploit corrigido aqui: o fluxo antigo
(/comprar_saldo + /verificar_pagamento) creditava moedas TODA vez que um
pagamento aprovado era verificado (sem registro de "ja creditado"), para
QUEM verificasse (sem vinculo pagamento -> dono: qualquer um verificava o
pagamento alheio e ficava com as moedas) e interpolava o payment_id cru na
URL da API (sem sanitizacao).

Politica atual: moeda do jogo NAO se compra com dinheiro real. So se ganha
jogando; compras internas (loja) usam moeda virtual. Portanto:

* Sem mock injetado, PaymentService e inerte: nao le token de config, nao
  faz rede (nenhum urlopen neste modulo) e nunca credita. Os handlers de
  compra respondem DISABLED_MESSAGE (ver trecho para a frente 16 abaixo).
* Com um `transport` local injetado (mock/fake, apenas para testes), o
  servico exercita o fluxo de forma idempotente e vinculada ao dono:
  - create_pix_payment registra payment_id -> (dono, valor, creditado=False);
  - credit_payment e o UNICO caminho que credita: exige dono == solicitante,
    status aprovado no mock, valor igual ao registrado (credita o valor
    registrado, nunca o que a "API" disser) e marca creditado ANTES de mexer
    no saldo, sob lock — segunda verificacao nao credita, terceiro nao
    credita (e a tentativa do terceiro nao consome o credito do dono);
  - payment_id desconhecido (nao criado/registrado aqui) nunca credita;
  - payment_id e validado por allowlist e citado (quote) antes de ir a
    qualquer caminho/URL.
* check_payment_status e apenas leitura: o segundo retorno ("autoriza
  credito") e SEMPRE False. Handler nenhum deve fazer `saldo += amount` a
  partir dele — era exatamente esse o exploit.

Trecho minimo para a frente 16 (handlers) — substituir os dois handlers de
pagamento em bot_handlers.py por respostas desativadas e remover a criacao
do servico:

    # PIX compra de saldo: DESATIVADO (frente 15). Moeda so se ganha jogando.
    from battle_royale.services.payment_service import DISABLED_MESSAGE

    @bot.message_handler(commands=['comprar_saldo', 'verificar_pagamento'])
    def pagamento_desativado_handler(message):
        bot.reply_to(message, DISABLED_MESSAGE)

  E remover de bot_handlers.py: `from payments import PaymentService`,
  `pay = PaymentService()`, os corpos antigos de comprar_saldo_handler e
  verificar_pagamento_handler (incl. o `u.saldo += amount`), e as linhas de
  ajuda que anunciam /comprar_saldo e /verificar_pagamento.
"""

import re
import threading
from typing import Callable, Dict, Optional, Tuple
from urllib.parse import quote

from battle_royale.domain.user import User

#: Compra de moeda com dinheiro real esta desativada. Nao e flag de ambiente:
#: reativar exige mudanca de codigo revisada (idempotencia persistente,
#: vinculo dono, webhook assinado etc.), nao um toggle.
REAL_PAYMENTS_ENABLED = False

DISABLED_MESSAGE = (
    "Compra de saldo com dinheiro real está desativada. "
    "Moedas só se ganham jogando; compras na loja usam moeda virtual do jogo."
)

# IDs de pagamento legitimos sao curtos e sem caracteres de caminho/query.
_PAYMENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def sanitize_payment_id(payment_id: object) -> Optional[str]:
    """Retorna o payment_id se ele for seguro, senao None.

    Rejeita '/', '..', '?', '#', espacos, vazio, nao-str e ids longos —
    nada disso pode chegar a uma URL/caminho.
    """
    if not isinstance(payment_id, str):
        return None
    pid = payment_id.strip()
    return pid if _PAYMENT_ID_RE.match(pid) else None


# transport(method, path, payload) -> dict  (mock local; nunca rede real)
Transport = Callable[[str, str, Optional[dict]], dict]


class PaymentService:
    """Servico de pagamento desativado; exercitavel apenas com mock local.

    Sem `transport`: inerte (desativado, sem rede, sem token, sem credito).
    Com `transport`: fluxo simulado idempotente e vinculado ao dono, para
    testes. O registro de creditados vive em memoria desta instancia —
    suficiente para o mock; um fluxo real exigiria persistencia atomica.
    """

    def __init__(self, transport: Optional[Transport] = None) -> None:
        self._transport = transport
        self._lock = threading.Lock()
        # payment_id -> {"owner_id": int, "amount": int, "credited": bool}
        self._payments: Dict[str, dict] = {}

    @property
    def enabled(self) -> bool:
        """Dinheiro real: sempre False (ver REAL_PAYMENTS_ENABLED)."""
        return REAL_PAYMENTS_ENABLED

    @property
    def mock_mode(self) -> bool:
        """True quando um transport local foi injetado (so para testes)."""
        return self._transport is not None

    # -- criacao ---------------------------------------------------------
    def create_pix_payment(
        self, amount: int, user: User
    ) -> Tuple[str, str, Optional[bytes]]:
        if self._transport is None:
            return "", DISABLED_MESSAGE, None
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            return "", "Informe um valor positivo para comprar saldo.", None
        data = self._transport(
            "POST",
            "/v1/payments",
            {
                "transaction_amount": float(amount),
                "description": "Compra de saldo Battle Royale (mock local)",
                "payment_method_id": "pix",
                "external_reference": str(user.user_id),
            },
        ) or {}
        payment_id = sanitize_payment_id(str(data.get("id", "")))
        if payment_id is None:
            return "", "Mock retornou payment_id invalido.", None
        with self._lock:
            existing = self._payments.get(payment_id)
            if existing is not None:
                if existing["owner_id"] != user.user_id:
                    return "", "payment_id ja registrado para outro usuario.", None
                return payment_id, "Pagamento ja registrado (mock local).", None
            self._payments[payment_id] = {
                "owner_id": user.user_id,
                "amount": amount,
                "credited": False,
            }
        return (
            payment_id,
            f"Pagamento simulado criado (ID: {payment_id}). Valor: {amount}.",
            None,
        )

    # -- leitura (nunca autoriza credito) ---------------------------------
    def check_payment_status(self, payment_id: str) -> Tuple[str, bool, int]:
        """(status, autoriza_credito, valor_registrado).

        `autoriza_credito` e sempre False de proposito: quem credita e
        credit_payment(), uma unica vez e so para o dono. Nenhum handler
        deve somar saldo a partir desta leitura.
        """
        if self._transport is None:
            return "disabled", False, 0
        pid = sanitize_payment_id(payment_id)
        if pid is None:
            return "invalid", False, 0
        with self._lock:
            record = self._payments.get(pid)
        if record is None:
            return "unknown", False, 0
        data = self._transport(
            "GET", f"/v1/payments/{quote(pid, safe='')}", None
        ) or {}
        return str(data.get("status", "unknown")), False, record["amount"]

    # -- credito: unico caminho, idempotente, so para o dono -------------
    def credit_payment(
        self, payment_id: str, user: User
    ) -> Tuple[bool, int, str]:
        """Credita uma unica vez, somente ao dono. (creditou, valor, msg)."""
        if self._transport is None:
            return False, 0, DISABLED_MESSAGE
        pid = sanitize_payment_id(payment_id)
        if pid is None:
            return False, 0, "payment_id invalido."
        with self._lock:
            record = self._payments.get(pid)
            if record is None:
                # Sem registro nao ha vinculo com dono: nunca credita.
                return False, 0, "Pagamento desconhecido; nada creditado."
            if record["owner_id"] != user.user_id:
                # Terceiro nao credita e nao consome o credito do dono.
                return False, 0, "Este pagamento pertence a outro usuario."
            if record["credited"]:
                return False, 0, "Pagamento ja creditado anteriormente."
            data = self._transport(
                "GET", f"/v1/payments/{quote(pid, safe='')}", None
            ) or {}
            if data.get("status") != "approved":
                return False, 0, f"Status do pagamento: {data.get('status', 'unknown')}."
            # Credita o valor REGISTRADO na criacao, nunca o valor que a
            # resposta disser (resposta adulterada nao infla o credito).
            try:
                reported = int(float(data.get("transaction_amount", record["amount"])))
            except (TypeError, ValueError):
                reported = -1
            if reported != record["amount"]:
                return False, 0, "Valor divergente do registrado; nada creditado."
            record["credited"] = True  # marca antes de mexer no saldo
            user.saldo += record["amount"]
            return True, record["amount"], (
                f"Pagamento aprovado! Saldo adicionado: +{record['amount']}. "
                f"Saldo atual: {user.saldo}."
            )
