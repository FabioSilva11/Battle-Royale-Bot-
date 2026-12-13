"""Textos de uso e matriz de onde cada comando funciona.

Batalha acontece nos grupos; compras/financeiro no privado do bot
(Fabio, 2026-12-13). Mensagem sem ``chat.type`` (testes legados/bot
falso mínimo) é permitida por compatibilidade; tipo explícito no
lugar errado é barrado ANTES de qualquer mutação, com orientação.
"""

USAGE = {
    "regras": "Uso: /regras",
    "status": "Uso: /status",
    "roubar": "Uso: /roubar @usuario (ou responda à mensagem da pessoa)",
    "vinganca": "Uso: /vinganca @usuario (contra-ataque contra quem te atacou hoje)",
    "contra_ataque": "Uso: /contra_ataque @usuario (contra-ataque contra quem te atacou hoje)",
    "doar": "Uso: /doar <valor> @usuario (ex: /doar 100 @usuario)",
    "top10": "Uso: /top10",
    "loja": "Uso: /loja",
    "comprar": "Uso: /comprar <item> [quantidade] (ex: /comprar escudo 1)",
    "confirmar": "Uso: /confirmar <codigo> (código mostrado pelo /comprar)",
    "cancelar_compra": "Uso: /cancelar_compra <codigo>",
    "comprar_escudo": "Uso: /comprar_escudo <quantidade> (ex: /comprar_escudo 2)",
    "inventario": "Uso: /inventario",
    "historico": "Uso: /historico [quantidade]",
    "sorteio": "Uso: /sorteio",
    "sorteio_status": "Uso: /sorteio_status",
    "sortear": "Uso: /sortear (somente administrador)",
    "roleta": "Uso: /roleta ou /roleta tabela",
    "sacar": "Uso: /sacar <valor> (mínimo 10, taxa de 10% em moedas virtuais)",
    "confirmar_saque": "Uso: /confirmar_saque",
    "retirar_cofre": "Uso: /retirar_cofre <valor>",
    "emprestar": "Uso: /emprestar <valor> @usuario [juros%] (ex: /emprestar 100 @bob 10%)",
    "emprestimos": "Uso: /emprestimos",
    "aceitar_emprestimo": "Uso: /aceitar_emprestimo [codigo] (no privado do bot)",
    "recusar_emprestimo": "Uso: /recusar_emprestimo [codigo] (no privado do bot)",
    "pagar_emprestimo": "Uso: /pagar_emprestimo [valor] (no privado do bot)",
    "admin": "Uso: /admin [relatorio|preco <item> <valor>|roubo <10-90>|escudo <5-80>|ataques <1-20>|juros <0-30>|reset [HH:MM] [fuso]|banir <id> [motivo]|desbanir <id>|auditoria [n]]",
    "comprar_saldo": "Uso: /comprar_saldo (desativado: sem dinheiro real)",
    "verificar_pagamento": "Uso: /verificar_pagamento (desativado: sem dinheiro real)",
}

GROUP_ONLY = {"roubar", "vinganca", "contra_ataque", "top10", "doar"}
PRIVATE_ONLY = {
    "loja", "comprar", "comprar_escudo", "confirmar", "cancelar_compra",
    "roleta", "sacar", "confirmar_saque", "retirar_cofre", "inventario",
    "historico", "aceitar_emprestimo", "recusar_emprestimo",
    "pagar_emprestimo", "admin",
    "comprar_saldo", "verificar_pagamento",
}
# Grupo e privado: regras, status, sorteio, sorteio_status, emprestar,
# emprestimos (qualquer comando fora dos conjuntos acima).

_GROUP_TYPES = {"group", "supergroup"}


def chat_scope_error(command: str, chat_type) -> str | None:
    """Mensagem de orientação se o comando está no lugar errado.

    ``chat_type`` ausente/None = compatibilidade (permitido). Tipo
    explícito desconhecido (ex.: channel) é barrado para tudo.
    """
    if chat_type is None:
        return None
    chat_type = str(chat_type).strip().lower()
    if not chat_type:
        return None
    is_group = chat_type in _GROUP_TYPES
    is_private = chat_type == "private"
    if command in GROUP_ONLY and not is_group:
        return (f"⚔️ /{command} é comando de batalha: use no grupo do jogo, "
                "não no privado.")
    if command in PRIVATE_ONLY and not is_private:
        return (f"🔒 /{command} é compra/financeiro: use no privado do bot "
                "(abra a conversa com o bot), não no grupo.")
    if not is_group and not is_private:
        return "Este comando só funciona em grupo ou no privado do bot."
    return None
