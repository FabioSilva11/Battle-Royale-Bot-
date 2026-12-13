"""Cadastro / boas-vindas / auto-registro (Frente 1).

Problema original: so o handler de ``new_chat_members`` criava usuario.
Quem ja estava no grupo antes do bot (ou entrou com o bot offline) nunca
era registrado, e os comandos respondiam "envie uma mensagem primeiro"
sem existir handler de mensagem que registrasse.

Este modulo e puro (sem telebot, sem config, sem rede): recebe objetos
duck-typed compativeis com ``telebot.types.User``/``Message`` e um storage
com a API publica de ``UserStorage`` (``get``/``add_if_absent``/``upsert``).
Assim e testavel com stub local e nao mexe nos internals de storage.py.

Regras:
- Auto-registro idempotente na primeira mensagem/comando: saldo 100,
  escudo 1, roubos 5 — concedidos uma unica vez, na criacao.
- Reentrar no grupo / mandar nova mensagem NUNCA reseta saldo, escudo,
  roubos nem contadores; so atualiza nome, sobrenome, @username e grupo
  quando mudaram.
- Usuario sem @username: registrado normalmente (user_name=None) e NAO
  expulso por padrao. Expulsar so se ``kick_without_username=True`` for
  passado explicitamente (ver BotHandlers); mesmo assim quem decide e
  executa o kick e o handler, este modulo so sinaliza ``should_kick``.
  Sem @ o usuario joga (status/loja/etc.), mas nao pode ser alvo de
  /roubar nem /doar por mencao ate configurar um @ — ao configurar, o
  proximo comando/mensagem atualiza o cadastro automaticamente.
- Bots e remetente ausente (ex.: mensagens de canal) nao sao registrados.
"""
from dataclasses import dataclass
from typing import List, Optional

from battle_royale.domain.user import User

INITIAL_SALDO = 100
INITIAL_ESCUDO = 1
INITIAL_ROUBOS = 5

_GROUP_CHAT_TYPES = ("group", "supergroup")


@dataclass
class RegistrationResult:
    user: User
    created: bool  # True so na criacao (premio inicial concedido agora)
    updated: bool = False  # True se nome/@/grupo mudaram e foram salvos


@dataclass
class NewMemberOutcome:
    user_id: int
    result: Optional[RegistrationResult]  # None: bot ignorado ou kick pedido
    should_kick: bool = False  # so True com kick_without_username=True e sem @


def _normalize_username(username) -> Optional[str]:
    if not username:
        return None
    username = str(username).strip().lstrip("@").strip()
    return username or None


def _is_bot(telegram_user) -> bool:
    return bool(getattr(telegram_user, "is_bot", False))


def ensure_registered(storage, telegram_user, group_id=None) -> Optional[RegistrationResult]:
    """Garante o cadastro de ``telegram_user``; None se bot/ausente.

    Cria com saldo 100/escudo 1/roubos 5 se nao existir; se ja existir,
    atualiza nome/sobrenome/@username sem tocar em saldo/escudo/
    roubos/contadores. ``group_id=None`` preserva o grupo ja salvo.
    """
    if telegram_user is None or _is_bot(telegram_user):
        return None

    nome = getattr(telegram_user, "first_name", None)
    sobrenome = getattr(telegram_user, "last_name", None)
    user_name = _normalize_username(getattr(telegram_user, "username", None))

    existing = storage.get(telegram_user.id)
    if existing is None:
        candidate = User(
            group_id=group_id,
            user_id=telegram_user.id,
            nome=nome,
            sobrenome=sobrenome,
            user_name=user_name,
            saldo=INITIAL_SALDO,
            escudo=INITIAL_ESCUDO,
            roubos=INITIAL_ROUBOS,
        )
        if storage.add_if_absent(candidate):
            return RegistrationResult(user=candidate, created=True)
        # Corrida: outro handler/processo criou entre o get e o add.
        # Recarrega e segue pelo caminho de atualizacao, sem duplicar premio.
        existing = storage.get(telegram_user.id)
        if existing is None:  # storage inconsistente; nao inventa usuario
            return RegistrationResult(user=candidate, created=False)

    updated = False
    for field, value in (("nome", nome), ("sobrenome", sobrenome),
                         ("user_name", user_name)):
        if getattr(existing, field) != value:
            setattr(existing, field, value)
            updated = True
    # Um grupo-casa por usuário (isolamento, frente 6): comando em outro
    # grupo NÃO move o registro nem vaza saldo/ranking entre grupos.
    if group_id is not None and existing.group_id is None:
        existing.group_id = group_id
        updated = True
    if updated:
        storage.upsert(existing)
    return RegistrationResult(user=existing, created=False, updated=updated)


def _group_id_from_message(message):
    chat = getattr(message, "chat", None)
    if chat is None:
        return None
    # Chat privado nao e grupo: nao sobrescreve o grupo salvo do usuario.
    # Tipo ausente (stubs/objetos minimos) e tratado como grupo.
    chat_type = getattr(chat, "type", None)
    if chat_type is not None and chat_type not in _GROUP_CHAT_TYPES:
        return None
    return getattr(chat, "id", None)


def ensure_registered_from_message(storage, message) -> Optional[RegistrationResult]:
    """Auto-registro a partir do remetente de uma mensagem/comando."""
    return ensure_registered(
        storage,
        getattr(message, "from_user", None),
        group_id=_group_id_from_message(message),
    )


def register_new_members(storage, message, kick_without_username: bool = False) -> List[NewMemberOutcome]:
    """Processa ``new_chat_members`` sem duplicar premio ao reentrar.

    Retorna um outcome por membro: ``result.created`` indica quem deve
    receber boas-vindas (so na primeira vez); ``should_kick`` so vem True
    se ``kick_without_username=True`` e o membro nao tem @username — nesse
    caso ele nao e registrado. Padrao: ninguem e expulso.
    """
    group_id = _group_id_from_message(message)
    outcomes = []
    for member in getattr(message, "new_chat_members", None) or []:
        if member is None or _is_bot(member):
            outcomes.append(NewMemberOutcome(
                user_id=getattr(member, "id", 0), result=None))
            continue
        if kick_without_username and not _normalize_username(getattr(member, "username", None)):
            outcomes.append(NewMemberOutcome(user_id=member.id, result=None, should_kick=True))
            continue
        outcomes.append(NewMemberOutcome(
            user_id=member.id,
            result=ensure_registered(storage, member, group_id=group_id),
        ))
    return outcomes
