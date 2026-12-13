"""Handlers do Battle Royale Bot (Telegram, moeda 100% virtual).

Integração das frentes 1, 6, 10-16 e 18:
- Auto-registro idempotente (quem já estava no grupo joga no 1º comando).
- Parsing estrito: entrada inválida não chama service nem grava nada;
  nenhuma exceção escapa de um handler.
- Isolamento por grupo em ranking/alvo; banimento do admin vale p/ tudo.
- Loja com confirmação, inventário, histórico, sorteio diário gratuito,
  roleta (máx. 3 giros/dia), saque interno p/ cofre com taxa de 10% em
  moedas virtuais para o tesouro, painel /admin com auditoria.
- Pagamento com dinheiro real DESATIVADO (/comprar_saldo e
  /verificar_pagamento só explicam isso; nenhum crédito é feito).
- Limites do Telegram respeitados: mensagens divididas em <=4096 chars;
  remoção de membro = ban + unban (permite voltar), conforme Bot API.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, List, Optional, Tuple

try:
    import telebot  # noqa: F401
    from telebot import types  # noqa: F401
except Exception:  # testes locais sem telebot instalado
    telebot = None  # type: ignore[assignment]
    types = None  # type: ignore[assignment]

import battle_royale.core.config as _config
from battle_royale.services.admin_service import AdminService
from battle_royale.services.daily_reset_service import DailyResetService
from battle_royale.services.game_service import GameService
from battle_royale.domain.user import User
from battle_royale.services.raffle_service import DailyRaffle
from battle_royale.services.registration_service import ensure_registered_from_message, register_new_members
from battle_royale.services.roulette_service import RouletteService
from battle_royale.services.shop_service import ShopService
from battle_royale.data.user_repository import UserStorage
from battle_royale.presentation.common import USAGE, chat_scope_error
from battle_royale.presentation.admin_handlers import AdminHandlersMixin
from battle_royale.presentation.economy_handlers import EconomyHandlersMixin
from battle_royale.presentation.game_handlers import GameHandlersMixin
from battle_royale.presentation.loan_handlers import LoanHandlersMixin
from battle_royale.services.identity_service import resolve_target
from battle_royale.services.loan_service import LoanService
from battle_royale.presentation.shop_handlers import ShopHandlersMixin
from battle_royale.utils.parsing import parse_mention, parse_positive_int, split_command

logger = logging.getLogger(__name__)

MAX_MESSAGE_CHARS = 4096
_INT_RE = re.compile(r"^[0-9]+$")
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")

_MSG_ALVO = ("Alvo não encontrado neste grupo. Certifique-se que o usuário "
             "tem @username e já interagiu aqui.")
_MSG_ERRO = "Algo deu errado ao processar o comando. Tente novamente."
_MSG_BANIDO = "Você foi banido do jogo pelo administrador."
STUB_COMMANDS = {}  # integração: comandos novos são reais, sem stubs


def _chunks(text: str, limit: int = MAX_MESSAGE_CHARS) -> List[str]:
    text = str(text)
    return [text[i:i + limit] for i in range(0, len(text), limit)] or [""]


class BotHandlers(GameHandlersMixin, ShopHandlersMixin,
                  EconomyHandlersMixin, AdminHandlersMixin, LoanHandlersMixin):
    def __init__(self, bot: Any, storage: UserStorage, game: GameService,
                 shop: Optional[ShopService] = None,
                 admin: Optional[AdminService] = None,
                 raffle: Optional[DailyRaffle] = None,
                 roulette: Optional[RouletteService] = None,
                 bot_username: Optional[str] = None,
                 kick_without_username: bool = False,
                 admin_store: Any = None, raffle_store: Any = None,
                 daily_reset: Any = None, daily_reset_store: Any = None,
                 payment_service: Any = None, register_stubs: bool = False,
                 loan_service: Any = None):
        self.bot = bot
        self.storage = storage
        self.game = game
        self.shop = shop if shop is not None else ShopService()
        self.admin = admin if admin is not None else AdminService(
            admin_ids=_config.ADMIN_IDS, users_provider=getattr(storage, 'all_users', None))
        self.raffle = raffle if raffle is not None else DailyRaffle(
            prize=_config.RAFFLE_PRIZE)
        self.roulette = roulette if roulette is not None else RouletteService(
            cost=_config.ROULETTE_COST,
            max_spins_per_day=_config.ROULETTE_MAX_SPINS_PER_DAY)
        self.bot_username = bot_username or getattr(bot, "username", None)
        self.kick_without_username = kick_without_username
        self._admin_store = admin_store
        self._raffle_store = raffle_store
        self._pending_withdrawals: dict = {}
        if admin_store is not None:
            state = admin_store.load({})
            if state:
                self.admin = AdminService.from_state(
                    state, admin_ids=_config.ADMIN_IDS,
                    users_provider=getattr(storage, 'all_users', None))
        if raffle_store is not None:
            state = raffle_store.load({})
            if state:
                self.raffle = DailyRaffle.from_dict(state, prize=_config.RAFFLE_PRIZE)
        self.daily_reset = daily_reset if daily_reset is not None else DailyResetService(
            storage, state_store=daily_reset_store,
            reset_time=_config.DAILY_RESET_TIME,
            timezone_name=_config.DAILY_RESET_TIMEZONE,
            base_roubos=getattr(game, "base_roubos", 5),
            max_shields=getattr(game, "max_shields", 3))
        # Probabilidade do roubo configurada pelo admin (nunca 0/100%).
        _set_prob = getattr(game, "set_robbery_success_probability", None)
        if callable(_set_prob):
            _set_prob(self.admin.robbery_success_percent / 100)
        _set_break = getattr(game, "set_shield_break_probability", None)
        if callable(_set_break):
            _set_break(self.admin.shield_break_percent / 100)
        try:
            game.base_roubos = self.admin.attacks_per_day
        except Exception:
            pass
        self.daily_reset.base_roubos = self.admin.attacks_per_day
        if shop is not None:
            shop.attacks_per_day = self.admin.attacks_per_day
            shop.attacks_reset_cap = self.admin.attacks_reset_cap
            shop.raffle_extra_cap = self.admin.raffle_extra_cap
        self.loans = loan_service if loan_service is not None else LoanService(
            storage,
            max_interest_percent=lambda: self.admin.loan_max_interest_percent)
        # Preços persistidos do admin valem na loja.
        _set_price = getattr(self.shop, "set_price", None)
        if callable(_set_price):
            for item_id, price in self.admin.prices.items():
                _set_price(item_id, price)

    # ---------- infra ----------
    def _reply(self, message: Any, text: str) -> None:
        for chunk in _chunks(text):
            try:
                self.bot.reply_to(message, chunk)
            except Exception:
                logger.exception("reply_to falhou; tentando send_message")
                chat_id = getattr(getattr(message, "chat", None), "id", None)
                if chat_id is None:
                    return
                try:
                    self.bot.send_message(chat_id, chunk)
                except Exception:
                    logger.exception("send_message também falhou")
                    return

    def _send(self, chat_id: Any, text: str) -> None:
        for chunk in _chunks(text):
            try:
                self.bot.send_message(chat_id, chunk)
            except Exception:
                logger.exception("send_message falhou")
                return

    def _safe(self, message: Any, fn) -> None:
        try:
            fn()
        except Exception:
            logger.exception("erro inesperado em handler")
            self._reply(message, _MSG_ERRO)

    def _args_for(self, message: Any, expected: str) -> Optional[List[str]]:
        parsed = split_command(getattr(message, "text", None))
        if parsed is None:
            self._reply(message, USAGE[expected])
            return None
        command, suffix, args = parsed
        if suffix and self.bot_username and suffix.lower() != str(self.bot_username).lower():
            return None
        if command != expected:
            return None
        return args

    def _chat_id(self, message: Any):
        return getattr(getattr(message, "chat", None), "id", None)

    def _ensure_user(self, message: Any) -> Optional[User]:
        """Auto-registra o remetente; None se bot/sem autor/banido."""
        result = ensure_registered_from_message(self.storage, message)
        if result is None:
            self._reply(message, "Não consegui identificar você (mensagem sem autor). "
                                 "Envie o comando com sua conta de usuário.")
            return None
        user = result.user
        if user.banned or self.admin.is_banned(user.user_id):
            self._reply(message, _MSG_BANIDO)
            return None
        return user

    def _find_target(self, message: Any, mention: Optional[str] = None,
                     actor: Optional[User] = None) -> Optional[User]:
        """Alvo por identidade imutável (text_mention/reply/@ atual).

        No grupo, o grupo da batalha é o chat; no privado (ex.:
        /emprestar), é o grupo-casa do ator. Homônimo de outro grupo
        nunca é atingido.
        """
        chat = getattr(message, "chat", None)
        chat_type = getattr(chat, "type", None)
        if chat_type == "private":
            group_id = getattr(actor, "group_id", None)
        else:
            group_id = self._chat_id(message)
        target = resolve_target(self.storage, message, mention, group_id)
        if target is None:
            self._reply(message, _MSG_ALVO)
        return target

    def _notify_private(self, user_id: Any, text: str) -> None:
        """Aviso no privado; falha silenciosa se a pessoa nunca abriu o bot."""
        try:
            self.bot.send_message(user_id, text)
        except Exception:
            logger.debug("aviso privado não entregue a %s", user_id)

    def _notify_loan_events(self, events, message: Any = None) -> None:
        for event in events or []:
            text = (f"💸 Empréstimo {event['loan_id']}: débito de "
                    f"{event['amount']} moedas do devedor para o credor. "
                    f"Restante: {event['remaining']}.")
            if event.get("paid_off"):
                text += " Dívida quitada! 🎉"
            self._notify_private(event["debtor_id"], text)
            self._notify_private(event["creditor_id"], text)

    def _debt_block(self, user: User, action: str) -> Optional[str]:
        """Anti-calote: bloqueios de quem deve (ver loan_service)."""
        loans = getattr(self, "loans", None)
        if loans is None or not loans.available:
            return None
        if action in ("comprar", "retirar_cofre") and loans.has_overdue_debt(user.user_id):
            return ("🚫 Você tem empréstimo VENCIDO: quite com "
                    "/pagar_emprestimo no privado antes de comprar ou "
                    "retirar do cofre.")
        if action in ("roleta", "doar", "sacar") and loans.has_active_debt(user.user_id):
            return ("🚫 Você tem empréstimo ativo: quite com "
                    "/pagar_emprestimo no privado antes de girar roleta, "
                    "doar ou esconder moedas no cofre.")
        return None

    def _auto_debit_and_notify(self, message: Any) -> None:
        """Débito automático após qualquer comando que mexe em saldo."""
        loans = getattr(self, "loans", None)
        if loans is None or not loans.available:
            return
        try:
            events = loans.auto_debit_all()
        except Exception:
            logger.exception("débito automático de empréstimo falhou")
            return
        for event in events:
            self._reply(message,
                        f"💸 Débito automático do empréstimo {event['loan_id']}: "
                        f"{event['amount']} moedas debitadas do devedor para "
                        f"o credor. Restante: {event['remaining']}.")
        self._notify_loan_events(events, message)

    @staticmethod
    def _snap(user):
        import copy as _copy
        return _copy.deepcopy(vars(user))

    def _persist_if_changed(self, pairs) -> None:
        changed = [u for before, u in pairs if self._snap(u) != before]
        if changed:
            if hasattr(self.storage, "upsert_many"):
                self.storage.upsert_many(changed)
            else:
                for u in changed:
                    self.storage.upsert(u)

    def _record(self, user: User, tipo: str, valor: int, detalhe: str = "") -> None:
        user.transacoes = (list(user.transacoes) + [{
            "tipo": tipo, "valor": int(valor), "detalhe": detalhe,
            "saldo_depois": int(user.saldo),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }])[-200:]

    def _save_admin(self) -> None:
        if self._admin_store is not None:
            self._admin_store.save(self.admin.to_state())

    def _save_raffle(self) -> None:
        if self._raffle_store is not None:
            self._raffle_store.save(self.raffle.to_dict())

    def _apply_daily_reset(self) -> None:
        if not callable(getattr(self.storage, "transact_users", None)):
            return  # storage mínimo de teste: sem transação, sem reset
        try:
            self.daily_reset.apply_if_due()
        except Exception:
            logger.exception("reset diário falhou")

    def _close_expired_raffles(self, message: Any) -> None:
        """Sorteia dias passados abertos, credita e anuncia se for este grupo."""
        try:
            results = self.raffle.close_expired()
        except Exception:
            logger.exception("close_expired falhou")
            return
        if not results:
            return
        self._save_raffle()
        for result in results:
            winner_id = getattr(result, "winner_id", None)
            prize = getattr(result, "prize_to_credit", 0) or 0
            if winner_id and prize > 0:
                winner = self.storage.get(winner_id)
                if winner is not None:
                    winner.saldo += prize
                    self._record(winner, "sorteio", prize)
                    self.storage.upsert(winner)
            if getattr(result, "group_id", None) == self._chat_id(message) and winner_id:
                self._send(self._chat_id(message),
                           f"🎲 Sorteio diário encerrado: vencedor user_id {winner_id} "
                           f"ganhou {prize} moedas virtuais.")
        # Prêmio creditado pode alcançar o restante de um empréstimo.
        loans = getattr(self, "loans", None)
        if loans is not None and loans.available:
            try:
                self._notify_loan_events(loans.auto_debit_all(), message)
            except Exception:
                logger.exception("débito automático pós-sorteio falhou")

    def shop_price_text(self) -> str:
        item = self.shop.catalog.get("escudo")
        return f"{item.preco if item else _config.SHIELD_PRICE} moedas por escudo"

    # ---------- registro ----------
    def register(self):
        bot = self.bot

        def cmd(name):
            def deco(fn):
                @bot.message_handler(commands=[name])
                def handler(message, _fn=fn, _name=name):
                    def run():
                        args = self._args_for(message, _name)
                        if args is None:
                            return
                        # Matriz grupo/privado ANTES de qualquer mutação
                        # (reset/sorteio/cadastro não rodam no lugar errado).
                        scope_error = chat_scope_error(
                            _name, getattr(getattr(message, "chat", None),
                                           "type", None))
                        if scope_error:
                            self._reply(message, scope_error)
                            return
                        self._apply_daily_reset()
                        self._close_expired_raffles(message)
                        _fn(message, args)
                        self._auto_debit_and_notify(message)
                    self._safe(message, run)
                return handler
            return deco

        self._register_game_commands(cmd)
        self._register_shop_commands(cmd)
        self._register_economy_commands(cmd)
        self._register_admin_commands(cmd)
        self._register_loan_commands(cmd)

        @bot.message_handler(content_types=["new_chat_members"])
        def welcome_handler(message):
            def run():
                self._close_expired_raffles(message)
                outcomes = register_new_members(
                    self.storage, message,
                    kick_without_username=self.kick_without_username)
                for outcome in outcomes:
                    if getattr(outcome, "should_kick", False):
                        self._remove_member(message, outcome.user_id)
                        self._reply(message, "Usuário sem @username removido. "
                                             "Configure um @ e volte para jogar.")
                    elif outcome.result is not None and outcome.result.created:
                        self._send(self._chat_id(message), self.game.welcome_message)
                        if not outcome.result.user.user_name:
                            self._send(self._chat_id(message),
                                       "Dica: configure um @username para poder ser "
                                       "alvo de /roubar e receber /doar.")
            self._safe(message, run)

        # Auto-registro silencioso na primeira mensagem comum (por último).
        @bot.message_handler(func=lambda m: True,
                             content_types=["text", "photo", "sticker", "document",
                                            "audio", "video", "voice", "animation"])
        def generic_handler(message):
            def run():
                if split_command(getattr(message, "text", None)) is not None:
                    return  # comando desconhecido: não responde
                ensure_registered_from_message(self.storage, message)
            self._safe(message, run)

    def _remove_member(self, message: Any, user_id: int) -> None:
        """Remove permitindo voltar: ban + unban (Bot API 5.3+)."""
        chat_id = self._chat_id(message)
        try:
            if hasattr(self.bot, "ban_chat_member"):
                self.bot.ban_chat_member(chat_id, user_id)
                self.bot.unban_chat_member(chat_id, user_id, only_if_banned=True)
            else:  # stub antigo dos testes
                self.bot.kick_chat_member(chat_id, user_id)
        except Exception:
            logger.exception("sem permissão para remover membro")
            self._reply(message, "Não consegui remover o usuário sem @username "
                                 "(o bot precisa ser admin com permissão de restringir membros).")
