"""Harness de bot falso para testes dos handlers (Frente 16).

Sem rede, sem dinheiro real, sem `telebot` instalado:

- ``install_telebot_stub()`` injeta um stub mínimo de ``telebot`` em
  ``sys.modules`` — chame ANTES de importar ``bot_handlers``.
- ``FakeBot`` captura os handlers registrados via ``@bot.message_handler(...)``
  e simula o despacho do Telegram/pyTelegramBotAPI:
    * comando é o primeiro token ``/nome`` (case-insensitive aqui);
    * sufixo ``/nome@OutroBot`` NÃO despacha (comando de outro bot);
      ``/nome@<username do FakeBot>`` despacha normalmente;
    * ``content_types=['new_chat_members']`` despacha quando a mensagem
      traz ``new_chat_members``;
    * texto vazio/None/sem ``/`` não despacha (retorna ``False``).
- ``FakeStorage`` em memória com semântica de cópia (como o storage real,
  que relê do JSON): ``get``/``all_users`` devolvem cópias, então mutação
  só persiste via ``upsert`` — é isso que permite provar "entrada inválida
  não muta nada" (snapshot + ``upsert_count``).
- ``FakePaymentService`` registra chamadas e nunca toca a rede; injete via
  ``BotHandlers(..., payment_service=fake)``.

Uso típico::

    from fake_bot_harness import install_telebot_stub, FakeBot, FakeStorage, FakeMessage, FakeUser
    install_telebot_stub()
    from battle_royale.presentation.bot_handlers import BotHandlers
    bot = FakeBot(username="BattleRoyaleBot")
    BotHandlers(bot, storage, game, payment_service=fake_pay).register()
    bot.dispatch_text("/doar 100 @bob", from_user=FakeUser(id=1, username="alice"))
    assert "Doação realizada" in bot.last_reply_text
"""
from __future__ import annotations

import copy
import sys
import types as _types
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


def install_telebot_stub() -> _types.ModuleType:
    """Stub mínimo de telebot (só o que bot_handlers referencia)."""
    telebot = _types.ModuleType("telebot")
    types_mod = _types.ModuleType("telebot.types")

    class TeleBot:  # pragma: no cover - apenas para anotação/isinstance
        def __init__(self, token=None, *a, **kw):
            self.token = token

    telebot.TeleBot = TeleBot
    telebot.types = types_mod
    sys.modules["telebot"] = telebot
    sys.modules["telebot.types"] = types_mod
    return telebot


@dataclass
class FakeUser:
    id: Optional[int]
    username: Optional[str] = None
    first_name: Optional[str] = "Nome"
    last_name: Optional[str] = None
    is_bot: bool = False


@dataclass
class FakeChat:
    # type=None = mensagem legada sem tipo (matriz grupo/privado permite,
    # por compatibilidade). Declare o tipo p/ testar a matriz.
    id: int = -1001
    type: Optional[str] = None

    @classmethod
    def group(cls, id: int = -1001):
        return cls(id=id, type="group")

    @classmethod
    def supergroup(cls, id: int = -1001):
        return cls(id=id, type="supergroup")

    @classmethod
    def private(cls, id: int = 1):
        return cls(id=id, type="private")


@dataclass
class FakeEntity:
    type: str
    user: Optional[FakeUser] = None
    offset: int = 0
    length: int = 0


@dataclass
class FakeMessage:
    text: Optional[str] = None
    from_user: Optional[FakeUser] = None
    chat: Optional[FakeChat] = field(default_factory=FakeChat)
    new_chat_members: Optional[list] = None
    message_id: int = 1
    entities: Optional[list] = None
    reply_to_message: Optional["FakeMessage"] = None


class FakeBot:
    """Captura handlers e registra tudo que o handler tentaria enviar."""

    def __init__(self, username: str = "BattleRoyaleBot"):
        self.username = username
        self.handlers: List[dict] = []  # {commands, content_types, func}
        self.replies: List[tuple] = []      # (message, text)
        self.sent: List[tuple] = []         # (chat_id, text)
        self.photos: List[tuple] = []       # (chat_id, photo, caption)
        self.kicks: List[tuple] = []        # (chat_id, user_id)
        # Interruptores para simular falhas da API do Telegram:
        self.fail_reply = False
        self.fail_send = False
        self.fail_kick = False

    # -- registro (mesma assinatura usada em bot_handlers) -------------
    def message_handler(self, commands=None, content_types=None, **_kw):
        def decorator(func: Callable):
            self.handlers.append({
                "commands": [c.lower() for c in (commands or [])],
                "content_types": list(content_types or []),
                "func": func,
            })
            return func
        return decorator

    def find_handler(self, command: str) -> Callable:
        """Acesso direto ao handler (simula invocação fora do despacho)."""
        for h in self.handlers:
            if command.lower() in h["commands"]:
                return h["func"]
        raise KeyError(f"handler não registrado: /{command}")

    def registered_commands(self) -> List[str]:
        out: List[str] = []
        for h in self.handlers:
            out.extend(h["commands"])
        return out

    # -- API de envio (registra, nunca envia) ---------------------------
    def reply_to(self, message, text, **_kw):
        if self.fail_reply:
            raise RuntimeError("reply_to falhou (simulado)")
        self.replies.append((message, text))
        return message

    def send_message(self, chat_id, text, **_kw):
        if self.fail_send:
            raise RuntimeError("send_message falhou (simulado)")
        self.sent.append((chat_id, text))

    def send_photo(self, chat_id, photo, caption=None, **_kw):
        if self.fail_send:
            raise RuntimeError("send_photo falhou (simulado)")
        self.photos.append((chat_id, photo, caption))

    def ban_chat_member(self, chat_id, user_id, **_kw):
        if self.fail_kick:
            raise RuntimeError("ban sem permissão (simulado)")
        self.kicks.append((chat_id, user_id))

    def unban_chat_member(self, chat_id, user_id, **_kw):
        pass

    def kick_chat_member(self, chat_id, user_id, **_kw):
        if self.fail_kick:
            raise RuntimeError("kick sem permissão (simulado)")
        self.kicks.append((chat_id, user_id))

    # -- despacho simulado ----------------------------------------------
    def dispatch(self, message: FakeMessage) -> bool:
        """Retorna True se algum handler foi chamado. Exceções do handler
        propagam de propósito: o teste deve provar que nenhuma escapa."""
        if getattr(message, "new_chat_members", None):
            for h in self.handlers:
                if "new_chat_members" in h["content_types"]:
                    h["func"](message)
                    return True
            return False
        text = getattr(message, "text", None)
        if not isinstance(text, str) or not text.strip().startswith("/"):
            return False
        token = text.strip().split()[0][1:]  # sem a barra
        if "@" in token:
            command, _, suffix = token.partition("@")
            if suffix.lower() != (self.username or "").lower():
                return False  # comando dirigido a outro bot
        else:
            command = token
        command = command.lower()
        if not command:
            return False
        for h in self.handlers:
            if command in h["commands"]:
                h["func"](message)
                return True
        return False

    def dispatch_text(self, text, from_user=None, chat=None) -> bool:
        return self.dispatch(FakeMessage(text=text, from_user=from_user,
                                         chat=chat or FakeChat()))

    # -- conveniências de assert ----------------------------------------
    @property
    def last_reply_text(self) -> str:
        return self.replies[-1][1] if self.replies else ""

    @property
    def all_reply_texts(self) -> List[str]:
        return [t for _, t in self.replies]

    def clear(self):
        self.replies.clear(); self.sent.clear()
        self.photos.clear(); self.kicks.clear()


class FakeStorage:
    """UserStorage em memória, com cópias na leitura/escrita."""

    def __init__(self, users=()):
        self._data: Dict[int, Any] = {u.user_id: copy.deepcopy(u) for u in users}
        self._loans: list = []
        self.upsert_count = 0
        self.add_count = 0
        self.fail_get = False

    def get(self, user_id):
        if self.fail_get:
            raise RuntimeError("storage indisponível (simulado)")
        u = self._data.get(user_id)
        return copy.deepcopy(u) if u is not None else None

    def get_by_username(self, username, group_id=None):
        for u in self._data.values():
            if u.user_name and u.user_name.lower() == str(username).lower():
                if group_id is not None and u.group_id != group_id:
                    continue
                return copy.deepcopy(u)
        return None

    def upsert_many(self, users):
        for user in users:
            self.upsert(user)

    def all_users(self):
        return {str(k): copy.deepcopy(v) for k, v in self._data.items()}

    def upsert(self, user):
        self.upsert_count += 1
        self._data[user.user_id] = copy.deepcopy(user)

    def add_if_absent(self, user):
        if user.user_id in self._data:
            return False
        self.add_count += 1
        self._data[user.user_id] = copy.deepcopy(user)
        return True

    def update(self, fn):
        """Transação sobre o dict cru (como UserStorage.update)."""
        from battle_royale.domain.user import User as _User
        raw = {str(k): v.to_dict() for k, v in self._data.items()}
        raw["_loans"] = copy.deepcopy(self._loans)
        result = fn(raw)
        if result is False:
            return False
        self._loans = copy.deepcopy(raw.get("_loans") or [])
        self._data = {}
        for key, value in raw.items():
            if key.startswith("_"):
                continue
            user = _User.from_dict(value)
            self._data[user.user_id] = user
        self.upsert_count += 1
        return result

    def snapshot(self) -> dict:
        """Estado comparável p/ provar ausência de mutação."""
        snap = {k: copy.deepcopy(vars(v)) for k, v in self._data.items()}
        snap["_loans"] = copy.deepcopy(self._loans)
        return snap


class FakePaymentService:
    """Nunca chama rede; registra chamadas p/ provar que entrada inválida
    nem chega ao serviço de pagamento."""

    def __init__(self, create_result=("", "PIX fake criado", None),
                 check_result=("pending", False, 0), raise_on=None):
        self.create_calls: List[tuple] = []
        self.check_calls: List[str] = []
        self.create_result = create_result
        self.check_result = check_result
        self.raise_on = raise_on  # "create" | "check" | None

    def create_pix_payment(self, amount, user):
        self.create_calls.append((amount, user.user_id))
        if self.raise_on == "create":
            raise RuntimeError("pagamento indisponível (simulado)")
        return self.create_result

    def check_payment_status(self, payment_id):
        self.check_calls.append(payment_id)
        if self.raise_on == "check":
            raise RuntimeError("pagamento indisponível (simulado)")
        return self.check_result
