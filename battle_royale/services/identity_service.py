"""Identidade imutável do jogador: a chave é o ``user_id`` do Telegram.

Nome e @username mudam; o ``user_id`` não. Por isso:
- Todo cadastro é chaveado por ``user_id`` e nome/sobrenome/@ são só
  atributos atualizados a cada interação (registration_service), sem
  tocar saldo/contadores.
- Alvo de comando é resolvido, nesta ordem:
  1. entidade ``text_mention`` da mensagem — carrega o ``user_id``,
     funciona para quem não tem @ e continua certa após troca de nome;
  2. ``@username`` atual digitado (case-insensitive, só no grupo);
  3. reply à mensagem da pessoa (autor do ``reply_to_message``).
- Quem trocou de @ não é achado pelo @ antigo (ele pode até pertencer
  a outra pessoa depois); entidade/reply acham a pessoa certa.
- Homônimo em outro grupo nunca é atingido: alvo precisa pertencer ao
  grupo-casa da batalha (ou ao grupo-casa do ator, em comando privado
  como /emprestar).
"""
from __future__ import annotations

from typing import Any, Optional

from battle_royale.domain.ranking import belongs_to_group
from battle_royale.services.registration_service import ensure_registered


def text_mention_user(message: Any):
    """Usuário da primeira entidade text_mention, ou None."""
    for entity in getattr(message, "entities", None) or []:
        if getattr(entity, "type", None) == "text_mention":
            user = getattr(entity, "user", None)
            if user is not None and getattr(user, "id", None):
                return user
    return None


def reply_author(message: Any):
    """Autor da mensagem respondida (reply), ou None."""
    reply = getattr(message, "reply_to_message", None)
    author = getattr(reply, "from_user", None) if reply is not None else None
    if author is not None and getattr(author, "id", None):
        return author
    return None


def _by_telegram_user(storage, telegram_user, group_id):
    """Jogador existente pelo user_id, com nome/@ atualizados.

    Não cria cadastro novo a partir de menção (não cunha boas-vindas
    para quem nunca interagiu); quem já joga mantém saldo/contadores.
    """
    if telegram_user is None or getattr(telegram_user, "is_bot", False):
        return None
    existing = storage.get(telegram_user.id)
    if existing is None:
        return None
    result = ensure_registered(storage, telegram_user, group_id=group_id)
    user = result.user if result is not None else existing
    if group_id is not None and not belongs_to_group(user, group_id):
        return None
    return user


def resolve_target(storage, message: Any, mention: Optional[str] = None,
                   group_id: Any = None):
    """Resolve o alvo de um comando; None se não achou neste grupo."""
    mentioned = text_mention_user(message)
    if mentioned is not None:
        return _by_telegram_user(storage, mentioned, group_id)
    if mention:
        return storage.get_by_username(mention, group_id=group_id)
    author = reply_author(message)
    if author is not None:
        return _by_telegram_user(storage, author, group_id)
    return None
