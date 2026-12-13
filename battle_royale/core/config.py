"""Configuração do Battle Royale Bot, lida de variáveis de ambiente.

Regras:
- Nenhum segredo tem valor padrão no código. Sem ``TELEGRAM_BOT_TOKEN`` o
  módulo importa normalmente (para testes e ferramentas), mas o arranque do
  bot falha com erro claro via :func:`require_telegram_token`.
- Variáveis inteiras são validadas na importação: valor não inteiro ou fora
  dos limites levanta :class:`ConfigError` nomeando a variável e a faixa.
- Variável opcional vazia (só espaços) conta como não definida.
- Veja ``.env.example`` para a lista completa, sem segredos.
"""

import os
import re

__all__ = [
    "ConfigError",
    "TELEGRAM_TOKEN",
    "MERCADO_PAGO_ACCESS_TOKEN",
    "USERS_FILE",
    "BASE_ROUBOS",
    "ROUBOS_RESET_INTERVAL_MINUTES",
    "MAX_SHIELDS",
    "SHIELD_PRICE",
    "MAX_RECHARGE_AMOUNT",
    "ADMIN_IDS",
    "is_admin",
    "RAFFLE_ENABLED",
    "RAFFLE_PRIZE",
    "ROULETTE_ENABLED",
    "ROULETTE_COST",
    "ROULETTE_MAX_SPINS_PER_DAY",
    "WITHDRAWAL_FEE_PERCENT",
    "LOAN_DEFAULT_INTEREST_PERCENT",
    "LOAN_MAX_INTEREST_PERCENT",
    "LOAN_TERM_DAYS",
    "LOAN_OFFER_TTL_HOURS",
    "LOAN_MAX_ACTIVE_PER_CREDITOR",
    "LOAN_MAX_PRINCIPAL",
    "LOAN_MIN_PRINCIPAL",
    "DAILY_RESET_TIME",
    "DAILY_RESET_TIMEZONE",
    "DAILY_RESET_STATE_FILE",
    "ADMIN_STATE_FILE",
    "RAFFLES_FILE",
    "require_telegram_token",
    "validate_config",
]


class ConfigError(ValueError):
    """Configuração inválida ou ausente, com mensagem acionável."""


_INT_RE = re.compile(r"^[+-]?\d+$")
_TRUE_VALUES = {"1", "true", "yes", "sim", "on"}
_FALSE_VALUES = {"0", "false", "no", "nao", "não", "off"}


def _raw(name):
    """Valor da variável sem espaços nas bordas; None se ausente/vazia."""
    value = os.getenv(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _env_int(name, default, minimum, maximum):
    raw = _raw(name)
    if raw is None:
        return default
    if not _INT_RE.match(raw):
        raise ConfigError(
            f"{name} inválido: {raw!r} não é um número inteiro. "
            f"Defina um inteiro entre {minimum} e {maximum} ou remova a variável."
        )
    value = int(raw)
    if not minimum <= value <= maximum:
        raise ConfigError(
            f"{name} fora dos limites: {value} não está entre {minimum} e {maximum}. "
            "Ajuste a variável de ambiente ou remova-a para usar o padrão."
        )
    return value


def _env_bool(name, default):
    raw = _raw(name)
    if raw is None:
        return default
    lowered = raw.lower()
    if lowered in _TRUE_VALUES:
        return True
    if lowered in _FALSE_VALUES:
        return False
    raise ConfigError(
        f"{name} inválido: {raw!r} não é um booleano reconhecido. "
        "Use 1/true/sim/on para ligar ou 0/false/nao/off para desligar."
    )


def _env_admin_ids(name="ADMIN_IDS"):
    """IDs de administradores separados por vírgula, ponto e vírgula ou espaço."""
    raw = _raw(name)
    if raw is None:
        return frozenset()
    ids = set()
    for part in re.split(r"[,;\s]+", raw):
        if not part:
            continue
        if not _INT_RE.match(part) or int(part) <= 0:
            raise ConfigError(
                f"{name} inválido: {part!r} não é um ID de usuário válido. "
                "Use IDs numéricos positivos do Telegram separados por vírgula, "
                "ex.: ADMIN_IDS=123456789,987654321."
            )
        ids.add(int(part))
    return frozenset(ids)


# --- Segredos: sem padrão no código; vazio = não configurado ---------------
# O nome da constante é mantido por compatibilidade; a variável de ambiente
# canônica é TELEGRAM_BOT_TOKEN.
TELEGRAM_TOKEN = _raw("TELEGRAM_BOT_TOKEN") or ""
MERCADO_PAGO_ACCESS_TOKEN = _raw("MERCADO_PAGO_ACCESS_TOKEN") or ""

# --- Arquivos ---------------------------------------------------------------
USERS_FILE = _raw("USERS_FILE") or "usuarios.json"

# --- Jogo -------------------------------------------------------------------
BASE_ROUBOS = _env_int("BASE_ROUBOS", 5, 1, 100)
ROUBOS_RESET_INTERVAL_MINUTES = _env_int("ROUBOS_RESET_INTERVAL_MINUTES", 120, 1, 10_080)
MAX_SHIELDS = _env_int("MAX_SHIELDS", 3, 0, 100)

# --- Loja -------------------------------------------------------------------
SHIELD_PRICE = _env_int("SHIELD_PRICE", 50, 1, 1_000_000)
MAX_RECHARGE_AMOUNT = _env_int("MAX_RECHARGE_AMOUNT", 10_000, 1, 10_000_000)

# --- Administração ----------------------------------------------------------
# Vazio por padrão: ninguém é admin até ADMIN_IDS ser definido no ambiente.
ADMIN_IDS = _env_admin_ids()


def is_admin(user_id) -> bool:
    """True apenas se ``user_id`` (int) estiver em ADMIN_IDS."""
    return isinstance(user_id, int) and not isinstance(user_id, bool) and user_id in ADMIN_IDS


# --- Sorteio diário GRATUITO (prêmio em moedas virtuais) --------------------
RAFFLE_ENABLED = _env_bool("RAFFLE_ENABLED", True)
RAFFLE_PRIZE = _env_int("RAFFLE_PRIZE", 50, 1, 100)

# --- Roleta (moedas virtuais ganhas jogando; sem dinheiro real) -------------
ROULETTE_ENABLED = _env_bool("ROULETTE_ENABLED", True)
ROULETTE_COST = _env_int("ROULETTE_COST", 20, 1, 1_000)
ROULETTE_MAX_SPINS_PER_DAY = _env_int("ROULETTE_MAX_SPINS_PER_DAY", 3, 1, 3)

# --- Taxa do saque interno p/ cofre: % em moedas virtuais p/ o tesouro -----
WITHDRAWAL_FEE_PERCENT = _env_int("WITHDRAWAL_FEE_PERCENT", 10, 0, 50)

# --- Empréstimo entre jogadores (moeda virtual, juros simples) -------------
LOAN_DEFAULT_INTEREST_PERCENT = _env_int("LOAN_DEFAULT_INTEREST_PERCENT", 10, 0, 30)
LOAN_MAX_INTEREST_PERCENT = _env_int("LOAN_MAX_INTEREST_PERCENT", 30, 0, 30)
LOAN_TERM_DAYS = _env_int("LOAN_TERM_DAYS", 7, 1, 90)
LOAN_OFFER_TTL_HOURS = _env_int("LOAN_OFFER_TTL_HOURS", 24, 1, 720)
LOAN_MAX_ACTIVE_PER_CREDITOR = _env_int("LOAN_MAX_ACTIVE_PER_CREDITOR", 3, 1, 50)
LOAN_MAX_PRINCIPAL = _env_int("LOAN_MAX_PRINCIPAL", 300, 10, 1_000_000)
LOAN_MIN_PRINCIPAL = _env_int("LOAN_MIN_PRINCIPAL", 10, 1, 10_000)

# Reset diário em horário fixo (padrão meia-noite America/Boa_Vista).
DAILY_RESET_TIME = _raw("DAILY_RESET_TIME") or "00:00"
DAILY_RESET_TIMEZONE = _raw("DAILY_RESET_TIMEZONE") or "America/Boa_Vista"
DAILY_RESET_STATE_FILE = _raw("DAILY_RESET_STATE_FILE") or "daily_reset_state.json"

ADMIN_STATE_FILE = _raw("ADMIN_STATE_FILE") or "admin_state.json"
RAFFLES_FILE = _raw("RAFFLES_FILE") or "raffles.json"


def validate_config() -> None:
    """Validações cruzadas (limites individuais já validados na leitura)."""
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", DAILY_RESET_TIME or ""):
        raise ConfigError(f"DAILY_RESET_TIME inválido: {DAILY_RESET_TIME!r} (use HH:MM, ex.: 00:00).")
    if RAFFLE_PRIZE <= 0 or ROULETTE_COST <= 0:
        raise ConfigError("RAFFLE_PRIZE e ROULETTE_COST devem ser positivos.")


validate_config()


def require_telegram_token(token=None) -> str:
    """Devolve o token do bot ou levanta ConfigError claro se ausente.

    Chamado só no arranque (``updat.py``), nunca na importação, para que
    testes e ferramentas possam importar ``config`` sem segredo definido.
    """
    value = TELEGRAM_TOKEN if token is None else str(token).strip()
    if not value:
        raise ConfigError(
            "TELEGRAM_BOT_TOKEN não definido: defina a variável de ambiente "
            "TELEGRAM_BOT_TOKEN com o token do BotFather antes de iniciar o bot "
            "(veja .env.example). Nenhum token padrão existe no código."
        )
    return value
