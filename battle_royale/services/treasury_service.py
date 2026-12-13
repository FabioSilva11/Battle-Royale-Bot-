"""Taxa virtual de 10% sobre o "saque" interno (frente 14).

DEFINIÇÃO DA OPERAÇÃO (tudo em moedas virtuais do jogo, sem dinheiro real)
---------------------------------------------------------------------------
"Sacar" aqui NÃO é saque em reais, PIX ou qualquer valor externo. É uma
movimentação interna e tributada:

    saldo jogável do jogador  --(bruto)-->  cofre/carteira do jogador (líquido)
                                          +  tesouro do admin        (taxa)

- O jogador informa o valor BRUTO que sai do saldo jogável.
- Taxa = 10% do bruto, creditada ao tesouro do admin (frente 11).
- Líquido = bruto - taxa, creditado ao cofre do jogador (protegido do jogo;
  o que o cofre permite depois — voltar ao saldo, gastar etc. — é decisão
  das frentes de modelos/loja, não desta).
- Conservação total, sempre: ``bruto == líquido + taxa`` e
  ``saldo + cofre + tesouro`` é igual antes e depois da operação.
  Nenhuma moeda é criada ou destruída aqui.

REGRA DE ARREDONDAMENTO (transparente, mostrada antes de confirmar)
--------------------------------------------------------------------
Moedas são inteiras. A taxa é o teto (ceil) de 10% do bruto:

    taxa = ceil(bruto / 10) = (bruto + 9) // 10        (aritmética inteira)
    líquido = bruto - taxa

Consequência assumida e exibida na prévia: em valores que não são múltiplos
de 10 a taxa efetiva fica um pouco acima de 10% (ex.: bruto 11 -> taxa 2).
O ceil garante taxa >= 1 em toda operação válida — nunca há "saque grátis"
por arredondamento para baixo. Quem não quiser pagar o arredondamento pode
sacar um múltiplo de 10, onde a taxa é exatamente 10%.

VALOR MÍNIMO
------------
``MIN_WITHDRAWAL = 10`` moedas. Abaixo disso a operação é recusada: com
bruto 1, o ceil daria taxa 1 e líquido 0 (a taxa comeria tudo). Com o
mínimo de 10, o pior caso é taxa 1 / líquido 9 — exatamente 10%.

Exemplos (bruto -> taxa / líquido):
     10 ->  1 /   9      99 -> 10 /  89
     11 ->  2 /   9     100 -> 10 /  90
     19 ->  2 /  17     101 -> 11 /  90
     20 ->  2 /  18    1000 -> 100 / 900

FLUXO EM DUAS ETAPAS (prévia antes de confirmar)
-----------------------------------------------
1. ``quote_withdrawal(bruto, saldo=...)`` — pura, NÃO muta nada; devolve
   bruto/taxa/líquido para o handler exibir (``format_quote``).
2. ``execute_withdrawal(jogador, tesouro, quote)`` — só após o jogador
   confirmar. Revalida tudo (inclusive se a quote foi adulterada ou o saldo
   mudou desde a prévia) e só então muta. Qualquer recusa = zero mutação.
   ``withdraw(jogador, tesouro, bruto)`` é o atalho quote+execute para
   quando a confirmação já aconteceu fora daqui.

OBJETOS ESPERADOS (duck typing, sem importar models/storage/handlers)
----------------------------------------------------------------------
- jogador: objeto com ``saldo: int`` e ``cofre: int``. Se ``cofre`` ainda
  não existir (o ``User`` atual não tem o campo — frente 8), ele é tratado
  como 0 e criado apenas numa operação bem-sucedida.
- tesouro (injetável; na integração, a API da frente 11): qualquer um de
    * objeto com método ``credit_tax(valor)``, ``credit(valor)``,
      ``deposit(valor)`` ou ``add(valor)``;
    * objeto com atributo inteiro ``saldo`` (ou ``tesouro``/``balance``);
    * callable ``tesouro(valor)``.
  ``AdminTreasury`` abaixo é o objeto simples para uso/teste local.
  Se o crédito ao tesouro levantar exceção, o jogador é restaurado
  (rollback) e o erro é propagado como ``FeeError``.

COMANDO PROPOSTO (frente 16, handlers — NÃO implementado aqui)
--------------------------------------------------------------
    /sacar <valor>
        -> valida e responde a prévia de ``format_quote`` com botões
           [Confirmar] [Cancelar]; só o Confirmar chama execute_withdrawal
           e persiste (storage, frente 7). A mensagem deixa explícito que
           é saque INTERNO/virtual para o cofre, sem reais/PIX.
        -> Sugestão: aceitar também o apelido /guardar <valor>, menos
           confundível com saque de verdade.
        -> Anti-duplo-clique: o callback de confirmação deve ser de uso
           único (nonce/expiração ou apagar os botões após o clique),
           senão dois cliques executam dois saques válidos.
"""

from dataclasses import dataclass
from typing import Any, Callable, Optional

__all__ = [
    "FEE_PERCENT",
    "MIN_WITHDRAWAL",
    "FeeError",
    "WithdrawalQuote",
    "WithdrawalReceipt",
    "AdminTreasury",
    "calculate_fee",
    "quote_withdrawal",
    "execute_withdrawal",
    "withdraw",
    "format_quote",
    "format_receipt",
]

FEE_PERCENT = 10
MIN_WITHDRAWAL = 10  # ver "VALOR MÍNIMO" no docstring do módulo


class FeeError(ValueError):
    """Recusa de operação de taxa/saque. Nunca houve mutação quando sobe."""

    def __init__(self, message: str, code: str = "invalid") -> None:
        super().__init__(message)
        self.code = code


def _require_int(value: Any, name: str) -> int:
    # bool é subclasse de int em Python; True/False não são valores de moeda.
    if isinstance(value, bool) or not isinstance(value, int):
        raise FeeError(f"{name} deve ser um número inteiro de moedas.", "not_int")
    return value


def calculate_fee(gross: int) -> int:
    """Taxa de 10% com ceil, em aritmética inteira: ceil(bruto / 10)."""
    _require_int(gross, "valor")
    if gross <= 0:
        raise FeeError("O valor deve ser positivo.", "not_positive")
    return (gross * FEE_PERCENT + 99) // 100  # == (gross + 9) // 10 p/ 10%


@dataclass(frozen=True)
class WithdrawalQuote:
    """Prévia imutável exibida ao jogador antes da confirmação."""

    gross: int  # bruto: sai do saldo jogável
    fee: int    # taxa: vai ao tesouro do admin
    net: int    # líquido: vai ao cofre do jogador

    def __post_init__(self) -> None:
        for name in ("gross", "fee", "net"):
            _require_int(getattr(self, name), name)
        if self.gross != self.net + self.fee:
            raise FeeError("Conservação violada: bruto != líquido + taxa.", "conservation")
        if self.fee != calculate_fee(self.gross):
            raise FeeError("Taxa inconsistente com a regra de 10% (ceil).", "fee_mismatch")


@dataclass(frozen=True)
class WithdrawalReceipt:
    quote: WithdrawalQuote
    saldo_after: int
    cofre_after: int


@dataclass
class AdminTreasury:
    """Tesouro simples injetável (substituível pela API da frente 11)."""

    saldo: int = 0
    total_taxas: int = 0

    def credit_tax(self, amount: int) -> None:
        _require_int(amount, "taxa")
        if amount <= 0:
            raise FeeError("Taxa deve ser positiva.", "not_positive")
        self.saldo += amount
        self.total_taxas += amount


def quote_withdrawal(gross: int, *, saldo: Optional[int] = None) -> WithdrawalQuote:
    """Prévia pura (sem mutação). Se ``saldo`` vier, valida suficiência."""
    _require_int(gross, "valor")
    if gross <= 0:
        raise FeeError("Informe um valor positivo para sacar (moedas virtuais).", "not_positive")
    if gross < MIN_WITHDRAWAL:
        raise FeeError(
            f"Saque interno mínimo: {MIN_WITHDRAWAL} moedas virtuais "
            f"(abaixo disso a taxa de 10% comeria o valor).",
            "below_minimum",
        )
    if saldo is not None:
        _require_int(saldo, "saldo")
        if saldo < 0:
            raise FeeError("Saldo inválido (negativo).", "invalid_balance")
        if gross > saldo:
            raise FeeError(
                f"Saldo insuficiente: você tem {saldo} moedas e pediu {gross}.",
                "insufficient",
            )
    fee = calculate_fee(gross)
    return WithdrawalQuote(gross=gross, fee=fee, net=gross - fee)


def _treasury_creditor(treasury: Any) -> Callable[[int], None]:
    """Resolve, ANTES de qualquer mutação, como creditar o tesouro."""
    if treasury is None:
        raise FeeError("Tesouro do admin não configurado.", "no_treasury")
    for method in ("credit_tax", "credit", "deposit", "add"):
        fn = getattr(treasury, method, None)
        if callable(fn):
            return fn
    for attr in ("saldo", "tesouro", "balance"):
        if hasattr(treasury, attr):
            current = _require_int(getattr(treasury, attr), f"tesouro.{attr}")
            if current < 0:
                raise FeeError("Tesouro inválido (negativo).", "invalid_treasury")

            def _credit(amount: int, _obj: Any = treasury, _attr: str = attr) -> None:
                setattr(_obj, _attr, getattr(_obj, _attr) + amount)

            return _credit
    if callable(treasury):
        return treasury
    raise FeeError(
        "Tesouro inválido: esperado credit_tax/credit/deposit/add, "
        "atributo saldo/tesouro/balance, ou callable.",
        "invalid_treasury",
    )


def execute_withdrawal(
    player: Any, treasury: Any, quote: WithdrawalQuote
) -> WithdrawalReceipt:
    """Executa uma quote confirmada. Recusa = nenhuma mutação.

    Revalida a quote contra a regra (adulteração) e contra o saldo atual
    (prévia velha). Se o tesouro falhar ao creditar, restaura o jogador.
    """
    if not isinstance(quote, WithdrawalQuote):
        raise FeeError("Confirmação inválida: gere a prévia com quote_withdrawal.", "bad_quote")
    # Re-deriva da regra: quote adulterada/fora do mínimo não passa.
    expected = quote_withdrawal(quote.gross)
    if quote != expected:
        raise FeeError("Prévia inconsistente; gere uma nova prévia.", "stale_quote")
    if player is None or not hasattr(player, "saldo"):
        raise FeeError("Jogador inválido (sem saldo).", "invalid_player")
    if treasury is player:
        raise FeeError("Tesouro não pode ser o próprio jogador.", "invalid_treasury")

    saldo = _require_int(player.saldo, "saldo")
    if saldo < 0:
        raise FeeError("Saldo inválido (negativo).", "invalid_balance")
    if quote.gross > saldo:
        raise FeeError(
            f"Saldo insuficiente: você tem {saldo} moedas e pediu {quote.gross}.",
            "insufficient",
        )
    cofre_existed = hasattr(player, "cofre")
    cofre = _require_int(player.cofre, "cofre") if cofre_existed else 0
    if cofre < 0:
        raise FeeError("Cofre inválido (negativo).", "invalid_vault")
    credit = _treasury_creditor(treasury)  # valida o tesouro antes de mutar

    # Ponto de não-retorno validado: debita bruto, credita líquido no cofre.
    player.saldo = saldo - quote.gross
    player.cofre = cofre + quote.net
    try:
        credit(quote.fee)
    except Exception as exc:  # rollback total do jogador
        player.saldo = saldo
        if cofre_existed:
            player.cofre = cofre
        else:
            del player.cofre
        raise FeeError(f"Falha ao creditar o tesouro; saque cancelado ({exc}).", "treasury_failed") from exc

    return WithdrawalReceipt(
        quote=quote, saldo_after=player.saldo, cofre_after=player.cofre
    )


def withdraw(player: Any, treasury: Any, gross: int) -> WithdrawalReceipt:
    """Atalho quote+execute (usar só depois da confirmação do jogador)."""
    saldo = getattr(player, "saldo", None) if player is not None else None
    quote = quote_withdrawal(gross, saldo=saldo if isinstance(saldo, int) and not isinstance(saldo, bool) else None)
    return execute_withdrawal(player, treasury, quote)


def format_quote(quote: WithdrawalQuote) -> str:
    """Texto da prévia para o handler exibir antes de confirmar."""
    return (
        "🏦 Saque interno (moedas virtuais do jogo — não é dinheiro real, "
        "sem PIX e sem saque em reais)\n"
        f"• Valor bruto (sai do seu saldo): {quote.gross} moedas\n"
        f"• Taxa de {FEE_PERCENT}% (vai ao tesouro do admin): {quote.fee} moedas\n"
        f"• Valor líquido (vai ao seu cofre): {quote.net} moedas\n"
        "Confirma?"
    )


def format_receipt(receipt: WithdrawalReceipt) -> str:
    q = receipt.quote
    return (
        "✅ Saque interno concluído (moedas virtuais)\n"
        f"• Bruto: {q.gross} | Taxa ({FEE_PERCENT}%): {q.fee} | "
        f"Líquido no cofre: {q.net}\n"
        f"• Saldo jogável agora: {receipt.saldo_after} | "
        f"Cofre agora: {receipt.cofre_after}"
    )
