"""Ponto de entrada (main.py) do Battle Royale Bot (Telegram, moeda virtual).

Uso: defina TELEGRAM_BOT_TOKEN (e opcionalmente ADMIN_IDS) no ambiente e
rode ``python3 main.py``. Sem token, encerra com erro claro (código 2).
Nenhum segredo fica no código.
"""
import logging
import sys

import battle_royale.core.config as config
from battle_royale.presentation.bot_handlers import BotHandlers
from battle_royale.services.game_service import GameService
from battle_royale.data.state_store import JsonStateStore
from battle_royale.data.user_repository import UserStorage

logger = logging.getLogger(__name__)


def create_bot(token=None):
    resolved = config.require_telegram_token(token)
    import telebot  # dependência de runtime; testes usam stub local
    return telebot.TeleBot(resolved)


def main() -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        bot = create_bot()
    except config.ConfigError as exc:
        print(f"Erro de configuração: {exc}", file=sys.stderr)
        return 2

    storage = UserStorage()
    handlers = BotHandlers(
        bot, storage, GameService(),
        admin_store=JsonStateStore(config.ADMIN_STATE_FILE),
        raffle_store=JsonStateStore(config.RAFFLES_FILE),
        daily_reset_store=JsonStateStore(config.DAILY_RESET_STATE_FILE),
    )
    handlers.register()
    try:
        handlers.bot_username = bot.get_me().username
    except Exception:
        logger.warning("não foi possível obter o username do bot; "
                       "filtro @OutroBot fica a cargo do Telegram")
    logger.info("Battle Royale Bot iniciado (moeda virtual, sem dinheiro real).")
    # infinity_polling reinicia o loop após erros da API (polling é depreciado).
    _poll = getattr(bot, "infinity_polling", None)
    if callable(_poll):
        _poll(allowed_updates=["message"])
    else:  # stub antigo de teste
        bot.polling()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
